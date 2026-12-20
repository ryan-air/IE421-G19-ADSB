# Fall 2025 ADS-B Aircraft Tracking System

> **Historical reference.** For Group 09’s current tools, see the [project README](README.md). This guide describes the Fall 2025 tracker with updated paths and setup notes. The [baseline benchmark](bench/legacy/README.md) uses the original Git tag `fall2025-final`. Run `git show fall2025-final:README.md` to read the unedited guide.

The Fall 2025 tracker streamed decoded ADS-B messages from a Raspberry Pi
into PostgreSQL. Its web app displayed the latest aircraft state on a map.
The [historical benchmark](bench/results/legacy-baseline/README.md) measures
the effects of batching, per-aircraft rate limits and browser polling.

## Features

- The [Leaflet map](archive/fall-2025/ads/app.js) and
  [Cesium globe](archive/fall-2025/ads/cesium-app.js) poll the archived
  server every two seconds. Both display trails, airports and predictions.
- The statistics panel shows aircraft counts, altitude distribution, speed
  and session duration. The server also estimates potential conflicts from
  recent positions for the map overlay.
- The [optimized streamer](ads-b-receiver/adsb_streamer_optimized.py) accepts
  at most one message per aircraft per second. It uses PostgreSQL `COPY` to
  batch updates. Each aircraft row identifies the most recent receiver.

## System Architecture

```
┌─────────────────┐
│   dump1090       │  Receives ADS-B radio signals from aircraft
│  (SDR Software)  │
└────────┬─────────┘
         │ SBS-1 Port 30003
         ▼
┌─────────────────────┐
│ ADS-B Streamer      │  Python service - Optimized batch processing
│ (Raspberry Pi)      │  • Parses SBS-1 messages
│                     │  • Buffers aircraft positions
│                     │  • Bulk inserts via CSV COPY
└────────┬────────────┘
         │ PostgreSQL Connection
         ▼
┌─────────────────────┐
│   Supabase DB       │  Cloud PostgreSQL database
│   (PostgreSQL)      │  • aircraft_real table
│                     │  • aircraft_sessions_real
│                     │  • aircraft_position_history
└────────┬────────────┘
         │ PostgreSQL queries
         ▼
┌─────────────────────┐
│   Web Application   │  Node.js + Express backend
│   (Railway/Cloud)   │  • Serves static frontend
│                     │  • Provides REST API
│                     │  • Real-time collision detection
└────────┬────────────┘
         │ HTTP API and static files
         ▼
┌─────────────────────┐
│   End Users         │  Web browsers
│                     │  • 2D Leaflet maps
│                     │  • 3D Cesium globe
│                     │  • Statistics dashboard
└─────────────────────┘
```

## Prerequisites

### For Raspberry Pi (ADS-B Streamer)
- Raspberry Pi 3/4/5 with Raspberry Pi OS
- dump1090 or dump1090-fa installed and running
- RTL-SDR dongle for receiving ADS-B signals
- Python 3.9 or higher
- Internet connection

### For Web Application
- Node.js 20.x or higher
- npm 10.x or higher
- A PostgreSQL database with SSL enabled, such as the original Supabase database

## Installation

