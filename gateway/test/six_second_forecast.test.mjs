import assert from 'node:assert/strict';
import test from 'node:test';
import { sixSecondForecasts } from '../src/six_second_forecast.mjs';

const positions = [0, 3000, 6000].map(timestamp => ({
  timestamp, lat: 42 + timestamp / 1e6, lon: -87, altitude: 5000,
}));

function forecast(tracks, nowMs = 6000, fixes = positions) {
  const velocities = tracks.map((track, i) => ({ timestamp: i * 3000, speed: 200, track }));
  return sixSecondForecasts({ aircraft: fixes.at(-1), positions: fixes, velocities }, nowMs);
}

test('reports six-second empirical containment for each filter and handles course wraparound', () => {
  const paths = forecast([359, 0, 1]);
  for (const path of paths) {
    assert.equal(path[0].horizontalContainment, undefined);
    const { time, horizontalContainment: estimate } = path.at(-1);
    assert.equal(time, 6);
    assert.equal(estimate.horizonS, time);
    assert.equal(estimate.radiusM, 100);
    assert.equal(estimate.cohort, 'lower');
    assert.equal(estimate.probability, estimate.hits / estimate.trials);
  }
  const [constant, turn] = forecast([359, 2, 6]);
  assert.equal(turn.at(-1).horizontalContainment.cohort, 'higher');
  assert.ok(turn.at(-1).horizontalContainment.probability > constant.at(-1).horizontalContainment.probability);
});

test('withholds unsupported probabilities and preserves filter readiness', () => {
  const sparse = forecast([90], 6000);
  assert.equal(sparse[0].at(-1).horizontalContainment, null);
  assert.equal(sparse[1], null);
  const stale = forecast([90, 90, 90], 10_001);
  assert.equal(stale[0].at(-1).horizontalContainment, null);
  assert.equal(stale[1], null);
  const future = forecast([90, 90, 90], 2000);
  assert.equal(future[0].at(-1).horizontalContainment, null);
});
