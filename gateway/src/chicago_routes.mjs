// A published ground track is a competing motion hypothesis. Match only recent
// airborne observations. A route never changes a received fix or its covariance.
import { cycles, fixes, routes } from './chicago_navdata.mjs';

const rad = Math.PI / 180;
const metres = 111120;
const metresEast = lat => metres * Math.cos(lat * rad);
const period = cycles.map(c => [c.start, c.end].map(day => Date.parse(day + 'T09:01:00Z')));
const grid = new Map();
const cell = (lat, lon) => Math.floor(4 * lat) + '/' + Math.floor(4 * lon);
const wrap = angle => ((angle + 540) % 360) - 180;
const vectorAirports = [[41.977, -87.908], [41.786, -87.753]];
const point = ([, lat, lon]) => ({lat, lon});
const length = (a, b) => Math.hypot((a.lon-b.lon)*metresEast((a.lat+b.lat)/2), (a.lat-b.lat)*metres);

// A tile need only cover a leg and the lateral matching tolerance.
for (const [kind, airport, name, low, high, ids, cycleIds] of routes) {
  const points = ids.map(i => point(fixes[i]));
  for (let i = 1; i < points.length; i++) {
    const a = points[i-1], b = points[i];
    const scale = metresEast((a.lat+b.lat)/2);
    const east = (b.lon-a.lon)*scale, north = (b.lat-a.lat)*metres;
    const size = Math.hypot(east,north);
    if (size < 50) continue;
    const leg = {a, b, scale, size, east:east/size, north:north/size,
      course:Math.atan2(east,north)/rad, kind, name, airport, low, high, cycleIds, points, i,
      nextFix:fixes[ids[i]][0]};
    for (let y = Math.floor((Math.min(a.lat,b.lat)-.02)*4); y <= (Math.max(a.lat,b.lat)+.02)*4; y++) {
      for (let x = Math.floor((Math.min(a.lon,b.lon)-.025)*4); x <= (Math.max(a.lon,b.lon)+.025)*4; x++) {
        const key = y + '/' + x;
        if (!grid.has(key)) grid.set(key, []);
        grid.get(key).push(leg);
      }
    }
  }
}

function coordinates(leg, p) {
  const x = (p.lon-leg.a.lon)*leg.scale, y = (p.lat-leg.a.lat)*metres;
  return {along:x*leg.east+y*leg.north, cross:x*leg.north-y*leg.east};
}

