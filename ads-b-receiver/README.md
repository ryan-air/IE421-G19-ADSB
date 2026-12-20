# Fall 2025 ADS-B streamer

This archived Python service reads SBS-1 messages from dump1090 and writes
aircraft state to PostgreSQL. Group 09’s [live receiver](../SETUP.md#receiver-data)
and [dashboard](../bench/group05/README.md#launch) work without this service
or its database.

## Choose a streamer

| Program | Database writes |
|---|---|
| [Basic streamer](adsb_streamer.py), also started by [run.sh](run.sh) | Updates `aircraft_real` and `aircraft_sessions_real` immediately for each accepted message. It does not store position trails. |
| [Optimized streamer](adsb_streamer_optimized.py) | Batches updates to the same tables. It writes a trail point to `aircraft_position_history` when latitude, longitude and altitude are present. By default, it flushes at 100 distinct aircraft or checks for a one-second timeout as data arrives. |

Both programs accept at most one message per aircraft per second per process.
A velocity or identification message can take the slot before a position arrives.

To reproduce the original performance comparison, use the
[historical benchmark](../bench/legacy/README.md). It extracts the streamer
and web server from `fall2025-final` and prepares a local database in Docker.

## Run against a test database

1. Start dump1090 with SBS-1 output on TCP port 30003. Use
   `nc localhost 30003 | head -20` to check for lines beginning with `MSG,`.
2. Prepare a dedicated PostgreSQL database. The [schema](schema.sql) assumes
   the Supabase `authenticated` role exists. For a local benchmark database,
   see the [role setup](../bench/legacy/supabase_roles.sql).
3. Apply [schema.sql](schema.sql). **For the optimized streamer**, also apply
   [position_history.sql](../bench/legacy/position_history.sql). The original
   schema omits the table the batch writer needs.
4. From the repository root, install the dependencies and set `DATABASE_URL`
   in the environment or in a local `ads-b-receiver/.env` using
   [.env.example](.env.example) as a template. Keep credentials out of Git.

```bash
cd ads-b-receiver
python3 -m venv venv
source venv/bin/activate
python3 -m pip install -r requirements.txt
python3 test_connection.py
```

Start one streamer in that directory. The basic version connects to
`localhost:30003` and uses the hostname as the receiver ID.

```bash
python3 adsb_streamer.py
```

Both Python programs take `--host`, `--port` and `--receiver-id` on the
command line. Only `run.sh` reads `DUMP1090_HOST`, `DUMP1090_PORT` and
`RECEIVER_ID` from the required local `.env` file. For a remote receiver,
test the same host and port before starting the batch writer.

```bash
python3 test_connection.py --host 192.168.1.100 --port 30003
python3 adsb_streamer_optimized.py --host 192.168.1.100 --port 30003 \
  --receiver-id receiver-pi-1 --batch-size 100 --flush-interval 1.0
```

## Check the data

`test_connection.py` checks only the three original aircraft tables. For the
optimized streamer and [archived web app](../FALL2025_README.md#installation),
also check that the last query returns `aircraft_position_history`. A null
result means the [additional schema](../bench/legacy/position_history.sql)
is missing.

```sql
SELECT * FROM active_aircraft_real LIMIT 10;
SELECT * FROM active_sessions_real LIMIT 10;
SELECT to_regclass('public.aircraft_position_history');
```

Use a distinct `--receiver-id` for each input. The current aircraft row
records the latest writer, so it cannot tell you which receivers heard a
specific broadcast. For per-channel measurements, see the
[paired IQ study](../bench/coherent/README.md).

Both streamers remove inactive aircraft after five minutes by default
(`--cleanup-interval`). The default `--history-cleanup 0` disables age-based
history deletion. A positive value sets retention in hours.

See the [Raspberry Pi quick start](QUICKSTART.md) for service installation
and [NOTICE](../NOTICE) for attribution and reuse.
