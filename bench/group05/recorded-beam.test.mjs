import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import {runInNewContext} from 'node:vm';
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

test('a delayed recording cannot replace a newer selection or undo Clear', async () => {
  const source = await readFile(new URL('./recorded-beam-map.js', import.meta.url), 'utf8');
  const frame = {contentWindow: {}};
  const clear = {};
  const panel = {querySelector: () => frame, close() {}};
  const elements = {'beamforming-panel': panel, 'beamforming-clear': clear,
    'beamforming-open': {addEventListener() {}}};
  let receive;
  const report = {tracks: {A: {fixes: [[0, 41, -87, 1000]]}}};
  const waiting = new Map();
  const loader = {
    recordings: [{id: 'first'}, {id: 'second'}],
    loadRecording: id => new Promise(resolve => waiting.set(id, resolve))
  };
  const viewer = {
    selectionIndicator: {viewModel: {computeScreenSpacePosition: position => position}},
    selectedEntityChanged: {addEventListener() {}},
    entities: {add: e => e, remove() {}}, camera: {flyToBoundingSphere() {}}
  };
  const context = {
    document: {getElementById: id => elements[id]}, location: {origin: 'local'},
    window: {addEventListener(type, fn) { if (type === 'message') receive = fn; }},
    loader, URLSearchParams,
    Cesium: {Cartesian3: class {static fromDegrees() { return 1; }}, Cartesian2: class {}, Color: {},
      BoundingSphere: {fromPoints: () => ({radius: 1})}, HeadingPitchRange: class {}}
  };
  const script = source.replace("await import('./beamforming/recordings.mjs')", 'loader');
  runInNewContext(script + '\nbindRecordedBeamMap', context)(viewer);
  const select = recording => receive({origin: 'local', source: frame.contentWindow,
    data: {type: 'beamforming-map-pass', recording, track: 'A'}});
  const first = select('first');
  const second = select('second');
  waiting.get('second')(report);
  await second;
  waiting.get('first')(report);
  await first;
  assert.equal(viewer.selectedEntity.id, 'beam-pass-second-A');
  const pending = select('first');
  clear.onclick();
  waiting.get('first')(report);
  await pending;
  assert.equal(clear.hidden, true);
});
