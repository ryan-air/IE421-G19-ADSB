import assert from 'node:assert/strict';
import {readFile, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';
import {firstSampleSeconds, matchBeamSample} from './dashboard-replay.cjs';
import {parseMeasurements, repliesThrough} from '../matlab/beamforming/replay-rf.mjs';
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
  for (const preset of presets.filter(p => p.id.includes('-sparse-'))) {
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

test('December 14 replay aligns the measured events and preserves skipped windows', async () => {
  const clip = new URL('../coherent/dec14-192114-rx1.adsbrec', import.meta.url);
  const match = await matchBeamSample(clip);
  assert.equal(match.recording, 'dec14-192114');
  const report = JSON.parse(await readFile(new URL('../matlab/beamforming/dec14-192114.json', import.meta.url)));
  const rf = await readFile(new URL('../matlab/beamforming/dec14-192114-rf.jsonl', import.meta.url), 'utf8');
  const evidence = parseMeasurements(rf, report);
  for (const [key, track] of Object.entries(report.tracks)) {
    assert.ok(match.firstSampleSeconds <= track.trials[0].start);
    assert.ok(evidence.tracks.get(key).length);
    for (const row of track.trials) {
      if (row.status !== 'scored') {
        assert.equal(row.weighted, undefined);
        continue;
      }
      assert.equal(row.beam, row.union + row.additions.length - row.missedByBeam);
      assert.equal(row.weighted.count, row.beam + row.weighted.restored.length + row.weighted.added.length);
    }
  }
});

test('helicopter replay pairs each track with its own beam windows and receiver forecasts', async () => {
  const id = 'dec14-helicopters';
  const clip = new URL('../coherent/' + id + '-rx1.adsbrec', import.meta.url);
  const match = await matchBeamSample(clip);
  assert.equal(match.recording, id);
  const base = new URL('../matlab/beamforming/', import.meta.url);
  const report = JSON.parse(await readFile(new URL(id + '.json', base)));
  const rf = parseMeasurements(await readFile(new URL(id + '-rf.jsonl', base), 'utf8'), report);
  assert.deepEqual(Object.keys(report.tracks).sort(), ['A0B659', 'A4F110']);
  for (const [icao, track] of Object.entries(report.tracks)) {
    assert.equal(track.callsign, icao === 'A4F110' ? 'N4174L' : 'N145MC');
    assert.equal(track.trials.length, 44);
    assert.equal(track.trials[0].start, 24);
    assert.equal(track.trials.at(-1).end, 288);
    assert.ok(rf.tracks.get(icao).length);
    const scored = track.trials.filter(r => r.status === 'scored');
    assert.ok(scored.length > 0 && scored.length < track.trials.length);
    for (const row of scored) {
      assert.equal(row.weighted.count, row.beam + row.weighted.added.length + row.weighted.restored.length);
      assert.equal(row.weighted.missed, row.missedByBeam - row.weighted.restored.length);
    }
    assert.deepEqual(track.kalman.map(k => k.receiver), ['RX1', 'RX2', 'RTL-SDR']);
    for (const k of track.kalman) {
      assert.equal(k.icao, icao);
      assert.ok(k.trials.every(t => t.targetMs - t.cutoffMs === k.horizonSeconds * 1000));
      for (const [group, counts] of Object.entries(k.counts)) {
        for (const [i, field] of ['constantVelocityErrorM', 'turnAwareErrorM'].entries()) {
          const trials = k.trials.filter(t => t.cohort === group && Number.isFinite(t[field]));
          assert.deepEqual(counts[i], [trials.filter(t => t[field] <= k.radiusM).length, trials.length]);
        }
      }
    }
  }
});

test('demo map reproduces the six RX1 trials and locates unique additions inside recorded track segments', async () => {
  const {mapEvents, replyPosition, trackSegments} = await import('../matlab/beamforming/helicopter-map.mjs');
  const report = JSON.parse(await readFile(new URL('../matlab/beamforming/dec14-helicopters.json', import.meta.url)));
  for (const [icao, track] of Object.entries(report.tracks)) {
    const events = mapEvents(track);
    const replies = events.filter(e => e.kind !== 'forecast');
    assert.equal(replies.length, icao === 'A4F110' ? 11 : 9);
    assert.equal(replies.filter(e => e.kind === 'weighted').length, icao === 'A4F110' ? 3 : 2);
    assert.equal(new Set(replies.map(e => [e.reply.tick,e.reply.payload].join('/'))).size, replies.length);
    assert.ok(replies.every(e => e.position?.every(Number.isFinite)));
    const segments = trackSegments(track.fixes);
    assert.deepEqual(segments.flat(), track.fixes);
    assert.equal(replyPosition(track.fixes, (segments[0].at(-1)[0] + segments[1][0][0])/2), null);
    const forecasts = events.filter(e => e.kind === 'forecast');
    assert.equal(forecasts.length, 3);
    for (const {trial} of forecasts) {
      const [lat,lon] = trial.map.reference;
      for (const [key,error] of [['constantVelocity',trial.constantVelocityErrorM],['turnAware',trial.turnAwareErrorM]]) {
        const path = trial.map[key];
        assert.equal(path.length, error === undefined ? 0 : 20);
        if (!path.length) continue;
        assert.ok(path.every(p => p.length === 3 && p.every(Number.isFinite)));
        const [endLat,endLon] = path.at(-1);
        const distance = 60*1852*Math.hypot(endLat-lat, (endLon-lon)*Math.cos(lat*Math.PI/180));
        assert.ok(Math.abs(distance - error) < 0.001);
      }
    }
  }
});

test('helicopter demo combines 62 distinct replies while preserving the scored pass', async () => {
  const {demoTracks, mapEvents, visibleAt} = await import('../matlab/beamforming/helicopter-map.mjs');
  const base = new URL('../matlab/beamforming/', import.meta.url);
  const report = JSON.parse(await readFile(new URL('dec14-helicopters.json', base)));
  const recovery = JSON.parse(await readFile(new URL('dec14-geometry.json', base)));
  const original = structuredClone(report);
  assert.throws(() => demoTracks(report, {...recovery, inputs:[...recovery.inputs].reverse()}), /recording/);
  const combined = demoTracks(report, recovery);
  const selected = mapEvents(combined.A4F110).find(e => e.reply?.payload === '8FA4F1105882A76F730FB312981F');
  assert.equal(selected.kind, 'equal');
  assert.equal(selected.seconds.toFixed(3), '173.079');
  for (const [icao, track] of Object.entries(combined)) {
    const first = icao === 'A4F110';
    const events = mapEvents(track);
    const replies = events.filter(e => e.reply);
    const countAt = seconds => replies.filter(e => visibleAt(e, seconds)).length;
    assert.equal(countAt(160.720), first ? 9 : 16);
    assert.equal(countAt(selected.seconds), first ? 10 : 26);
    assert.equal(replies.length, first ? 20 : 42);
    assert.equal(replies.filter(e => e.kind === 'weighted').length, first ? 5 : 10);
    assert.equal(new Set(replies.map(e => e.reply.tick)).size, replies.length);
    assert.ok(replies.every(e => e.position?.every(Number.isFinite)));
    assert.equal(replies.filter(e => e.location.startsWith('last fix')).length, first ? 0 : 3);
    assert.equal(events.filter(e => e.kind === 'forecast').length, 3);
    assert.equal(track.fixes.length - report.tracks[icao].fixes.length, first ? 4 : 12);
    assert.equal(recovery.tracks[icao].length, first ? 9 : 33);
    for (const reply of recovery.tracks[icao]) {
      const event = replies.find(e => e.reply.tick === reply.tick);
      assert.equal(event.reply.payload, reply.payload);
      assert.equal(event.kind, reply.weights.includes('1:1') ? 'equal' : 'weighted');
      if (event.kind === 'weighted') assert.deepEqual(event.reply.paths, reply.weights);
      if (reply.position) assert.deepEqual(event.position, reply.position);
      const window = track.trials.find(w => w.start <= event.seconds && event.seconds < w.end);
      assert.equal(window.status, 'insufficient phase calibration');
      assert.equal(visibleAt(event, (reply.tick - 1) / 12e6), false);
      assert.equal(visibleAt(event, reply.tick / 12e6), true);
    }
  }
  assert.deepEqual(report, original);
});

test('a reply in a gap can only use a fix from the preceding five seconds', async () => {
  const {mapEvents} = await import('../matlab/beamforming/helicopter-map.mjs');
  const additions = [9, 15, 16].map(s => ({tick:s * 12e6}));
  const fixes = [[10, 41, -87, 600], [30, 42, -88, 700]];
  const events = mapEvents({fixes, trials:[{additions}], kalman:[{receiver:'RX1', trials:[]}]});
  assert.deepEqual(events.map(e => e.position), [null, fixes[0].slice(1), null]);
  assert.match(events[1].location, /last fix 5.00 s earlier/);
});

test('shared helicopter clock wraps and reveals events at their recorded boundaries', async () => {
  const {playbackTime, visibleAt} = await import('../matlab/beamforming/helicopter-map.mjs');
  assert.equal(playbackTime(8, 9, 289, false), 9);
  assert.equal(playbackTime(291, 9, 289, false), 289);
  assert.equal(playbackTime(289, 9, 289, true), 9);
  assert.equal(playbackTime(571, 9, 289, true), 11);
  const reply = {kind:'weighted', seconds:38.377};
  const forecast = {kind:'forecast', seconds:26.392, trial:{targetMs:32392}};
  for (const e of [forecast,reply]) {
    assert.equal(visibleAt(e, null), true);
    assert.equal(visibleAt(e, e.seconds - .001), false);
    assert.equal(visibleAt(e, e.seconds), true);
  }
  assert.equal(visibleAt(forecast, 32.391), true);
  assert.equal(visibleAt(forecast, 32.392), false);
  assert.equal(visibleAt(reply, 288), true);
  assert.equal(visibleAt(reply, playbackTime(291, 9, 289, true)), false);
});
