// Site coordinates use the WGS84 ellipsoid. Local vectors point east, north, up.
const rad = Math.PI / 180;
const wavelength = 299792458 / 1090e6;
const norm = v => Math.hypot(...v);
const dot = (a, b) => a.reduce((sum, x, i) => sum + x * b[i], 0);
const wrap = deg => ((deg % 360) + 360) % 360;
const tuple = (v, n) => Array.isArray(v) && v.length === n && v.every(Number.isFinite);

export function validateSite(site, report) {
  if (JSON.stringify(site?.inputs) !== JSON.stringify(report.inputs))
    throw Error('The site survey must identify both IQ inputs in RX1, RX2 order.');
  if (!site.source?.trim() || !tuple(site.rx1, 3) || Math.abs(site.rx1[0]) > 90 ||
      Math.abs(site.rx1[1]) > 180 || !Number.isFinite(site.baroToEllipsoidOffsetM))
    throw Error('Supply the survey source, RX1 latitude, longitude, ellipsoid height and altitude correction.');
  if (site.calibration) {
    const {icao, interval} = site.calibration;
    if (!tuple(site.baselineEnuM, 3) || norm(site.baselineEnuM) === 0 ||
        norm(site.baselineEnuM) > 10 || !report.tracks[icao] || !tuple(interval, 2) ||
        interval[0] < 0 || interval[0] >= interval[1])
      throw Error('Check the RX1-to-RX2 baseline, reference aircraft and calibration interval.');
  }
  if (site.reflector) {
    const {upM, eastM, northM, source} = site.reflector;
    if (!source?.trim() || !Number.isFinite(upM) || upM >= 0 ||
        ![eastM, northM].every(v => tuple(v, 2) && v[0] < v[1]))
      throw Error('Supply a surveyed horizontal reflector below RX1 with finite east and north bounds.');
  }
}

function ecef([latitude, longitude, height]) {
  const lat = latitude * rad, lon = longitude * rad;
  const e2 = 6.6943799901413165e-3;
  const n = 6378137 / Math.sqrt(1 - e2 * Math.sin(lat) ** 2);
  return [(n + height) * Math.cos(lat) * Math.cos(lon), (n + height) * Math.cos(lat) * Math.sin(lon),
    (n * (1 - e2) + height) * Math.sin(lat)];
}

function enuAxes(site) {
  const lat = site.rx1[0] * rad, lon = site.rx1[1] * rad;
  return [[-Math.sin(lon), Math.cos(lon), 0],
    [-Math.sin(lat) * Math.cos(lon), -Math.sin(lat) * Math.sin(lon), Math.cos(lat)],
    [Math.cos(lat) * Math.cos(lon), Math.cos(lat) * Math.sin(lon), Math.sin(lat)]];
}

function localVector(site, target) {
  const origin = ecef(site.rx1);
  const delta = ecef(target).map((v, i) => v - origin[i]);
  return enuAxes(site).map(axis => dot(delta, axis));
}

// Convert the modeled specular point to WGS84 for geographic export.
export function pointFromEnu(site, enu) {
  const axes = enuAxes(site);
  const [x,y,z] = ecef(site.rx1).map((v,i) =>
    v + axes.reduce((sum, axis, j) => sum + enu[j] * axis[i], 0));
  const e2 = 6.6943799901413165e-3, rho = Math.hypot(x,y);
  let lat = Math.atan2(z, rho * (1-e2));
  for (let i = 0; i < 6; i++) {
    const n = 6378137 / Math.sqrt(1 - e2 * Math.sin(lat)**2);
    lat = Math.atan2(z + e2 * n * Math.sin(lat), rho);
  }
  const height = rho*Math.cos(lat) + z*Math.sin(lat) - 6378137*Math.sqrt(1-e2*Math.sin(lat)**2);
  return [lat / rad, Math.atan2(y,x) / rad, height];
}

export function pathAt(site, fixes, seconds) {
  let i = 0, end = fixes.length;
  while (i < end) {
    const mid = Math.floor((i + end) / 2);
    if (fixes[mid][0] < seconds) i = mid + 1;
    else end = mid;
  }
  if (i === fixes.length) return null;
  const right = fixes[i], left = right[0] === seconds ? right : fixes[i - 1];
  if (!left || right[0] - left[0] > 5) return null;
  const f = right === left ? 0 : (seconds - left[0]) / (right[0] - left[0]);
  const target = right.slice(1).map((v, j) => left[j + 1] + f * (v - left[j + 1]));
  target[2] = target[2] * 0.3048 + site.baroToEllipsoidOffsetM;
  const enu = localVector(site, target);
  const directM = norm(enu);
  if (!directM) return null;
  const result = {target, directM, unit: enu.map(x => x / directM)};
  const plane = site.reflector;
  if (!plane || enu[2] <= plane.upM) return result;
  // Mirror RX1 through the horizontal plane and intersect the line to the aircraft.
  const t = -plane.upM / (enu[2] - 2 * plane.upM);
  const bounce = [t * enu[0], t * enu[1], plane.upM];
  if (bounce[0] < plane.eastM[0] || bounce[0] > plane.eastM[1] ||
      bounce[1] < plane.northM[0] || bounce[1] > plane.northM[1]) return result;
  const reflectedM = norm(bounce) + norm(enu.map((v, j) => v - bounce[j]));
  return {...result, bounce, reflectedM, excessNs: (reflectedM - directM) / 299792458 * 1e9};
}

export function fitReference(site, report, events) {
  if (!site.calibration) return null;
  const {icao, interval: [begin, end]} = site.calibration;
  const residuals = [];
  for (const e of events) {
    const seconds = e.tick / 12e6;
    if (e.payload.slice(2, 8) !== icao || e.source !== 'RX1+RX2' ||
        e.rx2MinusRx1Deg == null || !e.snrDb.slice(0, 2).every(Number.isFinite) || seconds < begin || seconds >= end) continue;
    const path = pathAt(site, report.tracks[icao].fixes, seconds);
    if (path) residuals.push(e.rx2MinusRx1Deg * rad - 2 * Math.PI * dot(site.baselineEnuM, path.unit) / wavelength);
  }
  const x = residuals.reduce((s, a) => s + Math.cos(a), 0);
  const y = residuals.reduce((s, a) => s + Math.sin(a), 0);
  const n = residuals.length, concentration = n ? Math.hypot(x, y) / n : 0;
  return {n, concentration, offsetDeg: n >= 3 && concentration >= 0.9 ? Math.atan2(y, x) / rad : null};
}

// Solve b · u = wavelength * (phase/360 + k) at the ADS-B-derived elevation.
// Keep every front/back solution and every spatial alias, independent of track azimuth.
export function bearings(baseline, up, correctedDeg) {
  const [east, north, height] = baseline;
  const horizontal = Math.hypot(east, north) * Math.sqrt(Math.max(0, 1 - up ** 2));
  if (horizontal < 1e-9) return [];
  const vertical = height * up, fraction = correctedDeg / 360;
  const lo = Math.ceil((vertical - horizontal) / wavelength - fraction - 1e-12);
  const hi = Math.floor((vertical + horizontal) / wavelength - fraction + 1e-12);
  const axis = Math.atan2(east, north) / rad;
  const results = new Set();
  for (let k = lo; k <= hi; k++) {
    const c = (wavelength * (fraction + k) - vertical) / horizontal;
    const d = Math.acos(Math.min(1, Math.max(-1, c))) / rad;
    for (const a of [axis + d, axis - d]) results.add(Math.round(wrap(a) * 1e6) % 360000000 / 1e6);
  }
  return [...results].sort((a,b) => a - b);
}
