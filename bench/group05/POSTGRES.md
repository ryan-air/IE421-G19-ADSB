# Database-backed aircraft visualization

Group 24's `live/pi_ingest.py` connects to a Beast TCP source. It archives the
stream in rotating files, runs `beast2parquet` on closed files and commits each
batch with `db/load_parquet.py`. The dashboard’s Express server queries the
committed observations with a read-only PostgreSQL session. The browser polls
the same-origin snapshot endpoint about once per second and hands the selected
positions to Group 09’s track adapter and the original Group 05 Cesium renderer.

Stage with `--with-postgres` and select **PostgreSQL** under **Aircraft source**,
or open `/?source=postgres`. The dashboard remains on its normal track feed by
default. Managed replay temporarily takes over the source and restores the
previous selection on close. The `?replay=1` recording view continues to use
its replay feed and clock. Changing sources clears the current aircraft and
cancels the outgoing connection or poll.

The read adapter uses Group 24's `adsb.messages.t` as UTC receive time. It
selects the latest resolved airborne or surface fix per address by event time,
breaking ties with `msg_id`. Each read overlaps the previous one by querying
the entire rolling window, so duplicate rows do not produce duplicate markers
and a late older position cannot displace a newer one. A qualifying latest
position committed between queries can appear at the next poll. Intermediate
positions within a batch can be superseded before a poll. The default window is
60 seconds. Tracks drop out when their position ages past the window. A database
outage clears the map, retains the last successful check and batch timestamps,
and retries. On recovery the next snapshot restores the currently fresh tracks.

The status shows the current source, connectivity, last successful query,
newest committed capture's `loaded_at` and age of the newest eligible position.
`loaded_at` is Group 24's load timestamp from the committed row. Aircraft
positions retain Group 24's feet and barometric or GNSS reference. Cesium uses
the existing plotting conversion to metres. Surface fixes use map height zero.
This source carries positions and identity. Velocity, collision projections and
RF measurements still require their usual inputs.

## Reproduce with recorded Beast TCP

Use an unused port and a new scratch directory. Run from the Group 09 checkout
with PostgreSQL server and client utilities, Node 22+, Python, and a C++20
toolchain on the path. On older macOS, pass a recent `clang++` to CMake.
The commands below stream the first 30 seconds of an existing December 9 RX1
recording at 1×. They leave the direct track publisher and gateway stopped.
No authorized physical Pi or live Beast endpoint was available for this test.

```bash
run=$(mktemp -d /tmp/adsb-group05-db.XXXXXX)
git clone https://github.com/AadyanthRao/IE421_ADSB_DB.git "$run/group24"
git -C "$run/group24" checkout 05e273976fb74e09cdf888ed31d832978df1e726
git -C "$run/group24" submodule update --init external/IE421-G19-ADSB

python3 -m venv "$run/venv"
"$run/venv/bin/pip" install 'pyarrow==22.0.0' 'psycopg2-binary==2.9.13'
cmake -S "$run/group24/converter" -B "$run/group24/converter/build" \
  -DPython3_EXECUTABLE="$run/venv/bin/python"
cmake --build "$run/group24/converter/build" --target beast2parquet -j 4
cmake -S core -B "$run/core" -DADSB_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build "$run/core" --target adsb-beast-serve adsb-publish -j 4

python3 bench/group05/fetch-source.py "$run/group05"
npm --prefix "$run/group05" ci --no-audit --no-fund
GROUP05_OFFLINE_IMAGERY=1 node bench/group05/prepare.mjs "$run/group05" "$run/staged" \
  --without-workbench --with-postgres

mkdir "$run/socket"
initdb -D "$run/pg" -A trust --no-locale -E UTF8
pg_ctl -D "$run/pg" -l "$run/postgres.log" \
  -o "-c listen_addresses='' -c track_commit_timestamp=on -k $run/socket -p 55432" start
export PGHOST="$run/socket" PGPORT=55432 PGDATABASE=adsb_demo
createdb "$PGDATABASE"
dsn="dbname=$PGDATABASE"
"$run/venv/bin/python" "$run/group24/db/migrate.py" --dsn "$dsn"
GROUP05_DB_WINDOW_SECONDS=17 PORT=8001 node "$run/staged/server.js" &
dashboard=$!
```

