import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {test} from 'node:test';
import {avoidanceFrames, observation, replayFrames, transitions} from './centennial-track.mjs';

const data = JSON.parse(await readFile(new URL('./centennial-data.json', import.meta.url), 'utf8'));
const [metro, cirrus] = data.tracks;

test('a measured position is unavailable until its report arrives', () => {
  // A position measured at T−80 s reaches the FAA export 256 ms later.
  assert.equal(observation(metro, -80).report, -80791);
  assert.equal(observation(metro, -79.745).report, -80791);
  assert.equal(observation(metro, -79.744).report, -79744);
  assert.deepEqual(observation(metro, -60), {
    hex: 'A2CEE7', label: 'N280KL', report: -60885, lat: 39.65867, lon: -104.853451,
    alt_baro: 7100, baro_rate: -768, gs: 126, track: 180,
  });
});

test('withhold missing, stale or future motion data before evaluating a pair', () => {
  assert.equal(observation(cirrus, -120), null);
  const atZero = (position, velocity) => observation({
    ...metro, samples: [[-1, position, velocity, ...metro.samples.at(-1).slice(3)]],
  }, 0);
  assert.ok(atZero(-3000, -3000));
  for (const bad of [-3001, 1]) {
    assert.equal(atZero(bad, -100), null);
    assert.equal(atZero(-100, bad), null);
  }
  const missing = {...cirrus, samples: []};
  assert.throws(() => replayFrames({tracks: [metro, missing]}, assert.fail),
    /Incomplete flight data at T-60/);
});

// Use a controlled alert tick independent of the map's scoring parameters.
function alertFrom(second) {
  const start = observation(cirrus, second).report;
  return (A, B) => B.report < start ? null : {A, B, level: 'yellow'};
}

test('without an alert or with only a final-tick alert, preserve the recorded encounter', () => {
  const recorded = replayFrames(data, () => null);
  assert.equal(recorded.length, 61);
  for (const [i, frame] of recorded.entries()) {
    assert.equal(frame.second, i - 60);
    assert.ok(frame.A.report <= frame.second * 1000);
    assert.ok(frame.B.report <= frame.second * 1000);
  }
  assert.deepEqual(transitions(recorded), []);
  assert.deepEqual(avoidanceFrames(recorded, () => null), recorded);
  const late = replayFrames(data, alertFrom(0));
  assert.deepEqual(avoidanceFrames(late, alertFrom(0)), late);
});

test('branch at the first alert, rescore the maneuver and keep the Cirrus on its measured path', () => {
  for (const trigger of [-60, -27, -16, -1]) {
    const recorded = replayFrames(data, alertFrom(trigger));
    const original = structuredClone(recorded);
    const frames = avoidanceFrames(recorded, () => null);
    assert.deepEqual(recorded, original);
    assert.equal(frames.length, 61);
    for (const [i, frame] of frames.entries()) {
      assert.equal(frame.second, recorded[i].second);
      assert.deepEqual(frame.B, recorded[i].B);
      if (frame.second <= trigger) assert.deepEqual(frame, recorded[i]);
      else {
        assert.equal(frame.A.simulated, true);
        assert.equal(frame.A.hex, metro.hex);
        assert.equal(frame.A.report, undefined);
        assert.equal(frame.alert, null);
      }
    }
  }
});

test('later Swearingen reports cannot influence the simulated path or its assessments', () => {
  const evaluate = alertFrom(-27);
  const recorded = replayFrames(data, evaluate);
  const expected = avoidanceFrames(recorded, evaluate);
  for (const frame of expected.filter(f => f.second > -27)) {
    assert.deepEqual(frame.alert.A, frame.A);
    assert.deepEqual(frame.alert.B, frame.B);
  }
  const altered = structuredClone(recorded);
  for (const {second, A} of altered) {
    if (second > -27) Object.assign(A, {lat: 40, lon: -105, alt_baro: 8000, gs: 200, track: 90, baro_rate: 0});
  }
  assert.deepEqual(avoidanceFrames(altered, evaluate), expected);
});

test('the Swearingen turns left 45 degrees at constant speed and levels off over six seconds', () => {
  const recorded = replayFrames(data, alertFrom(-44));
  const turn = avoidanceFrames(recorded, () => null).filter(f => f.second >= -44).map(f => f.A);
  const start = turn[0];
  const bank = turn.slice(1).map(a => a.bankDeg);
  assert.ok(bank[0] > 0 && bank[0] < 25);
  assert.ok(Math.abs(Math.max(...bank) - 25) < 1e-6);
  assert.ok(bank.findLast(angle => angle > 0) < 25);
  assert.equal(bank.at(-1), 0);
  for (const [i, current] of turn.slice(1).entries()) {
    const previous = turn[i];
    assert.equal(current.gs, start.gs);
    // Check one second of travel in the local tangent plane, allowing for Earth model differences.
    const east = (current.lon - previous.lon) * Math.cos(previous.lat * Math.PI / 180);
    const north = current.lat - previous.lat;
    const distanceNm = 60 * Math.hypot(east, north);
    assert.ok(Math.abs(distanceNm * 3600 - start.gs) < 2);
    const bearing = (Math.atan2(east, north) * 180 / Math.PI + 360) % 360;
    assert.ok(bearing >= current.track - 1 && bearing <= previous.track + 1);
    assert.ok(current.track <= previous.track && current.track >= start.track - 45 - 1e-6);
    if (i < 6) {
      assert.ok(current.baro_rate > previous.baro_rate && current.baro_rate <= 0);
      const changeFt = (previous.baro_rate + current.baro_rate) / 120;
      assert.ok(Math.abs(current.alt_baro - previous.alt_baro - changeFt) < 1e-6);
    } else {
      assert.ok(current.baro_rate === 0);
      assert.equal(current.alt_baro, turn[6].alt_baro);
    }
  }
  assert.ok(turn[6].baro_rate === 0);
  assert.ok(Math.abs(turn.at(-1).track - (start.track - 45)) < 1e-6);
});

test('the timeline preserves entries, severity changes and clears, ignoring score changes alone', () => {
  const levels = ['yellow', 'yellow', 'orange', 'red', null, null, 'yellow'];
  let calls = 0;
  const frames = replayFrames(data, (A, B) => {
    const level = levels[calls++];
    return level ? {A, B, level, score: calls / 10} : null;
  });
  assert.equal(calls, frames.length);
  assert.equal(frames[0].alert.A, frames[0].A);
  assert.equal(frames[0].alert.B, frames[0].B);
  assert.deepEqual(transitions(frames).map(({second, alert}) => [second, alert?.level ?? null]), [
    [-60, 'yellow'], [-58, 'orange'], [-57, 'red'], [-56, null], [-54, 'yellow'], [-53, null],
  ]);
});
