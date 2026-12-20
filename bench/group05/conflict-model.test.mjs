import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import {runInNewContext} from 'node:vm';

// Use an east/north/up plane with a known scale to make the expected distances
// exact. The staged browser exercises the full Cesium transformation.
class Cartesian3 {
  constructor(x, y, z) { Object.assign(this, {x, y, z}); }
  static fromDegrees(lon, lat, h) { return new Cartesian3(1e5 * lon, 1e5 * lat, h); }
  static subtract(a, b) { return new Cartesian3(a.x - b.x, a.y - b.y, a.z - b.z); }
}
const Cesium = {
  Cartesian3,
  Math: {toRadians: degrees => degrees * Math.PI / 180},
  Transforms: {eastNorthUpToFixedFrame: origin => origin},
  Matrix4: {multiplyByPointAsVector: (frame, v) => v},
};
const window = {};
for (const file of ['track-adapter.js', 'conflict-model.js']) {
  runInNewContext(readFileSync(new URL(file, import.meta.url), 'utf8'), {window, Cesium});
}
const {evaluate, detect, velocity} = window.group05Conflicts;
const params = {horizonSec: 60, maxVertSepFt: 1000, maxHorizSepNM: 1,
  gaussianParams: {sigmaD: 500, sigmaT: 120}};
const A = Object.freeze({lat: 0, lon: 0, alt_baro: 5000, gs: 200, track: 0, baro_rate: 0});
const B = Object.freeze({...A, lat: 0.005, gs: 100});

test('use true track in degrees, groundspeed in knots and signed vertical speed in ft/min', () => {
  const v = velocity({...A, track: 90, baro_rate: -600});
  assert.ok(Math.abs(v.x - 200 * 1852 / 3600) < 1e-7);
  assert.ok(Math.abs(v.y) < 1e-10);
  assert.ok(Math.abs(v.z + 3.048) < 1e-10);
});

test('CPA time, horizon and divergence use the same relative motion as the map', () => {
  const alert = evaluate(A, B, params);
  assert.equal(alert.A, A);
  assert.equal(alert.B, B);
  assert.ok(Math.abs(alert.t - 500 / (100 * 1852 / 3600)) < 1e-7);
  assert.ok(alert.d < 1e-7);
  const clipped = evaluate(A, B, {...params, horizonSec: 5});
  assert.equal(clipped.t, 5);
  assert.ok(Math.abs(clipped.d - (500 - 5 * 100 * 1852 / 3600)) < 1e-6);
  assert.equal(evaluate(A, {...B, gs: 300}, params), null);
  assert.equal(evaluate(A, B, {...params, horizonSec: 0}), null);
});

test('apply current altitude and projected 3D range gates, even if paths align horizontally', () => {
  const above = {...B, alt_baro: 6000};
  assert.ok(Math.abs(evaluate(A, above, params).d - 304.8) < 1e-7);
  assert.equal(evaluate(A, above, {...params, maxVertSepFt: 999}), null);
  assert.equal(evaluate(A, above, {...params, maxHorizSepNM: 0.16}), null);
  assert.ok(evaluate(A, above, {...params, maxHorizSepNM: 0.17}));
});

test('both score scales influence the alert and all three severity bands', () => {
  const side = {...B, lon: 0.005};
  const alert = evaluate(A, side, params);
  assert.equal(alert.level, 'yellow');
  assert.equal(alert.score, Math.exp(-(1 + (alert.t / 120) ** 2)));
  assert.equal(evaluate(A, {...B, lon: 0.003}, params).level, 'orange');
  assert.equal(evaluate(A, B, params).level, 'red');
  assert.equal(evaluate(A, {...B, lon: 0.007}, params), null);
  assert.equal(evaluate(A, side, {...params, gaussianParams: {sigmaD: 500, sigmaT: 5}}), null);
  assert.equal(evaluate(A, side, {...params, gaussianParams: {sigmaD: 200, sigmaT: 120}}), null);
});

test('sort each pair once, preserve ties and keep controlled demo traffic separate', () => {
  const c = {...A, demo: true}, d = {...B, demo: true};
  const side = {...B, lon: 0.005};
  const alerts = detect([A, side, c, d], params);
  assert.equal(alerts.length, 2);
  assert.equal(alerts[0].A, c);
  assert.equal(alerts[0].B, d);
  assert.equal(alerts[1].A, A);
  assert.equal(alerts[1].B, side);
  const tied = detect([A, c, B, d], params);
  assert.equal(tied.length, 2);
  assert.equal(tied[0].A, A);
  assert.equal(tied[1].A, c);
  assert.equal(detect([A], params).length, 0);
});