export function matchChicagoRoute(entry, now) {
  const a = entry.aircraft, obs = a.observation;
  // A dated Box chunk may lack a timezone. Allow a whole day on either side
  // and a further day for the recording, only if the entire range fits one cycle.
  const day = Date.parse(obs?.captureDay);
  const utc = Number.isFinite(obs?.utcMs) ? obs.utcMs + now - a.timestamp : NaN;
  const earliest = Number.isFinite(utc) ? utc : day - 86400000;
  const latest = Number.isFinite(utc) ? utc : day + 3*86400000;
  const cycle = period.findIndex(([start,end]) => earliest >= start && latest+300000 < end);
  if (cycle < 0 || a.on_ground || !Number.isFinite(a.altitude) || obs?.emergency?.code || obs?.advisory?.active) return null;
  const pos = entry.positions.filter(p => p.timestamp <= now && p.timestamp >= now-20000);
  const motion = entry.velocities.filter(v => !v.windDerived && v.timestamp <= now && v.timestamp >= now-10000);
  const first = pos[0], last = pos.at(-1), v = motion.at(-1);
  if (pos.length < 3 || last.timestamp-first.timestamp < 9000 || now-last.timestamp > 2000 ||
      motion.length < 2 || now-v.timestamp > 2500 || v.timestamp-motion[0].timestamp < 3000 ||
      !(v.speed >= 65 && v.speed <= 650) || !Number.isFinite(v.track)) return null;
  if (length(last,{lat:41.977,lon:-87.908}) > 130*1852 ||
      Math.abs(wrap(v.track-motion[0].track)) > 4) return null;
  // A newly selected heading can precede the observed turn. Compare selections
  // relative to each other, since their absolute magnetic reference is unknown.
  const selections = (entry.intents ?? []).filter(i => (i.valid & 4) && (i.valid & 8) &&
    i.ap && !i.lnav && i.timestamp >= now-15000 && i.timestamp <= now);
  if (selections.length > 1 && selections.some(i => Math.abs(wrap(i.heading-selections.at(-1).heading)) > 5)) return null;
  const nearby = grid.get(cell(last.lat,last.lon));
  if (!nearby) return null;
  const dx = (last.lon-first.lon)*metresEast(last.lat), dy = (last.lat-first.lat)*metres;
  const span = (last.timestamp-first.timestamp)/1000;
  const measuredSpeed = Math.hypot(dx,dy)/span;
  const speed = v.speed * (1852/3600);
  if (!(measuredSpeed >= .76*speed && measuredSpeed <= 1.24*speed)) return null;
  const climb = last.altitudeReference === first.altitudeReference ? (last.altitude-first.altitude)*60/span : 0;
  if (a.altitude < 8500 && climb > 150 && vectorAirports.some(([lat,lon]) => length(last,{lat,lon}) < 12*1852)) return null;
  const measuredCourse = Math.atan2(dx,dy)/rad;
  const candidates = [];
  for (const leg of nearby) {
    if (!leg.cycleIds.includes(cycle) || (leg.kind === 'airway' && a.altitudeReference !== 'barometric') || a.altitude < leg.low || a.altitude > leg.high ||
        (leg.kind === 'SID' && climb < -250) || (leg.kind === 'STAR' && climb > 250)) continue;
    const tolerance = leg.kind === 'airway' ? 900 : 700;
    const headingError = Math.max(Math.abs(wrap(measuredCourse-leg.course)),
      ...motion.map(m => Math.abs(wrap(m.track-leg.course))));
    if (!(headingError < 7)) continue;
    const start = coordinates(leg,first), end = coordinates(leg,last);
    if (end.along <= start.along || start.along < 0 || end.along >= leg.size ||
        Math.abs(end.cross) > Math.abs(start.cross)+90) continue;
    const residual = Math.max(...pos.map(p => Math.abs(coordinates(leg,p).cross)));
    if (!(residual < tolerance)) continue;
    const weight = .35 * (1-(headingError/7)**2) * (1-(residual/tolerance)**2);
    if (weight >= .08) candidates.push({leg, along:end.along, weight});
  }
  if (!candidates.length) return null;
  candidates.sort((a,b) => b.weight-a.weight);
  return { candidates:candidates.filter(c => c.weight >= .75*candidates[0].weight), last };
}

// Advance only along a known, contiguous branch. Carry the observed lateral
// offset through the prediction so matching never snaps the aircraft to a fix.
function displacement({leg, along}, distance) {
  const origin = {lat:leg.a.lat + along*leg.north/metres, lon:leg.a.lon + along*leg.east/leg.scale};
  let from = origin;
  for (let i = leg.i; i < leg.points.length; i++) {
    const to = leg.points[i], size = length(from,to);
    if (distance <= size && size > 0) {
      const fraction = distance/size;
      return {lat:from.lat-origin.lat+(to.lat-from.lat)*fraction,
        lon:from.lon-origin.lon+(to.lon-from.lon)*fraction};
    }
    distance -= size;
    from = to;
  }
  return null;
}

export function blendChicagoRoute(match, base, seconds) {
  if (!match) return null;
  const {candidates, last} = match;
  // Navigation describes lateral geometry. Preserve the Kalman forecast's
  // travel distance so the route hypothesis cannot substitute a new speed.
  const distance = length(last,base);
  const ends = candidates.map(c => displacement(c, distance));
  if (ends.some(end => !end)) return null;
  const best = ends[0];
  const proposed = {lat:last.lat+best.lat, lon:last.lon+best.lon};
  // Comparable branches predicting different endpoints are unresolved instructions.
  if (ends.some(end => length(proposed,{lat:last.lat+end.lat,lon:last.lon+end.lon}) > Math.max(60,seconds*2))) return null;
  const {leg,weight} = candidates[0];
  const delta = length(base,proposed);
  const blend = Math.min(weight, seconds*4/Math.max(1,delta));
  return {lat:base.lat+(proposed.lat-base.lat)*blend, lon:base.lon+(proposed.lon-base.lon)*blend,
    kind:leg.kind, route:leg.name, nextFix:leg.nextFix, shiftM:delta*blend};
}
