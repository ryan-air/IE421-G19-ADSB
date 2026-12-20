import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {opticalFrame} from './optical-replay.js';

test('optics selects the same frame after pause or reverse seek and clears on expiry', () => {
  const data = {holdMs:250, frames:[{ms:100}, {ms:700}]};
  assert.equal(opticalFrame(data, 99), undefined);
  assert.equal(opticalFrame(data, 100), data.frames[0]);
  assert.equal(opticalFrame(data, 349), data.frames[0]);
  assert.equal(opticalFrame(data, 350), undefined);
  assert.equal(opticalFrame(data, 701), data.frames[1]);
  assert.equal(opticalFrame(data, 701), data.frames[1]);
  assert.equal(opticalFrame(data, 101), data.frames[0]);
  assert.equal(opticalFrame(data, 950), undefined);
});

test('the synthetic example contains all association states and normalized ECEF rays', () => {
  const demo = JSON.parse(readFileSync(new URL('./optical-demo.json', import.meta.url)));
  assert.equal(demo.synthetic, true);
  assert.equal(opticalFrame(demo, 0), demo.frames[0]);
  for (const frame of demo.frames) {
    assert.deepEqual(frame.observations.map(row => row.status), ['matched','ambiguous','unmatched']);
    for (const row of frame.observations) assert.ok(Math.abs(Math.hypot(...row.direction) - 1) < 1e-10);
  }
});
