// The staged panel imports the shared gateway models from ./gateway/.
import assert from 'node:assert/strict';
import { cp, mkdtemp, rm, symlink } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

const stage = await mkdtemp(join(tmpdir(), 'kalman-panel-test-'));
after(() => rm(stage, { recursive: true, force: true }));
await cp(new URL('./kalman-panel.mjs', import.meta.url), join(stage, 'kalman-panel.mjs'));
await symlink(new URL('../../gateway/src/', import.meta.url), join(stage, 'gateway'), 'dir');
const { canForecast, withinDisplayRadius } = await import(pathToFileURL(join(stage, 'kalman-panel.mjs')));

const positions = [1000, 3000].map(timestamp => ({ timestamp, lat: 42, lon: -87, altitude: 5000 }));
const sparse = { aircraft: {}, positions: positions.slice(0, 1), velocities: [] };
const baseline = { aircraft: {}, positions, velocities: [] };
const fromVelocity = { ...sparse, aircraft: { gs: 200, track: 0 } };

test('motion eligibility accepts positions alone, expires and recovers on a fresh report', () => {
  assert.equal(canForecast(sparse, 3000), false);
  assert.equal(canForecast(baseline, 3000), true);
  assert.equal(canForecast(baseline, 18001), false);
  assert.equal(canForecast(fromVelocity, 3000), true);
});

test('10 NM ground-distance gate handles boundary, date line, latitude and sky', () => {
  const center = { lat: 0, lon: 0 };
  const edgeDegrees = 18520 / 6371008.8 * 180 / Math.PI;
  assert.ok(withinDisplayRadius({ lat: edgeDegrees - 1e-7, lon: 0 }, center));
  assert.equal(withinDisplayRadius({ lat: 0, lon: edgeDegrees + 1e-7 }, center), false);
  assert.ok(withinDisplayRadius({ lat: 75, lon: -179.85 }, { lat: 75, lon: 179.85 }));
  assert.equal(withinDisplayRadius({ lat: 0, lon: -179.85 }, { lat: 0, lon: 179.85 }), false);
  assert.equal(withinDisplayRadius(center, null), false);
});
