# Quick Start Guide

> **Fall 2025 archive.** This streamer writes to the retired tracker’s database. For Group 09, use the [current setup guide](../SETUP.md).

See the [streamer notes](README.md) for the database requirements of each version.

## 1. Copy to Raspberry Pi

Transfer this entire `ads-b-receiver` folder to your Raspberry Pi:

```bash
# From your laptop
scp -r ads-b-receiver/ pi@raspberrypi.local:~/
```

## 2. Setup on Raspberry Pi

SSH into your Pi and run:

```bash
cd ~/ads-b-receiver
python3 -m venv venv
source venv/bin/activate
python3 -m pip install -r requirements.txt

# Create .env file with your database credentials
cp .env.example .env
nano .env
# Add your Supabase DATABASE_URL
```

## 3. Create Database Tables

In Supabase SQL Editor, run the contents of [schema.sql](schema.sql):

```bash
# Copy the SQL and paste in Supabase dashboard → SQL Editor
cat schema.sql
```

## 4. Test Everything

```bash
# Test connections before starting
python3 test_connection.py
```

Should show:
```
✓ dump1090 connection: PASS
✓ Database connection: PASS
✓ Schema check: PASS
```

## 5. Run the Streamer

**Quick start:**
```bash
./run.sh
```

**Or manually:**
```bash
python3 adsb_streamer.py
```

**Remote dump1090:**
```bash
./run.sh --host 192.168.1.100 --port 30003
```

## 6. Run as Background Service (Optional)

```bash
# Copy service file
sudo cp adsb-streamer.service /etc/systemd/system/

# Edit paths if needed
sudo nano /etc/systemd/system/adsb-streamer.service

# Enable and start
sudo systemctl enable adsb-streamer
sudo systemctl start adsb-streamer

# Check status
sudo systemctl status adsb-streamer

# View logs
sudo journalctl -u adsb-streamer -f
```

## Verify It's Working

### Check the logs:
```
2025-12-09 19:45:30 - INFO - Stats: 1245 msgs (41.5/s), 1123 parsed, 456 DB updates, 0 errors
```

### Query Supabase:
```sql
SELECT COUNT(*) FROM aircraft_real;
SELECT * FROM active_aircraft_real LIMIT 10;
```

## Troubleshooting

**No data appearing?**
1. Check dump1090 is running: `nc localhost 30003`
2. Verify antenna is connected
3. Check you're in an area with aircraft traffic

**Database errors?**
1. Verify DATABASE_URL is correct in `.env`
2. Make sure you ran `schema.sql` in Supabase
3. Check network connection

**Connection refused?**
1. Ensure dump1090 is running: `ps aux | grep dump1090`
2. Check port 30003 is open: `netstat -ln | grep 30003`

See the [streamer reference](README.md) for the optimized writer, history
retention and the database tables each version updates.
