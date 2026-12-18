import assert from 'node:assert/strict';
import {readFile, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {firstSampleSeconds, matchBeamSample} from './dashboard-replay.cjs';
import {repliesThrough} from '../matlab/beamforming/replay-rf.mjs';
import {passAtTime} from '../matlab/beamforming/pass-replay.mjs';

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
  assert.equal(passAtTime(report.tracks.A082AC, 30).row.status, 'insufficient phase calibration');
});

test('replay includes only this aircraft’s elapsed replies, including ties at the cursor', () => {
  const events = [12, 48, 48, 90].map(tick => ({tick}));
  assert.equal(repliesThrough(events, 0, 12), 0);
  assert.equal(repliesThrough(events, 3.99, 12), 1);
  assert.equal(repliesThrough(events, 4, 12), 3);
  assert.equal(repliesThrough(events, 12, 12), 4);
  assert.equal(repliesThrough([], 12, 12), 0);
});
