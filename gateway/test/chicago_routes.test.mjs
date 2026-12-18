import test from 'node:test';
import assert from 'node:assert/strict';
import {matchChicagoRoute, blendChicagoRoute} from '../src/chicago_routes.mjs';
import {airborneOutlook, verticalState} from '../src/flight_models.mjs';
import {sixSecondForecasts} from '../src/six_second_forecast.mjs';
import {ForecastObservations} from '../src/forecast_observations.mjs';

const now = 20000, utcMs = Date.parse('2026-12-08T12:00:00Z');
// Actual named fix pairs from the two Chicago CIFP cycles.
const benky = [[41.511831,-88.709017],[41.566125,-88.571119]];
const jilyn = [[41.992850,-87.986264],[41.884483,-87.988550]];
const victor = [[41.546419,-88.318411],[41.340975,-88.285231]];

function history([a,b], altitude = 9000) {
  const scale = 111120*Math.cos((a[0]+b[0])*Math.PI/360);
  const east = (b[1]-a[1])*scale, north = (b[0]-a[0])*111120;
  const size = Math.hypot(east,north);
  const track = (Math.atan2(east,north)*180/Math.PI+360)%360;
  const positions = [0,5000,10000,15000,now].map(timestamp => {
    const f = .3 + 100*(timestamp-now)/1000/size;
    return {lat:a[0]+f*(b[0]-a[0]),lon:a[1]+f*(b[1]-a[1]),altitude,altitudeReference:'barometric',timestamp};
  });
  const velocities = positions.map(p => ({timestamp:p.timestamp,speed:100*3600/1852,track}));
  return {aircraft:{...positions.at(-1),observation:{utcMs}},positions,velocities};
}

test('matches directed STAR, SID and airway fixes with bounded displacement', () => {
  for (const [pair,kind,name] of [[benky,'STAR','BENKY6'],[jilyn,'SID','JORJO5'],[victor,'airway','V171']]) {
    const e = history(pair);
    const match = matchChicagoRoute(e,now);
    assert.ok(match?.candidates.some(c => c.leg.kind === kind && c.leg.name === name),name);
    const end = blendChicagoRoute(match,e.aircraft,6);
    assert.ok(end && end.shiftM <= 24);
    if (pair === jilyn) assert.equal(blendChicagoRoute(match,{...e.aircraft,lat:e.aircraft.lat+.3},300),null);
  }
});

test('a vector, divergent selection, stale history or initial vector departure suppresses the prior', () => {
  const e = history(benky);
  e.velocities.at(-1).track += 26;
  assert.equal(matchChicagoRoute(e,now),null);
  const selection = history(benky);
  selection.intents = [5,35].map((heading,i) => ({valid:12,ap:true,heading,timestamp:now-(1-i)*4000}));
  assert.equal(matchChicagoRoute(selection,now),null);
  assert.equal(matchChicagoRoute(history(benky),now+3000),null);
  const departing = history(jilyn,4000);
  departing.positions.forEach(p => {p.altitude += p.timestamp/50;});
  assert.equal(matchChicagoRoute(departing,now),null);
  assert.ok(matchChicagoRoute(history(benky),now));
});

test('future, undated, out-of-cycle, ground and ambiguous continuations fall back', () => {
  const e = history(benky);
  delete e.aircraft.observation.utcMs;
  assert.equal(matchChicagoRoute(e,now),null);
  e.aircraft.observation.captureDay = '2026-12-08';
  assert.ok(matchChicagoRoute(e,now));
  e.aircraft.observation.captureDay = '2026-11-26';
  assert.equal(matchChicagoRoute(e,now),null);
  e.aircraft.observation.utcMs = Date.parse('2026-12-24T09:02:00Z');
  assert.equal(matchChicagoRoute(e,now),null);
  e.aircraft.observation.utcMs = utcMs;
  e.aircraft.on_ground = true;
  assert.equal(matchChicagoRoute(e,now),null);
  e.aircraft.on_ground = false;
  assert.equal(matchChicagoRoute(e,8000),null);
  const match = matchChicagoRoute(e,now);
  const c = match.candidates[0], l = c.leg;
  // Two equally credible continuations diverge just beyond the next fix.
  const branch = lon => ({...c,along:l.size-20,leg:{...l,points:[l.a,l.b,{lat:l.b.lat+.5,lon:l.b.lon+lon}],i:1}});
  assert.equal(blendChicagoRoute({...match,candidates:[branch(.4),branch(-.4)]},{...e.aircraft,lat:e.aircraft.lat+.3},300),null);
});

test('gateway derives historical UTC from the publisher clock in the same session', () => {
  const o = new ForecastObservations(), session = '0123456789';
  o.accept('forecast '+Buffer.from(session).toString('hex')+' 0 40000000000 clock {"utcMs":'+utcMs+'}');
  const u = Buffer.alloc(72);
  u.writeBigUInt64LE(45_000_000_000n,8);
  assert.equal(JSON.parse(o.forUpdate(session,u).subarray(74)).utcMs, utcMs+5000);
  assert.equal(o.forUpdate('newsession',u),u);
});

test('dashboard forecast returns a conditional endpoint and preserves the motion forecast and containment', () => {
  const e = history(benky), v = verticalState(e, now);
  Object.assign(e.aircraft,{gs:e.velocities[0].speed,speed:e.velocities[0].speed,track:e.velocities[0].track});
  const paths = sixSecondForecasts(e, now, v);
  const aided = airborneOutlook(e, now, v, paths);
  assert.equal(aided.shortAlternative?.nextFix,'NEWRK');
  assert.equal(aided.route?.route,'BENKY6');
  e.aircraft.observation = {};
  const plain = airborneOutlook(e,now,v,paths);
  assert.deepEqual([aided.lat,aided.lon,aided.altitude],[plain.lat,plain.lon,plain.altitude]);
  assert.equal(plain.route,null);
  assert.deepEqual(paths,sixSecondForecasts(e,now,v));
});
