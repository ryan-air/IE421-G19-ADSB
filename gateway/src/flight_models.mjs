// Navigation units at the feed boundary are degrees, feet, knots and feet/minute.
import { matchChicagoRoute, blendChicagoRoute } from './chicago_routes.mjs';
import { latLonAltToECEF } from './prediction.mjs';
import { fitTurnFilter, forecastTurnFilter, observationVariance } from './turn_forecast.mjs';

const rad = Math.PI / 180;
const kt = 1852 / 3600;
const metresPerDegree = 60 * 1852;
const wrap = x => ((x + 540) % 360) - 180;
const valid = Number.isFinite;
const fresh = (r, now, maxAge) => r && now >= r.timestamp && now - r.timestamp <= maxAge;
const vector = (speed, course) => [speed * kt * Math.sin(course * rad), speed * kt * Math.cos(course * rad)];

export function windEstimate(aircraft, now) {
  const { motion, air } = aircraft.observation ?? {};
  if (!fresh(motion, now, 6000) || !fresh(air, now, 6000) || Math.abs(air.timestamp - motion.timestamp) > 2000 ||
      !motion.hasGS || !air.hasAir || !air.tas || aircraft.heading_ref !== 'true' ||
      aircraft.air_data_source !== 'adsb' || ![1, 2].includes(aircraft.adsb_version)) return null;
  const ground = vector(motion.gs, motion.track);
  const relative = vector(air.airspeed, air.heading);
  return { east: ground[0] - relative[0], north: ground[1] - relative[1] };
}

// Three-state local vertical filter: height in the first datum (ft), vertical
// speed (ft/s), GNSS-minus-pressure-height bias (ft). Bias has a random walk.
export function verticalState(entry, now) {
  const fixes = entry.positions.filter(p => fresh(p, now, 20000) && valid(p.altitude));
  if (!fixes.length) return null;
  const first = fixes[0];
  const datum = first.altitudeReference ?? entry.aircraft.altitudeReference;
  const reference = fixes.at(-1).altitudeReference ?? datum;
  const rows = fixes.slice(1).map(p => ({ time: p.timestamp, height: p.altitude, ref: p.altitudeReference ?? datum }));
  const readings = new Map();
  const context = entry.aircraft.observation ?? {};
  for (const r of [...(entry.verticalReports ?? []), context.motion, context.air]) {
    if (r && r.timestamp >= first.timestamp && fresh(r, now, 20000)) readings.set(r.timestamp, r);
  }
  for (const r of readings.values()) rows.push({ time: r.timestamp, reading: r });
  rows.push({ time: now });
  rows.sort((a, b) => a.time - b.time);
  const state = [first.altitude, 0, 0];
  let cov = [[625,0,0],[0,400,0],[0,0,1e6]];
  let time = first.timestamp, biasObserved = false, lastFix = first;

  function observe(H, value, noise) {
    const ph = cov.map(row => row.reduce((sum, v, i) => sum + v * H[i], 0));
    const variance = noise + ph.reduce((sum, v, i) => sum + v * H[i], 0);
    const residual = value - state.reduce((sum, v, i) => sum + v * H[i], 0);
    if (residual * residual > 36 * variance) return false;
    for (let i = 0; i < 3; i++) {
      state[i] += ph[i] / variance * residual;
      for (let j = 0; j < 3; j++) cov[i][j] -= ph[i] * ph[j] / variance;
    }
    return true;
  }

  for (const row of rows) {
    const dt = (row.time - time) / 1000;
    if (dt > 0) {
      state[0] += dt * state[1];
      const [[pp,pv,pb],[,vv,vb],[,,bb]] = cov;
      const nextPV = pv + dt * vv + 2 * dt * dt, nextPB = pb + dt * vb;
      cov = [[pp + 2*dt*pv + dt*dt*vv + 4*dt**3/3, nextPV, nextPB],
        [nextPV, vv + 4*dt, vb], [nextPB, vb, bb + dt]];
    }
    if (valid(row.height)) {
      const biasSign = row.ref === datum ? 0 : row.ref === 'gnss' ? 1 : -1;
      if (observe([1,0,biasSign], row.height, 625)) {
        if (row.ref !== lastFix.altitudeReference && row.time - lastFix.timestamp <= 1000 &&
            row.ref && lastFix.altitudeReference) biasObserved = true;
        lastFix = { timestamp: row.time, altitudeReference: row.ref };
      }
    }
    const r = row.reading;
    if (r?.hasDiff && observe([0,0,1], r.diffFt, 100)) biasObserved = true;
    if (r?.hasRate && (r.vrGnss ? 'gnss' : 'barometric') === reference)
      observe([0,1,0], r.vr / 60, 4);
    time = row.time;
  }
  const sign = reference === datum ? 0 : reference === 'gnss' ? 1 : -1;
  return { altitude: state[0] + sign * state[2], rateFps: state[1], reference,
    diffFt: biasObserved ? state[2] : null };
}

