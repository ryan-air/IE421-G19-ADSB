// Read Group 24's committed observations through libpq's standard PG* settings.
const {execFile} = require('node:child_process');
const {promisify} = require('node:util');
const run = promisify(execFile);

const snapshot = `
WITH recent AS MATERIALIZED (
  SELECT msg_id, t, icao FROM adsb.messages
  WHERE t >= statement_timestamp() - :'window_seconds'::int * interval '1 second'
    AND t <= statement_timestamp() AND df IN (17, 18)
), located AS (
  SELECT m.*, p.lat, p.lon, p.alt_ft, p.alt_gnss, false AS surface
  FROM recent m JOIN adsb.airborne_position p USING (msg_id)
  WHERE p.alt_ft BETWEEN -2000 AND 150000 AND p.pos_method IN ('global', 'local')
  UNION ALL
  SELECT m.*, p.lat, p.lon, NULL, NULL, true
  FROM recent m JOIN adsb.surface_position p USING (msg_id)
  WHERE p.pos_method IN ('global', 'local')
), latest AS (
  SELECT DISTINCT ON (icao) *
  FROM located
  WHERE lat BETWEEN -90 AND 90 AND lon BETWEEN -180 AND 180
  ORDER BY icao, t DESC, msg_id DESC
)
SELECT json_build_object(
  'checkedAt', statement_timestamp(),
  'latestBatch', (SELECT max(loaded_at) FROM adsb.capture),
  'latestPosition', max(l.t),
  'tracks', coalesce(json_agg(json_build_object(
    'hex', trim(a.icao_hex), 'nonIcao', a.non_icao, 'callsign', trim(a.callsign),
    'category', trim(a.category), 'lat', l.lat, 'lon', l.lon, 'altitude', l.alt_ft,
    'gnss', l.alt_gnss, 'surface', l.surface,
    'eventNs', ((extract(epoch FROM l.t) * 1000000)::bigint::text || '000')
  ) ORDER BY l.icao), '[]'::json)
)
FROM latest l JOIN adsb.aircraft a USING (icao);
`;

function registerPostgres(app) {
  const seconds = Number(process.env.GROUP05_DB_WINDOW_SECONDS ?? 60);
  if (!Number.isInteger(seconds) || seconds < 1 || seconds > 3600) {
    throw new Error('GROUP05_DB_WINDOW_SECONDS must be an integer from 1 to 3600.');
  }
  if (!process.env.PGDATABASE) throw new Error('Set PGDATABASE for the dashboard PostgreSQL source.');

  let inFlight;
  let lastSuccess;
  app.get('/api/group05/postgres', async (_request, response) => {
    response.set('Cache-Control', 'no-store');
    if (!inFlight) {
      const query = run('psql', [
        '-X', '-w', '-qAt', '-v', 'ON_ERROR_STOP=1', '-v', 'window_seconds=' + seconds, '-f', '-',
      ], {
        env: {...process.env, PGCONNECT_TIMEOUT: '2', PGTZ: 'UTC',
          PGOPTIONS: '-c default_transaction_read_only=on -c statement_timeout=2000'},
        timeout: 3500,
        maxBuffer: 8 * 1024 * 1024,
      });
      query.child.stdin.on('error', () => {}); // psql may exit before reading the query.
      query.child.stdin.end(snapshot);
      inFlight = query.then(({stdout}) => {
        const result = JSON.parse(stdout);
        lastSuccess = {checkedAt: result.checkedAt, latestBatch: result.latestBatch};
        return result;
      }).finally(() => { inFlight = undefined; });
    }
    try {
      response.json(await inFlight);
    } catch {
      response.status(503).json(lastSuccess ?? {});
    }
  });
}

module.exports = {registerPostgres};
