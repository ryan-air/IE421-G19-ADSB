import assert from 'node:assert/strict';
import test from 'node:test';
import { airborneOutlook, geometricDoppler, projectedHeight, surfacePath, verticalState, windEstimate, windVelocity } from '../src/flight_models.mjs';
import { observationVariance } from '../src/turn_forecast.mjs';
import { sixSecondForecasts } from '../src/six_second_forecast.mjs';
import { ForecastObservations } from '../src/forecast_observations.mjs';

const now = 10000;
const input = { lat: 41, lon: -87, altitude: 25000, altitudeReference: 'barometric', gs: 240, track: 90, adsb_version: 2 };
const positions = [0, 5000, now].map(timestamp => ({ ...input, timestamp, lon: input.lon + timestamp / 1e6 }));
const motion = { timestamp: now, hasGS: true, gs: 240, track: 90, nacv: 3, hasDiff: true, diffFt: 250, hasRate: true, vr: 1500, vrGnss: false };
const intent = { timestamp: now, valid: 15, altFt: 26000, heading: 90, qnh: 1013.25, ap: true, hold: true };
const a = { ...input, observation: { motion, intent } };
const entry = { aircraft: a, positions, velocities: positions.map(p => ({ timestamp: p.timestamp, speed: 240, track: 90 })) };

test('position and velocity noise respect version, category and unknown codes', () => {
  assert.equal(observationVariance({adsb_version: 2,nac_p: 9}), (30/2.44775)**2);
  assert.equal(observationVariance({adsb_version: 0,nuc_p: 7,nac_p: 10}), (92.6/2.44775)**2);
  assert.equal(observationVariance({adsb_version: 3,nac_p: 9}),144);
  assert.equal(observationVariance({adsb_version: 2,nacv: 1},true),(10/2.44775)**2);
  assert.equal(observationVariance({adsb_version: 1,nacv: 7},true),2.25);
});

test('vertical bias keeps mixed altitude datums separate and selected altitude only affects the projection', () => {
  const different = [...positions.slice(0,-1), {...positions.at(-1), altitudeReference:'gnss', altitude:25250}];
  const v = verticalState({...entry,positions:different},now);
  assert.ok(Math.abs(v.altitude-25250)<5);
  assert.ok(Math.abs(v.diffFt-250)<1);
  const vertical = { altitude:25000, reference:'barometric', rateFps:25 };
  const captured = projectedHeight(a,vertical,now,300);
  assert.ok(captured.capture && Math.abs(captured.altitude - 26000) < 1e-6);
  assert.deepEqual(projectedHeight(a,vertical,now,6),{altitude:25150,capture:false});
  assert.equal(projectedHeight(a,vertical,now+16000,300).capture,false);
  assert.equal(projectedHeight({...a,observation:{intent,advisory:{timestamp:now,active:true}}},vertical,now,300).capture,false);
  const paths = sixSecondForecasts(entry,now);
  assert.ok(Number.isFinite(airborneOutlook(entry,now,vertical,paths).lat));
});

test('surface stop and taxi use surface observations and do not climb', () => {
  for (const speed of [0,20]) {
    const surface = {aircraft:{...input,on_ground:true,altitude:null,gs:speed},positions:[positions[0]],velocities:[{timestamp:0,speed,track:90}]};
    const end = surfacePath(surface,0).at(-1);
    assert.equal(end.altitude,0);
    assert.equal(surfacePath({...surface, velocities: []}, 0), null);
    assert.ok(speed ? end.lon>input.lon : Math.abs(end.lon-input.lon)<1e-10);
  }
});

test('wind requires concurrent TAS and true heading; geometric Doppler changes sign with range rate', () => {
  const aircraft = {...a,heading_ref:'true',air_data_source:'adsb',observation:{motion,air:{timestamp:now,tas:true,hasAir:true,airspeed:200,heading:90}}};
  const wind = windEstimate(aircraft,now);
  assert.ok(Math.abs(wind.east-40*1852/3600)<1e-8);
  assert.equal(windEstimate({...aircraft,heading_ref:'magnetic'},now),null);
  assert.equal(windEstimate(aircraft,now+7000),null);
  const bridged = windVelocity({...aircraft,observation:{air:aircraft.observation.air}}, {...wind,timestamp:now-1000},now);
  assert.ok(Math.abs(bridged.speed-240)<1e-8);
  const site = {lat:0,lon:0,heightM:0};
  const d = geometricDoppler({lat:0,lon:0.01},0,100,0,0,site);
  assert.ok(Math.abs(d.hz + 1090e6*100/299792458)<0.01);
  assert.ok(geometricDoppler({lat:0,lon:0.01},0,-100,0,0,site).hz>0);
  assert.equal(geometricDoppler(input,null,100,0,0,site),null);
});

test('map observations are session-scoped, causal for history, and expire', () => {
  const obs = new ForecastObservations(), session='0123456789';
  const prefix='forecast '+Buffer.from(session).toString('hex')+' 123 ';
  const u=Buffer.alloc(72); u.writeUInt32LE(123,4);
  obs.accept(prefix+'1000000000 intent {"altFt":6000}');
  obs.accept(prefix+'2000000000 intent {"altFt":7000}');
  u.writeBigUInt64LE(1500000000n,8);
  assert.equal(JSON.parse(obs.forUpdate(session,u).subarray(74)).intent.altFt,6000);
  assert.equal(obs.forUpdate('different!',u),u);
  u.writeBigUInt64LE(20000000000n,8);
  assert.equal(obs.forUpdate(session,u),u);
});
