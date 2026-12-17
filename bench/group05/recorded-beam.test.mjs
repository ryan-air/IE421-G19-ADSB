import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import {recordings, summarizePass} from '../matlab/beamforming/recordings.mjs';

test('each recorded track opens a pass with positions, and additions match its ID and window', async () => {
  for (const {file} of recordings) {
    const path = new URL('../matlab/beamforming/' + file, import.meta.url);
    const {tracks} = JSON.parse(await readFile(path, 'utf8'));
    for (const [icao, track] of Object.entries(tracks)) {
      assert.ok(track.fixes.length > 0);
      for (const trial of track.trials.filter(trial => trial.status === 'scored')) {
        for (const event of trial.additions) {
          assert.equal(event.payload.slice(2, 8), icao);
          assert.ok(event.tick >= trial.start * 12e6 && event.tick < trial.end * 12e6);
        }
      }
    }
  }
});

test('gain counts the solo baseline only in scored windows and keeps corroboration separate', () => {
  const track = {trials: [
    {status: 'scored', union: 12, missedByBeam: 3, additions: [
      {matlab: {beam: true, rx1: false, rx2: false}, windowedSingle: false, alsoMagnitude: false},
      {matlab: {beam: true, rx1: true, rx2: false}, windowedSingle: false, alsoMagnitude: true}
    ]},
    {status: 'insufficient calibration', union: 8}
  ]};
  assert.deepEqual(summarizePass(track), {
    scored: 1, attempted: 2, baseline: 12, allBaseline: 20, lost: 3,
    newReplies: 2, beyondMagnitude: 1, corroborated: 1
  });
});
