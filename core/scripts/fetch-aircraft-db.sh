#!/usr/bin/env bash
# fetch-aircraft-db.sh: download the public aircraft database used by
# carrier-study.py --aircraft-db (ICAO address -> registration, type code,
# description, year built, owner).
#
#   core/scripts/fetch-aircraft-db.sh [OUT_DIR]      (default: data/aircraft-db)
#
# Source: aircraft.csv.gz of tar1090-db (github.com/wiedehopf/tar1090-db,
# branch csv), built from the database maintained by Mictronics for readsb.
# One aircraft per line, ';'-separated: icao;registration;type;flags;
# description;year;owner;. About 9 MB compressed, worldwide, updated often.
# The repository states no licence, so the file is not committed: OUT_DIR is
# ignored by git. SOURCE.txt next to it records the URL, the download time
# and the SHA-256, so a result can name the exact copy it used.
set -euo pipefail

URL="${AIRCRAFT_DB_URL:-https://raw.githubusercontent.com/wiedehopf/tar1090-db/csv/aircraft.csv.gz}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
OUT="${1:-$ROOT/data/aircraft-db}"
mkdir -p "$OUT"
TMP="$(mktemp "$OUT/.download.XXXXXX")"
trap 'rm -f "$TMP"' EXIT

echo "downloading $URL"
curl --fail --location --silent --show-error --max-time 300 -o "$TMP" "$URL"

# Check it is the expected format before replacing a previous copy.
if ! gzip -t "$TMP" 2>/dev/null; then
  echo "fetch-aircraft-db: not a gzip file" >&2
  exit 1
fi
rows=$(gzip -dc "$TMP" | wc -l | tr -d ' ')
good=$(gzip -dc "$TMP" | head -1000 | grep -cE '^[0-9A-Fa-f]{6};[^;]*;[^;]*;[^;]*;[^;]*;[0-9]*;' || true)
if [[ "$rows" -lt 100000 || "$good" -lt 900 ]]; then
  echo "fetch-aircraft-db: unexpected content ($rows rows, $good of the first 1000 in the expected layout)" >&2
  exit 1
fi

sha=$( (shasum -a 256 "$TMP" 2>/dev/null || sha256sum "$TMP") | cut -d' ' -f1)
chmod 644 "$TMP"
mv -f "$TMP" "$OUT/aircraft.csv.gz"
trap - EXIT
cat > "$OUT/SOURCE.txt" <<SRC
url: $URL
downloaded: $(date -u +%Y-%m-%dT%H:%M:%SZ)
sha256: $sha
rows: $rows
SRC
echo "wrote $OUT/aircraft.csv.gz ($rows aircraft, sha256 $sha)"