export function projectedHeight(aircraft, vertical, now, seconds) {
  if (!vertical) return { altitude: null, capture: false };
  const o = aircraft.observation ?? {}, i = o.intent;
  const linear = vertical.altitude + seconds * vertical.rateFps;
  if (!fresh(i, now, 15000) || aircraft.adsb_version !== 2 || (i.valid & 11) !== 11 ||
      !i.ap || !(i.hold || i.vnav) || i.qnh < 800 || i.qnh > 1100 ||
      (fresh(o.advisory, now, 6000) && o.advisory.active) ||
      (fresh(o.emergency, now, 15000) && o.emergency.code) ||
      (vertical.reference !== 'barometric' && !valid(vertical.diffFt))) return { altitude: linear, capture: false };
  const target = 145366.45 * (1 - (i.qnh / 1013.25) ** .190284 * (1 - i.altFt / 145366.45)) +
    (vertical.reference === 'gnss' ? vertical.diffFt : 0);
  const delta = target - vertical.altitude;
  const capture = delta * vertical.rateFps >= 0 && Math.abs(delta) <= Math.abs(seconds * vertical.rateFps);
  return { altitude: capture ? target : linear, capture };
}

// Positive range rate is receding. Frequency here is geometric Doppler at
// 1090 MHz and excludes both oscillator offsets.
export function geometricDoppler(aircraft, heightFt, east, north, up, receiver) {
  if (!receiver || ![aircraft.lat, aircraft.lon, heightFt, east, north, up,
    receiver.lat, receiver.lon, receiver.heightM].every(valid)) return null;
  const pos = latLonAltToECEF(aircraft.lat, aircraft.lon, heightFt);
  const site = latLonAltToECEF(receiver.lat, receiver.lon, receiver.heightM / .3048);
  const dx = pos.x - site.x, dy = pos.y - site.y, dz = pos.z - site.z;
  const range = Math.hypot(dx, dy, dz);
  if (range < 1) return null;
  const la = aircraft.lat * rad, lo = aircraft.lon * rad;
  const losE = -Math.sin(lo)*dx + Math.cos(lo)*dy;
  const xy = Math.cos(lo)*dx + Math.sin(lo)*dy;
  const losN = -Math.sin(la)*xy + Math.cos(la)*dz;
  const losU = Math.cos(la)*xy + Math.sin(la)*dz;
  const rangeRate = (east*losE + north*losN + up*losU) / range;
  return { hz: -1090000000 * rangeRate / 299792458, rangeRate };
}

function move(lat, lon, distance, bearing) {
  const angle = distance / 6371008.8, la = lat * rad, b = bearing * rad;
  const next = Math.asin(Math.sin(la)*Math.cos(angle) + Math.cos(la)*Math.sin(angle)*Math.cos(b));
  return [next / rad, wrap(lon + Math.atan2(Math.sin(b)*Math.sin(angle)*Math.cos(la),
    Math.cos(angle) - Math.sin(la)*Math.sin(next)) / rad)];
}