Open [the dashboard in PostgreSQL mode](http://127.0.0.1:8001/?source=postgres).
For recorded browser evidence, use the optional checker and wait for it to
print `ready` before starting Beast. It checks the Cesium coordinates, altitude
reference and event order against PostgreSQL and emits a screenshot and
per-observation timing JSON. Use the disposable cluster for this checker.

```bash
mkdir "$run/browser"
npm --prefix "$run/browser" install playwright
"$run/browser/node_modules/.bin/playwright" install chromium
PLAYWRIGHT_DIR="$run/browser" node bench/group05/check-postgres-browser.mjs 8001 "$run/display"
```

In another shell using the same `run`, `PGHOST`, `PGPORT`, `PGDATABASE` and
`dsn` settings, stream the recording and run the actual Group 24 ingestor.

```bash
rotation=5
"$run/core/tools/adsb-beast-serve" bench/coherent/dec09-later-rx1.adsbrec \
  --port 30005 --duration 30 &
"$run/venv/bin/python" "$run/group24/live/pi_ingest.py" \
  --host 127.0.0.1 --port 30005 --out "$run/ingest" \
  --rotate-seconds "$rotation" --dsn "$dsn" --max-seconds 31
```

Watch for new aircraft after each commit and for expiration after the stream
ends. Repeat with a fresh database and a fresh ingest directory for `rotation=15`
and `rotation=3600`. Set `EXPECT_SINGLE_BATCH=1` on the checker for the
3600-second run, where the TCP disconnect normally closes the only batch. For
an outage check, stop the disposable cluster with `pg_ctl -D "$run/pg" -m fast stop`
while positions are fresh and repeat the startup command above with the same
socket and commit-timestamp options. Restart the Beast source and ingestor with
the **same** output directory for that database to preserve Group 24's ID offsets.

To shut down the demo, run `kill "$dashboard"` and
`pg_ctl -D "$run/pg" -m fast stop`. For an authorized database, configure the
server through standard libpq variables such as `PGHOST`, `PGPORT`,
`PGDATABASE`, `PGUSER`, `PGPASSFILE` and `PGSSLMODE`. Use a reader role with
`USAGE` on `adsb` and `SELECT` on `messages`, `airborne_position`,
`surface_position`, `aircraft` and `capture`. The browser receives the
snapshot only. The server stays bound to loopback. The disposable demo uses
one local role for ingest and reads with read-only sessions on the dashboard.

## Measured recording run

PostgreSQL 17.9, playback at 1×, 449 Beast frames per run. The renderer showed
`A082AC`, `A50192` and `AA46CB`. The browser checker compared each rendered
Cesium entity with its committed coordinates and altitude. The 5- and
15-second runs showed repeated updates. All runs removed expired tracks and
switched back to PostgreSQL after selecting the disconnected normal feed. A
separate stop and restart of the disposable PostgreSQL cluster cleared and
restored the same three tracks. Restarting the ingestor with its existing
output directory advanced all three tracks with one entity per ICAO.

| Rotation | Batches | Resolved airborne fixes | Displayed updates | Commit → visible median (range) | Source event → visible median (range) | All airborne events → commit median / p95 |
|---|---:|---:|---:|---:|---:|---:|
| 5 s | 7 | 120 / 157 (76.4%) | 20 | 0.32 s (0.02–0.98) | 1.35 s (0.51–2.56) | 2.68 / 5.11 s |
| 15 s | 3 | 139 / 157 (88.5%) | 9 | 0.61 s (0.22–0.95) | 1.39 s (0.78–2.05) | 5.60 / 14.30 s |
| 3600 s | 1 | 153 / 157 (97.5%) | 3 | 0.91 s | 1.70 s (1.68–2.05) | 15.51 / 28.78 s |

Commit timing comes from `pg_xact_commit_timestamp(messages.xmin)`. Visibility
is the moment the browser observed the updated Cesium entity. Source event time
is Group 24's Beast receiver counter anchored to local stream receive time.
The visible sample selects the latest fix in each batch and therefore has
shorter source delays than the full set of airborne position messages. At the
3600-second default, the first display waited for the 30-second TCP stream to
end. A continuing connection normally waits for the hourly boundary. Shorter
rotation showed more updates but resolved fewer positions because CPR state
restarts at each file boundary. The tests leave Group 24's default unchanged.
The recording SHA-256 is
`36be006b113f2ebcaa1594f6a4755ba86c0d4496bd11594deee1fddfe96659bb`.

## Reuse and RF follow-up

- Group 24, Aadyanth Rao and Aryan Patel, at
  [`05e273976fb74e09cdf888ed31d832978df1e726`](https://github.com/AadyanthRao/IE421_ADSB_DB/tree/05e273976fb74e09cdf888ed31d832978df1e726).
  Reused unchanged from a separate checkout are `live/pi_ingest.py`,
  `converter/src/beast2parquet.cpp`, `db/load_parquet.py`, `db/schema.sql`,
  `db/migrate.py`, `db/migrations/` and `db/post_load.sql`. The converter
  builds against Group 09 submodule revision
  `af48290cf0db3b73d3a6ef1d30379ea75f6ca983`. The Group 24 checkout has no
  top-level license grant. Its source is fetched separately for reproduction.
- Group 05, Jonathan Wang, Maison Wu, Bartu Koksal and Kaan Yigit. The original
  Express server, Cesium tracker and model come from Box version `2949181057590`.
  The original `public/atc_collision_tracker.js` SHA-256 is
  `90247ce45184f9403def6983dea2eb14eeedb8a5fa7264ba99d4a5bf0955547a`.
  The package declares ISC. Independent license terms for the source archive and
  model were unverified. See [existing attribution](README.md#existing-work-reused).
- Group 09 baseline `602aaf13511e32d403893b94135bfb30b39d30a7` supplies
  `core/tools/adsb_beast_serve.cpp`, the captured recording, dashboard staging,
  track adapter and replay controls. This change adds the read-only snapshot
  endpoint, PostgreSQL adapter and source controls, and validation.
  See the [Apache-2.0 license](../../LICENSE).

Recorded recovered frames can already reach the same pipeline. Make an
`.adsbrec` with a tool that retains the recovered frames (for example
`adsb-sic --recording`) and serve it with `adsb-beast-serve`. A complete
offline Beast file can also use Group 24's existing converter and loader. Beast
cannot carry Group 09's recovery flags, and Group 24 applies its own acceptance
and CPR logic. A live Group 09 IQ or combined RF stream currently publishes
tracks and can record frames. Feeding those recovered frames directly to the
ongoing Group 24 process needs a separate live Beast export or a committed-frame
writer, including provenance handling. This demo validates the database display
with recorded Beast traffic and the existing ingestion process.
