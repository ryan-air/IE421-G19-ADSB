import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {createRequire} from 'node:module';
import {writeFile} from 'node:fs/promises';
const [port, output] = process.argv.slice(2);
if (!port || !output || !process.env.PLAYWRIGHT_DIR || !process.env.PGDATABASE) {
  throw new Error('usage: PLAYWRIGHT_DIR=DIR PGDATABASE=DISPOSABLE_DB node check-postgres-browser.mjs PORT OUTPUT_PREFIX');
}
const {chromium} = createRequire(process.env.PLAYWRIGHT_DIR + '/package.json')('playwright');
const browser = await chromium.launch({args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']});
try {
  const page = await browser.newPage({viewport: {width: 1000, height: 700}});
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('http://127.0.0.1:' + port + '/?source=postgres');
  await page.waitForFunction(() => document.querySelector('#group05-feed-status').textContent.includes('Connected'));
  await page.evaluate(() => {
    window.observedPositions = new Map();
    const status = document.querySelector('#group05-feed-status');
    new MutationObserver(() => {
      for (const a of aircraftStates) {
        const key = a.hex + '/' + a.eventNs;
        if (window.observedPositions.has(key)) continue;
        const entity = aircraftEntities.get(a.hex);
        if (!entity?.show) throw new Error('Unrendered ' + key);
        const p = Cesium.Cartographic.fromCartesian(entity.position.getValue(viewer.clock.currentTime));
        window.observedPositions.set(key, {
          at: Date.now(), hex: a.hex, eventNs: a.eventNs, reference: a.altitudeReference,
          actual: [Cesium.Math.toDegrees(p.longitude), Cesium.Math.toDegrees(p.latitude), p.height],
          label: entity.label.text.getValue(), expectedLabel: a.flight ?? a.hex,
        });
      }
      if (aircraftStates.length !== aircraftEntities.size ||
          aircraftStates.length !== new Set(aircraftStates.map(a => a.hex)).size) {
        throw new Error('More than one track per aircraft');
      }
    }).observe(status, {childList: true});
  });
  console.log('ready');
  await page.waitForFunction(() => aircraftEntities.size >= 2, null, {timeout: 55000});
  await page.evaluate(() => {
    const {lon, lat} = aircraftStates[0];
    viewer.camera.setView({destination: Cesium.Cartesian3.fromDegrees(lon, lat, 125000)});
  });
  await page.screenshot({path: output + '.png'});
  await page.waitForFunction(() => aircraftEntities.size === 0 &&
    document.querySelector('#group05-feed-status').textContent.includes('No fresh positions'), null, {timeout: 90000});
  assert.deepEqual(errors, []);
  const rows = await page.evaluate(() => Array.from(window.observedPositions.values()));
  assert.ok(new Set(rows.map(r => r.hex)).size >= 2);
  const database = JSON.parse(execFileSync('psql', ['-X', '-w', '-At', '-v', 'ON_ERROR_STOP=1', '-c', `
    SELECT json_agg(json_build_object(
      'key', trim(p.icao_hex) || '/' || (extract(epoch FROM p.t) * 1000000)::bigint::text || '000',
      'commit', extract(epoch FROM pg_xact_commit_timestamp(m.xmin)) * 1000,
      'location', ARRAY[p.lon, p.lat, p.alt_ft * 0.3048],
      'reference', CASE WHEN p.alt_gnss THEN 'gnss' ELSE 'barometric' END
    )) FROM adsb.positions p JOIN adsb.messages m USING (msg_id)
    WHERE p.lon IS NOT NULL AND p.alt_ft IS NOT NULL
  `], {encoding: 'utf8'}));
  const byPosition = new Map(database.map(row => [row.key, row]));
  const lastEvent = new Map();
  for (const row of rows) {
    const expected = byPosition.get(row.hex + '/' + row.eventNs);
    assert.ok(expected, 'Rendered point must come from a committed Group 24 row');
    assert.ok(Number.isFinite(expected.commit), 'Enable track_commit_timestamp on the disposable database');
    assert.equal(row.label, row.expectedLabel);
    assert.equal(row.reference, expected.reference);
    expected.location.forEach((value, i) => assert.ok(Math.abs(value - row.actual[i]) < 0.001));
    const event = BigInt(row.eventNs);
    assert.ok(event > (lastEvent.get(row.hex) ?? 0n));
    lastEvent.set(row.hex, event);
    row.commitToVisibleMs = row.at - expected.commit;
    row.sourceToVisibleMs = row.at - Number(event / 1000000n);
  }
  assert.ok(rows.length > lastEvent.size || process.env.EXPECT_SINGLE_BATCH === '1',
    'Expected repeated updates from multiple batches');
  await writeFile(output + '.json', JSON.stringify(rows));
  console.log('observations:', rows.length, 'aircraft:', new Set(rows.map(r => r.hex)).size, 'stale tracks cleared');
  const source = page.locator('#group05-aircraft-source');
  await source.selectOption('feed');
  await page.waitForFunction(() => document.querySelector('#group05-feed-status').textContent.startsWith('Track feed'));
  await source.selectOption('postgres');
  await page.waitForFunction(() => document.querySelector('#group05-feed-status').textContent.includes('Connected'));
  assert.equal(await page.evaluate(() => aircraftEntities.size), 0);
} finally {
  await browser.close();
}
