import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {test} from 'node:test';
import {bearings, pathAt, fitReference, validateSite} from '../matlab/beamforming/site-trace.mjs';
import {parseMeasurements, describeSite, windowSnr} from '../matlab/beamforming/replay-rf.mjs';

import {directPaths} from '../coherent/export_pass_paths.mjs';

const report = JSON.parse(await readFile(new URL('../matlab/beamforming/dec09-later.json', import.meta.url)));
const raw = await readFile(new URL('../matlab/beamforming/dec09-later-rf.jsonl', import.meta.url), 'utf8');

test('RF measurements match every recorded track window and every additional payload and tick', () => {
  assert.throws(() => parseMeasurements(raw, {...report, inputs: []}), /provenance/);
  const {tracks} = parseMeasurements(raw, report);
  for (const [id, events] of tracks) {
    assert.deepEqual(events.map(e => e.tick), events.map(e => e.tick).sort((a,b) => a-b));
    for (const row of report.tracks[id].trials) {
      const window = events.filter(e => row.start <= e.tick / 12e6 && e.tick / 12e6 < row.end);
      assert.equal(window.length, row.union + (row.additions?.length || 0));
      assert.deepEqual(window.filter(e => e.source === 'beam addition').map(e => [e.tick,e.payload]),
        (row.additions || []).map(e => [e.tick,e.payload]));
      if (row.status !== 'scored') assert.ok(window.every(e => e.snrDb[2] === null));
    }
  }
  const events = tracks.get('AA46CB');
  assert.equal(events.filter(e => e.snrDb.every(Number.isFinite)).length, 143);
  assert.match(windowSnr(events, report.tracks.AA46CB.trials[0]), /matched replies/);
});

const site = {rx1: [0,0,20], baroToEllipsoidOffsetM: 0, baselineEnuM: [0.13,0,0],
  inputs: report.inputs, source: 'unit test', calibration: {icao: 'AA46CB', interval: [0,3]},
  reflector: {source: 'test plane', eastM: [-10,10], northM: [-10,10], upM: -10}};

test('finite horizontal reflector gives analytic excess delay and rejects gaps and off-surface bounces', () => {
  validateSite(site, report);
  assert.throws(() => validateSite({...site, inputs: []}, report), /IQ inputs/);
  const fixes = [[0,0,0,120 / .3048], [4,0,0,120 / .3048]];
  const path = pathAt(site, fixes, 2);
  assert.ok(Math.abs(path.directM - 100) < 1e-6);
  assert.ok(Math.abs(path.reflectedM - 120) < 1e-6);
  assert.ok(Math.abs(path.excessNs - 20e9 / 299792458) < 1e-6);
  assert.equal(pathAt(site, [fixes[0],[6,...fixes[1].slice(1)]], 2), null);
  assert.equal(pathAt(site, fixes, 5), null);
  assert.equal(pathAt({...site, reflector: {...site.reflector, eastM: [2,10]}}, fixes, 2).bounce, undefined);
});

test('circular reference fit preserves sign, competing azimuths and held-out aircraft', () => {
  const pass = {fixes: [[0,.01,0,1000],[4,.01,0,1000]]};
  const events = [179,-179,180].map((deg,i) => ({payload: '8DAA46CB', tick: i * 12e6,
    source: 'RX1+RX2', snrDb: [10,10,null], rx2MinusRx1Deg: deg}));
  const cal = fitReference(site, {tracks:{AA46CB:pass}}, events);
  assert.equal(cal.n, 3);
  assert.ok(Math.abs(Math.abs(cal.offsetDeg) - 180) < 1e-6);
  assert.deepEqual(bearings([.13,0,0],0,0), [0,180]);
  assert.ok(bearings([1,0,0],0,0).length > 2);
  assert.deepEqual(bearings([0,0,.2],.2,15), []);
  assert.deepEqual(bearings([.01,0,0],0,180), []);
  const atEnd = {...events[0], tick: 3 * 12e6};
  assert.match(describeSite(site, cal, 'AA46CB', pass, atEnd).text, /bearing unavailable/);
  assert.match(describeSite(site, cal, 'OTHER', pass, events[0]).text, /bearing unavailable/);
  assert.match(describeSite(site, cal, 'OTHER', pass, atEnd).text, /azimuth candidates/);
  assert.equal(fitReference(site, {tracks:{AA46CB:pass}}, events.slice(0,2)).offsetDeg, null);
  assert.equal(fitReference(site, {tracks:{AA46CB:pass}}, events.map((e,i) =>
    ({...e, rx2MinusRx1Deg:i*120}))).offsetDeg, null);
});


test('export direct paths at reply time without an orientation or a reflector', () => {
  const input = {...site, rx1:[5,7,20], calibration:null, reflector:null};
  const track = {callsign:'TEST', fixes:[[0,5,7,120/.3048],[4,5,7,120/.3048]],
    trials:[{additions:[{tick:24e6,payload:'example'},{tick:60e6,payload:'gap'}]}]};
  const data = directPaths({inputs:report.inputs, tracks:{TEST:track}}, input, 'TEST');
  assert.equal(data.missingFixes, 1);
  assert.equal(data.features.length, 1);
  const ray = data.features[0];
  assert.equal(ray.properties.payload, 'example');
  assert.deepEqual(ray.geometry.coordinates[0], [7,5,20]);
  assert.ok(Math.abs(ray.properties.distanceM - 100) < 1e-6);
  assert.ok(Math.abs(ray.properties.travelTimeUs - 100e6/299792458) < 1e-6);
});

test('recording export covers all aircraft and emits bounded modeled bounces with WGS84 coordinates', () => {
  const installation = {...site, rx1:[45, 7, 100], calibration:null};
  delete installation.inputs;
  const track = {callsign:'X', fixes:[[0,45,7,200/.3048],[1,45,7,200/.3048]],
    events:[{tick:6e6,payload:'event'}]};
  const recording = {schema:'adsb-recording-rf-v1',clockHz:12e6,inputs:['x','y'],tracks:{A:track,B:track}};
  const paths = directPaths(recording, installation, '*', true);
  assert.deepEqual(paths.features.map(f => f.properties.icao), ['A','A','B','B']);
  const bounce = paths.features[1];
  const [lon,lat,height] = bounce.geometry.coordinates[1];
  assert.ok(Math.abs(height-90)<1e-6 && Math.abs(lon-7)<1e-8 && Math.abs(lat-45)<1e-8);
  assert.ok(Math.abs(bounce.properties.distanceM-120)<1e-6);
  assert.throws(() => directPaths(recording, {...installation,inputs:['other']}, '*'), /IQ inputs/);
});
