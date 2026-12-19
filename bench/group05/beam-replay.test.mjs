import assert from 'node:assert/strict';
import {readFile, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {firstSampleSeconds, matchBeamSample} from './dashboard-replay.cjs';
import {repliesThrough} from '../matlab/beamforming/replay-rf.mjs';
import {passAtTime, steeringLabel} from '../matlab/beamforming/pass-replay.mjs';

test('offer paired measurements only on the exact RX1 replay and align its first radio tick', async t => {
  const file = new URL('../coherent/dec09-later-rx1.adsbrec', import.meta.url);
  assert.deepEqual(await matchBeamSample(file), {recording: 'dec09-later', firstSampleSeconds: 2367058 / 12e6});
  const changed = await readFile(file);
  changed[100] ^= 1;
  const dir = await mkdtemp(join(tmpdir(), 'beam-replay-test-'));
  t.after(() => rm(dir, {recursive: true, force: true}));
  await writeFile(join(dir, 'other'), changed);
  assert.equal(await matchBeamSample(join(dir, 'other')), null);
  assert.equal(await firstSampleSeconds(join(dir, 'other')), 2367058 / 12e6);
});

test('show fixes and additional replies only when their recorded times have passed', async () => {
  const report = JSON.parse(await readFile(new URL('../matlab/beamforming/dec09-later.json', import.meta.url)));
  const pass = report.tracks.AA46CB;
  const t = pass.trials.flatMap(row => row.additions)[0].tick / 12e6;
  assert.equal(passAtTime(pass, t - 0.00001).total, 0);
  assert.equal(passAtTime(pass, t).total, 1);
  assert.ok(passAtTime(pass, t).fixes.every(fix => fix[0] <= t));
  assert.equal(passAtTime(pass, 30).row.start, 30);
  assert.equal(passAtTime(pass, 96).row, undefined);
  assert.equal(passAtTime(pass, 96).total, 6);
  for (const id of ['A082AC', 'A50192']) {
    const rows = report.tracks[id].trials;
    assert.equal(rows.length, 12);
    for (const row of rows) {
      assert.equal(row.fixedStatus, 'insufficient phase calibration');
      assert.equal(row.status, 'scored');
      assert.equal(row.beam, row.union - row.missedByBeam + row.additions.length);
      for (let i = 0; i < 6; i++) {
        const second = row.start + i;
        assert.equal(row.phaseFits[i].second, second);
        assert.match(steeringLabel(row, second + .5), /Phase tracking · RX2 -?\d+°/);
      }
    }
  }
  assert.match(steeringLabel(pass.trials[0], 24), /Fixed RX2 phase/);
});

test('replay includes only this aircraft’s elapsed replies, including ties at the cursor', () => {
  const events = [12, 48, 48, 90].map(tick => ({tick}));
  assert.equal(repliesThrough(events, 0, 12), 0);
  assert.equal(repliesThrough(events, 3.99, 12), 1);
  assert.equal(repliesThrough(events, 4, 12), 3);
  assert.equal(repliesThrough(events, 12, 12), 4);
  assert.equal(repliesThrough([], 12, 12), 0);
});

test('recovered windows match their own RX1 clips, IQ clock and exact gain/loss counts', async () => {
  const presets = JSON.parse(await readFile(new URL('./beam-replay-presets.json', import.meta.url)));
  for (const preset of presets.slice(1)) {
    const file = new URL('../coherent/' + preset.file, import.meta.url);
    const clock = await matchBeamSample(file);
    assert.equal(clock.recording, preset.id);
    const report = JSON.parse(await readFile(new URL('../matlab/beamforming/' + preset.id + '.json', import.meta.url)));
    for (const pass of Object.values(report.tracks)) {
      assert.ok(clock.firstSampleSeconds <= pass.trials[0].start);
      for (const row of pass.trials) {
        assert.ok(row.originalEligibleSeconds < 6);
        assert.equal(row.phaseFits.filter(fit => Number.isFinite(fit.phaseRad)).length, 6);
        assert.equal(row.beam, row.union + row.additions.length - row.missedByBeam);
        for (const e of row.additions) {
          assert.equal(typeof e.matlab.beam, 'boolean');
          assert.equal(passAtTime(pass, e.tick/12e6).last.payload, e.payload);
        }
      }
    }
  }
});

test('weighted AAL2814 replay counts receiver recoveries separately from new replies', async () => {
  const url = new URL('../matlab/beamforming/dec09-sparse-082727.json', import.meta.url);
  const {tracks} = JSON.parse(await readFile(url));
  const pass = tracks.A082AC;
  assert.equal(pass.trials.reduce((n,r) => n + r.weighted.count, 0), 200);
  assert.equal(pass.trials.reduce((n,r) => n + r.weighted.missed, 0), 0);
  const added = pass.trials.flatMap(r => r.weighted.added);
  assert.equal(added.length, 1);
  assert.ok(added.every(e => e.matlabPaths.length && !e.rx1 && !e.rx2 && !e.equal));
  assert.equal(passAtTime(pass, 96).total, 4);
  assert.equal(passAtTime(pass, 96).restored.length, 14);
  for (const row of pass.trials) {
    assert.equal(row.weighted.count, row.beam + row.weighted.restored.length + row.weighted.added.length);
    assert.equal(row.weighted.missed, row.missedByBeam - row.weighted.restored.length);
    for (const e of row.weighted.restored) {
      assert.ok(e.rx2 && !e.equal && e.paths.length);
      assert.ok(!passAtTime(pass, (e.tick-1)/12e6).restored.includes(e));
      assert.ok(passAtTime(pass, e.tick/12e6).restored.includes(e));
    }
  }
});
