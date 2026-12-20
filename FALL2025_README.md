# Fall 2025 ADS-B Aircraft Tracking System

> **Historical reference.** For Group 09’s current tools, see the [project README](README.md). This guide describes the Fall 2025 tracker with updated paths and setup notes. The [baseline benchmark](bench/legacy/README.md) uses the original Git tag `fall2025-final`. Run `git show fall2025-final:README.md` to read the unedited guide.

A real-time aircraft tracking system that captures ADS-B (Automatic Dependent Surveillance-Broadcast) data from aircraft, streams it to a cloud database, and visualizes it on an interactive web map.

![ADS-B Tracker](https://img.shields.io/badge/ADS--B-Tracker-blue)
![Node.js](https://img.shields.io/badge/Node.js-20.x-green)
![Python](https://img.shields.io/badge/Python-3.9+-blue)
![PostgreSQL](https://img.shields.io/badge/Database-PostgreSQL-blue)


## Features

### Real-Time Aircraft Tracking
- **Live ADS-B Data Streaming**: Receives aircraft position data from dump1090 via SBS-1 BaseStation format
- **Interactive Map Visualization**: Display aircraft positions on Leaflet maps with custom icons
- **3D Visualization**: Cesium-based 3D globe view for immersive tracking experience
- **Aircraft Trails**: Visual flight paths showing historical positions
- **Real-time Updates**: Aircraft positions update every 2 seconds

### Advanced Analytics
- **Flight Statistics Dashboard**:
  - Total aircraft tracked
  - Average altitude and speed
  - Altitude distribution charts
  - Flight duration analysis
- **Collision Detection System**: Monitors aircraft proximity and alerts on potential conflicts
- **Session Tracking**: Records first/last seen timestamps for each aircraft
- **Time-based Filtering**: View data from last 5 minutes, 1 hour, 6 hours, or all time

### Data Management
- **Optimized Database Writes**: Batch processing with CSV COPY for 100-1000x performance improvement
- **Automatic Cleanup**: Removes stale aircraft data and old position history
- **Multi-receiver Support**: Handles data from multiple ADS-B receivers simultaneously
- **Deduplication**: Smart rate-limiting prevents duplicate entries

### Web Interface
- **Responsive Design**: Works on desktop, tablet, and mobile devices
- **Dark-themed UI**: Easy on the eyes for extended monitoring sessions
- **Airport Overlays**: Shows nearby airports with runway information
- **Search & Filter**: Find specific aircraft by callsign or hex code
- **Control Panel**:
  - Toggle trails and collision detection
  - Switch between 2d and 3d views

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
│                     │  • collision_alerts
└────────┬────────────┘
         │ REST API
         ▼
┌─────────────────────┐
│   Web Application   │  Node.js + Express backend
│   (Railway/Cloud)   │  • Serves static frontend
│                     │  • Provides REST API
│                     │  • Real-time collision detection
└────────┬────────────┘
         │ HTTPS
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
- Supabase account (free tier works)

### For Cloud Deployment (Optional)
- Railway.app account (or Render.com, Vercel, etc.)
- Domain name (optional)

## Installation

Use the [streamer setup](ads-b-receiver/README.md#run-against-a-test-database)
to install the Python dependencies and prepare a test database. The optimized
streamer needs both [schema.sql](ads-b-receiver/schema.sql) and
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
environment for the complete option list. The default batch size is 100
records and the flush interval is one second. Set `--history-cleanup` to a
positive number of hours to expire old positions.

### Web Application Configuration

See [the archived server](archive/fall-2025/ads/server.js) for database
pool settings and the Kalman collision endpoint. The server reads
`aircraft-types-by-hex.json` beside `server.js`. The [lookup file](data/aircraft-types-by-hex.json)
now lives in `data/` at the repository root.

## 🎮 Usage

### Running Locally

Start each process in its own terminal at the repository root.

#### Start ADS-B Streamer (Raspberry Pi)

```bash
cd ads-b-receiver
source venv/bin/activate
python3 adsb_streamer_optimized.py
```

You should see:
```
2025-12-18 00:00:00 - INFO - Starting ADS-B data streamer (OPTIMIZED VERSION)
2025-12-18 00:00:00 - INFO - Using CSV COPY for bulk inserts
2025-12-18 00:00:00 - INFO - Successfully connected to dump1090
2025-12-18 00:00:30 - INFO - Stats: 3233 msgs (107.1/s), 3233 parsed, 529 buffered, 0 errors
```

#### Start Web Application

```bash
cd archive/fall-2025/ads
node server.js
```

You should see:
```
✅ Connected to Supabase database
🚀 Aircraft Tracker Server running on http://localhost:3000
```

Open browser: `http://localhost:3000`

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

### ADS-B Streamer Issues

**Problem:** "Failed to connect to dump1090"
```bash
# Check if dump1090 is running
sudo systemctl status dump1090

# Test connection manually
telnet localhost 30003

# Check firewall
sudo ufw status
```

**Problem:** "Database connection error"
```bash
# Test database connection
psql "$DATABASE_URL" -c "SELECT NOW();"
```

**Problem:** "No data being inserted"
```bash
# Check logs
sudo journalctl -u adsb-streamer-optimized.service -f

# Verify aircraft are being received
# Look for "X msgs parsed, Y buffered" in logs
```

### Web Application Issues

**Problem:** "Cannot GET /api/aircraft"
```bash
# Check if Node.js is running
sudo systemctl status adsb-web.service

# Check port
sudo netstat -tlnp | grep 3000

# Test API directly
curl http://localhost:3000/api/aircraft
```

**Problem:** "Map not loading"
- Check browser console for errors
- Verify Leaflet CSS/JS are loaded
- Check API calls in Network tab

**Problem:** "CORS errors"
```javascript
// In server.js, CORS is already configured for all origins
app.use(cors());
```

### Railway Deployment Issues

**Problem:** "Application failed to respond"
- Check Railway logs: `railway logs`
- Verify `PORT` environment variable is set correctly
- Ensure `process.env.PORT` is used in `server.js`

**Problem:** "Database connection timeout"
- Verify `DATABASE_URL` is set in Railway dashboard
- Check Supabase connection pooler is used (not direct connection)
- Verify SSL settings in database connection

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
