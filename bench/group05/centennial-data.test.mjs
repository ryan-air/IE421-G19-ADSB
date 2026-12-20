import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {test} from 'node:test';

const data = JSON.parse(await readFile(new URL('./centennial-data.json', import.meta.url), 'utf8'));

test('Centennial preserves both FAA tracks and their final pre-impact reports', () => {
  assert.equal(data.referenceUtc, '2021-05-12T16:23:52Z');
  assert.deepEqual(data.columns, ['reportMs', 'posMs', 'velMs', 'lat', 'lon', 'pressureFt',
    'eastKt', 'northKt', 'verticalFpm']);
  assert.deepEqual(data.tracks.map(({reg, hex, samples}) => [reg, hex, samples.length, samples.at(-1)]), [
    ['N280KL', 'A2CEE7', 114, [-56, -242, -742, 39.625068, -104.853151, 6325, 3, -118, -896]],
    ['N416DJ', 'A4EABE', 112, [-447, -641, -1041, 39.625304, -104.85358, 6300, 109, -100, -768]],
  ]);
});

test('Centennial reports are ordered, unique and available throughout the replay', () => {
  for (const {reg, samples} of data.tracks) {
    for (const [i, sample] of samples.entries()) {
      const [report, position, velocity, lat, lon] = sample;
      assert.equal(sample.length, data.columns.length);
      assert.ok(sample.every(Number.isFinite));
      assert.ok(-120000 <= report && report < 0 && Math.max(position, velocity) <= report);
      assert.ok(lat > 39.5 && lat < 39.7 && lon > -105 && lon < -104.8);
      if (i) {
        assert.ok(report > samples[i - 1][0] && position > samples[i - 1][1]);
      }
    }
    for (let now = -60000; now <= 0; now += 1000) {
      const latest = samples.findLast(([report]) => report <= now);
      assert.ok(latest && now - Math.min(latest[1], latest[2]) <= 3000, `${reg} at ${now} ms`);
    }
  }
});