// A conditional five-minute projection. Use changes in selected heading only
// when observed course already turns in that direction. Absolute selected
// heading in TC29 does not specify a true/magnetic reference.
export function airborneOutlook(entry, now, vertical, paths) {
  const { aircraft: a, velocities, intents = [] } = entry;
  const o = a.observation ?? {}, receiver = o.receiver;
  const wind = windEstimate(a, now);
  const path = paths[1] ?? paths[0];
  const [first, second] = path;
  const dt = second.time - first.time;
  const east = wrap(second.lon - first.lon) * metresPerDegree * Math.cos(first.lat * rad) / dt;
  const north = (second.lat - first.lat) * metresPerDegree / dt;
  const speed = Math.hypot(east, north), course = Math.atan2(east,north) / rad;
  const heightFt = vertical?.reference === 'gnss' ? vertical.altitude :
    vertical && valid(vertical.diffFt) ? vertical.altitude + vertical.diffFt : null;
  const end = path.at(-1), before = path.at(-2), endDt = end.time - before.time;
  const endEast = wrap(end.lon - before.lon) * metresPerDegree * Math.cos(end.lat * rad) / endDt;
  const endNorth = (end.lat - before.lat) * metresPerDegree / endDt;
  const endHeight = valid(heightFt) ? heightFt + end.altitude - vertical.altitude : null;
  const doppler = geometricDoppler(end, endHeight, endEast, endNorth,
    (end.altitude - before.altitude) * .3048 / endDt, receiver);
  const intent = fresh(o.intent, now, 15000) && a.adsb_version === 2 ? o.intent : null;
  const emergency = fresh(o.emergency, now, 15000) ? o.emergency.code : null;
  const advisory = fresh(o.advisory, now, 6000) && Boolean(o.advisory.active);
  const guided = intent && (intent.valid & 8) && intent.ap && !advisory && !emergency;
  const { altitude, capture } = projectedHeight(a, vertical, now, 300);
  let headingChange = 0;
  const motions = velocities.filter(v => fresh(v, now, 6000));
  const previous = intents.findLast(i => intent && i.timestamp < intent.timestamp &&
    fresh(i, now, 15000) && (i.valid & 4) && i.heading !== intent.heading);
  if (guided && !intent.lnav && !intent.approach && (intent.valid & 4) && previous && motions.length >= 2) {
    const delta = wrap(intent.heading - previous.heading);
    const observed = wrap(motions.at(-1).track - motions[0].track);
    if (delta * observed > 0 && Math.abs(delta) <= 90) headingChange = delta;
  }
  let lat = first.lat, lon = first.lon;
  for (let elapsed = first.time; elapsed < 300; elapsed += 5) {
    const step = Math.min(5, 300 - elapsed);
    const turn = Math.sign(headingChange) * Math.min(Math.abs(headingChange), 2 * (elapsed + step / 2));
    [lat, lon] = move(lat, lon, speed * step, course + turn);
  }
  const match = !headingChange && !emergency && !advisory ? matchChicagoRoute(entry, now) : null;
  const route = blendChicagoRoute(match, {lat,lon}, 300);
  const shortAlternative = paths[1] ? blendChicagoRoute(match, end, 6) : null;
  return { horizonS: 300, lat, lon, altitude, altitudeReference: vertical?.reference,
    route,
    shortAlternative,
    capture, headingChange, wind, doppler, intent, emergency, advisory };
}

export function surfacePath({ aircraft, positions, velocities }, now) {
  const fixes = positions.filter(p => fresh(p, now, 15000));
  if (!fixes.length) return null;
  const origin = fixes[0], scale = metresPerDegree * Math.cos(origin.lat*rad);
  if (Math.abs(scale) < 1) return null;
  const ns = t => Math.round((t - origin.timestamp)*1e6);
  const inputs = fixes.slice(1).map(p => [ns(p.timestamp), 0,
    [wrap(p.lon-origin.lon)*scale, (p.lat-origin.lat)*metresPerDegree], observationVariance(p)]);
  for (const v of velocities) {
    if (v.timestamp >= origin.timestamp && v.timestamp <= now && valid(v.speed) &&
        (v.speed === 0 || valid(v.track))) {
      inputs.push([ns(v.timestamp), 2, vector(v.speed, v.track ?? 0), 1]);
    }
  }
  if (!inputs.length) return null;
  inputs.sort((a,b) => a[0]-b[0]);
  const fit = fitTurnFilter(0, inputs, { surface: true, processNoise: 1, initialVariance: observationVariance(origin) });
  return Array.from({length: 20}, (_, i) => {
    const time = (i + 1) * .3;
    const {center, covariance} = forecastTurnFilter(fit, ns(now + time * 1000));
    return {time, lat: origin.lat + center[1]/metresPerDegree, lon: wrap(origin.lon + center[0]/scale),
      altitude: aircraft.altitude ?? 0, radius: Math.sqrt(5.991465 * Math.max(covariance[0][0], covariance[1][1]))};
  });
}

// New air-relative reports can bridge a brief gap in TC19 ground velocity once
// a same-track wind vector has been measured. Never substitute IAS or magnetic heading.
export function windVelocity(aircraft, wind, now) {
  const air = aircraft.observation?.air;
  if (!fresh(air, now, 6000) || !fresh(wind, now, 15000) || !air.hasAir || !air.tas ||
      aircraft.heading_ref !== 'true' || aircraft.air_data_source !== 'adsb' || ![1, 2].includes(aircraft.adsb_version) ||
      fresh(aircraft.observation?.motion, now, 6000)) return null;
  const v = vector(air.airspeed, air.heading);
  const east = v[0] + wind.east, north = v[1] + wind.north;
  return { timestamp: air.timestamp, speed: Math.hypot(east,north)/kt, track: (Math.atan2(east,north)/rad+360)%360, windDerived: true };
}