Use the [streamer setup](ads-b-receiver/README.md#run-against-a-test-database)
to install the Python dependencies and prepare a test database. The optimized
streamer and the server need both [schema.sql](ads-b-receiver/schema.sql) and
[position_history.sql](bench/legacy/position_history.sql).

The web application now lives in [archive/fall-2025/ads](archive/fall-2025/ads/).
Install its dependencies from the repository root.

```bash
cd archive/fall-2025/ads
npm ci
```

Supply the same `DATABASE_URL` to each process, either in its environment
or in a separate local `.env` file in each directory. The web server defaults
to port 3000. Keep credentials out of Git.

## Configuration

### ADS-B Streamer Configuration

Run `python3 adsb_streamer_optimized.py --help` from the activated receiver
environment for the complete option list. The default batch holds 100 distinct
aircraft, with a one-second flush interval. Set `--history-cleanup` to a
positive number of hours to expire old positions.

### Web Application Configuration

See [the archived server](archive/fall-2025/ads/server.js) for database
pool settings and the Kalman collision endpoint. The server reads
`aircraft-types-by-hex.json` beside `server.js`. Without the file the app
still runs with helicopter identification disabled. To enable it locally,
link the [lookup file](data/aircraft-types-by-hex.json) from the repository
root before starting the server. Leave this local link out of Git.

```bash
ln -s ../../../data/aircraft-types-by-hex.json archive/fall-2025/ads/aircraft-types-by-hex.json
```

## Usage

### Running Locally

Start each process in its own terminal at the repository root.

#### Start ADS-B Streamer (Raspberry Pi)

```bash
cd ads-b-receiver
source venv/bin/activate
python3 adsb_streamer_optimized.py
```

Look for `Successfully connected to dump1090` and a statistics line every
30 seconds while data is arriving. Verify writes with the
[database checks](ads-b-receiver/README.md#check-the-data).

#### Start Web Application

```bash
cd archive/fall-2025/ads
node server.js
```

Check [database health](http://localhost:3000/api/health), then open the
[2D map](http://localhost:3000/) or [3D globe](http://localhost:3000/3d.html).
The archived client falls back to HTTP polling if it cannot load
`gateway_protocol.mjs` from this server.

See the [archived Raspberry Pi deployment guide](archive/fall-2025/DEPLOYMENT.md)
for the original service layout.

## API Documentation

The [archived server](archive/fall-2025/ads/server.js) serves these GET
routes on `http://localhost:3000` by default.

| Route | Returned data |
|---|---|
| `/api/aircraft` | Latest aircraft rows. The `window` query parameter defaults to 30 seconds and accepts 0 for all rows. |
| `/api/aircraft/enriched` | Aircraft with optional trails and prediction cones |
| `/api/aircraft/:hex/trail` | Position history for one aircraft, limited to 100 rows and 120 minutes by default |
| `/api/statistics` | Traffic statistics for the selected time window |
| `/api/collisions/kalman` | Kalman predictions with default `time_horizon=300` seconds and `confidence=0.95` |
| `/api/health` | Database status and aircraft count |

## Troubleshooting

| Symptom | Check |
|---|---|
| No aircraft messages | Verify that `nc localhost 30003` on the streamer host prints SBS-1 lines beginning with `MSG,`. For a remote receiver, pass its host to both `test_connection.py` and the streamer. |
| Database connection fails | Confirm both processes use the same `DATABASE_URL`. The archived server requests SSL. Test the database alone with `python3 test_connection.py --skip-dump1090` from the activated streamer environment. |
| Batch writes fail or trails stay empty | Check [the history table](ads-b-receiver/README.md#check-the-data). Only the optimized streamer populates it, and it needs a report with latitude, longitude and altitude. |
| Map stays empty | Check [API health](http://localhost:3000/api/health) and [all aircraft rows](http://localhost:3000/api/aircraft?window=0). The map needs rows with coordinates. Check the browser network panel for failed map or library requests. |
| A background service fails | Update the user, group, working directory and absolute paths in the [streamer unit](ads-b-receiver/adsb-streamer-optimized.service) and [web unit](archive/fall-2025/ads/adsb-web.service). Inspect logs with `journalctl -u adsb-streamer-optimized -u adsb-web`. |

## Acknowledgments

- **dump1090**: ADS-B decoder by antirez and FlightAware
- **Leaflet**: Interactive maps library
- **Cesium**: 3D globe visualization
- **Supabase**: Cloud PostgreSQL database
- **Railway**: Cloud deployment platform
- **OpenStreetMap**: Map data contributors

## Fall 2025 authors

Saksham Gupta and Apoorv Sagar Pitta, advised by Professor David Lariviere.
See their [technical report](PROJECT_REPORT.md) and the [reuse notice](NOTICE).
