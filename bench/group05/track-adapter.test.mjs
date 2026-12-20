import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';
import vm from 'node:vm';

const window = {};
vm.runInNewContext(readFileSync(new URL('./track-adapter.js', import.meta.url), 'utf8'), {window});
const convert = window.group05Tracks.toGroup05;

test('closest approach includes head-on aircraft and respects the horizon', () => {
  const cpa = window.group05Tracks.closestApproach;
  const r = {x: 1000, y: 0, z: 0};
  const v = {x: -100, y: 0, z: 0};
  assert.equal(cpa(r, v, 60).t, 10);
  assert.equal(cpa(r, v, 60).d, 0);
  assert.equal(cpa(r, v, 5).d, 500);
  assert.equal(cpa(r, {x: 1, y: 0, z: 0}, 60), null);
});

test('exact designator lookup does not apply to non-ICAO addresses', () => {
  window.group05Types = {'A0123F': 'A320'};
  const u = frame();
  assert.equal(convert(aircraft, u).icaoType, 'A320');
  u[54] |= 4;
  assert.equal(convert(aircraft, u).icaoType, undefined);
  delete window.group05Types;
});
const aircraft = {
  hex: 'A0123F', lat: 41.88, lon: -87.63, altitude: 8750,
  flight: 'UAL42', heading_ref: 'magnetic', vertical_rate: null, nic: 8,
};

function frame() {
  const u = new Uint8Array(72);
  const v = new DataView(u.buffer);
  v.setBigUint64(8, 1797357600123456789n, true);
  v.setUint16(36, 1234, true);
  v.setUint16(38, 5425, true);
  v.setUint16(64, 7050, true);
  u[54] = 1;
  return u;
}

test('preserve source units, reference, full precision event time and identity', () => {
  const a = convert(aircraft, frame());
  assert.equal(a.hex, 'A0123F');
  assert.equal(a.label, 'UAL42');
  assert.equal(a.alt_baro, 8750);
  assert.equal(a.altitudeReference, 'gnss');
  assert.equal(a.gs, 123.4);
  assert.equal(a.track, 54.25);
  assert.equal(a.heading, 70.5);
  assert.equal(a.heading_ref, 'magnetic');
  assert.equal(a.baro_rate, null);
  assert.equal(a.nic, 8);
  assert.equal(a.eventNs, '1797357600123456789');
});

test('filter classes come from the transmitted emitter category', () => {
  const u = frame();
  for (const [category, expected] of [[0xA1, 'Light Aircraft'], [0xA5, 'Heavy (ADS-B)'],
                                     [0xA7, 'Rotary Wing'], [0xB1, 'Unknown'], [0, 'Unknown']]) {
    u[52] = category;
    const a = convert(aircraft, u);
    assert.equal(a.emitterCategory, category || null);
    assert.equal(a.emitterClass, expected);
  }
});

test('withhold invalid positions and retain missing kinematics as null', () => {
  const u = frame();
  const v = new DataView(u.buffer);
  for (const offset of [36, 38, 64]) v.setUint16(offset, 65535, true);
  const a = convert({...aircraft, flight: '<x>'}, u);
  assert.equal(a.flight, null);
  assert.equal(a.label, aircraft.hex);
  assert.equal(a.gs, null);
  assert.equal(a.track, null);
  assert.equal(a.heading, null);
  assert.equal(convert({...aircraft, altitude: null}, u), null);
  assert.equal(convert({...aircraft, lat: NaN}, u), null);
  assert.equal(convert({...aircraft, lon: 181}, u), null);
});

test('map PostgreSQL positions with UTC precision and their original altitude reference', () => {
  const row = {hex: '00BEEF', callsign: 'TEST123', lat: 41.9, lon: -87.6,
    altitude: 4500, gnss: true, surface: false, eventNs: '1797357600123456000', category: 'A3'};
  const fromPostgres = window.group05Tracks.fromPostgres;
  const a = fromPostgres(row);
  assert.equal(a.hex, '00BEEF');
  assert.equal(a.label, 'TEST123');
  assert.equal(a.eventNs, row.eventNs);
  assert.equal(a.alt_baro, 4500);
  assert.equal(a.altitudeReference, 'gnss');
  assert.equal(a.emitterClass, 'Large (ADS-B)');
  assert.equal(a.gs, null);
  assert.equal(a.track, null);
  assert.equal(fromPostgres({...row, gnss: false}).altitudeReference, 'barometric');
  assert.equal(fromPostgres({...row, altitude: null}), null);
  const surface = fromPostgres({...row, surface: true, altitude: null, gnss: null});
  assert.equal(surface.alt_baro, 0);
  assert.equal(surface.altitudeReference, null);
  assert.equal(surface.surfacePosition, true);
  assert.equal(fromPostgres({...row, lon: 181}), null);
});

test('replay takes over the database source and cancels any outstanding snapshot', async () => {
  const adapterWindow = {};
  const source = {value: 'feed', addEventListener() {}};
  const status = {textContent: ''};
  const pending = [];
  const snapshots = [];
  const sockets = [];
  adapterWindow.startLiveFeed = ({websocketUrl}) => {
    sockets.push(websocketUrl);
    return {stop() {}};
  };
  vm.runInNewContext(readFileSync(new URL('./track-adapter.js', import.meta.url), 'utf8'), {
    window: adapterWindow, URLSearchParams, AbortController, AbortSignal, setTimeout, clearTimeout,
    location: {search: '?source=postgres'},
    document: {getElementById: id => id === 'group05-aircraft-source' ? source : status},
    fetch: (_url, {signal}) => new Promise(resolve => pending.push({signal, resolve})),
  });

  const adapter = adapterWindow.group05Tracks;
  adapter.connect(tracks => snapshots.push(tracks));
  assert.match(status.textContent, /PostgreSQL/);
  adapter.useReplay('ws://localhost/replay');
  assert.ok(pending[0].signal.aborted);
  assert.equal(source.disabled, true);
  assert.deepEqual(sockets, ['ws://localhost/replay']);
  pending[0].resolve({ok: true, json: async () => ({tracks: [{}]})});
  await new Promise(setImmediate);
  assert.equal(snapshots.length, 2); // The initial clear and the source-switch clear.
  assert.match(status.textContent, /replay/);
  adapter.useReplay(null);
  assert.equal(source.disabled, false);
  assert.equal(pending.length, 2);
  assert.match(status.textContent, /PostgreSQL/);
});
