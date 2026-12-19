// Score fixed event-time cutoffs with future decoded references. Use one RX
// per capture and run calibration and held-out recordings separately.
import { createReadStream } from 'node:fs';
import { parseArgs } from 'node:util';
import { basename } from 'node:path';
import { createInterface } from 'node:readline';
import { courseCohort, radiusM, sixSecondForecasts } from '../../gateway/src/six_second_forecast.mjs';
import { airborneOutlook, surfacePath, verticalState } from '../../gateway/src/flight_models.mjs';

const {values, positionals} = parseArgs({options:{
  'routes-at':{type:'string'}, 'aircraft-json':{type:'string'}, 'map-paths':{type:'boolean'},
}, allowPositionals:true});
const requestedAircraft = values['aircraft-json']?.toUpperCase();
if (values['map-paths'] && !requestedAircraft) throw Error('--map-paths requires --aircraft-json');
if (requestedAircraft !== undefined && (!/^[0-9A-F]{6}$/.test(requestedAircraft) || positionals.length !== 1 || values['routes-at'])) {
  throw Error('--aircraft-json requires one six-digit ICAO address and one receiver JSONL');
}
const utcStart = Date.parse(values['routes-at']);
if (values['routes-at'] && (!Number.isFinite(utcStart) || !values['routes-at'].endsWith('Z'))) {
  throw new Error('--routes-at requires an ISO UTC recording start ending in Z');
}
const routeScores = {6:[], 300:[]};

function targetState(t, timestamp) {
  const valid = (t.alt !== undefined ? 1 : 0) | (t.baro !== undefined ? 2 : 0) |
    (t.hdg !== undefined ? 4 : 0) | (t.ap !== undefined ? 8 : 0);
  return { timestamp, valid, altFt: t.alt, heading: t.hdg, qnh: t.baro,
    ap: t.ap, hold: t.hold, vnav: t.vnav, approach: t.app, lnav: t.lnav, fms: t.fms };
}

async function readTracks(path) {
  const tracks = new Map(), segments = [];
  for await (const line of createInterface({ input: createReadStream(path), crlfDelay: Infinity })) {
    const r = JSON.parse(line);
    if (r.df !== 17 || r.st !== 'ok' || !r.icao || r.fixed_bit !== undefined) continue;
    if (requestedAircraft && r.icao !== requestedAircraft) continue;
    const timestamp = Math.floor(r.t * 1000);
    let track = tracks.get(r.icao);
    if (!track) tracks.set(r.icao, track = {});
    if (r.op) track.version = r.op.version;
    if (r.op || r.tgt) Object.assign(track, { nac: (r.op ?? r.tgt).nacp, sil: (r.op ?? r.tgt).sil });
    if (r.cat) track.category = parseInt(r.cat, 16);
    let ground = track.segment?.ground ?? false;
    if (r.ground !== undefined) ground = Boolean(r.ground);
    if (r.pos) ground = r.tc >= 5 && r.tc <= 8;
    if (!track.segment || ground !== track.segment.ground) {
      track.segment = { ground, positions: [], velocities: [], reports: [], intents: [], alerts: [] };
      segments.push(track.segment);
    }
    const s = track.segment;
    if (r.tgt) s.intents.push(targetState(r.tgt, timestamp));
    if (r.emerg !== undefined || r.active_ra !== undefined)
      s.alerts.push({timestamp, emergency: r.emerg, active: r.active_ra});
    if (r.pos && (ground || (r.pos[2] === 'global' && Number.isFinite(r.alt)))) {
      s.positions.push({ timestamp, lat: r.pos[0], lon: r.pos[1], altitude: r.alt,
        altitudeReference: r.gnss ? 'gnss' : 'barometric', emitterCategory: track.category,
        adsb_version: track.version, nac_p: track.nac, nic: r.nic, sil: track.sil, nuc_p: r.nuc });
    }
    if (r.tc === 19 && r.sub >= 1 && r.sub <= 4) {
      s.reports.push({ timestamp, hasRate: Number.isFinite(r.vr), vr: r.vr, vrGnss: r.vr_gnss,
        hasDiff: Number.isFinite(r.gnss_diff), diffFt: r.gnss_diff });
    }
    if (((r.tc === 19 && [1,2].includes(r.sub)) || (ground && r.tc >= 5 && r.tc <= 8)) &&
        Number.isFinite(r.gs) && (Number.isFinite(r.trk) || r.gs === 0)) {
      // Older archived JSONLs retain the original Mode S payload.
      const nacv = r.velocity_accuracy ?? ((parseInt(r.hex.slice(10,12),16) >> 3) & 7);
      s.velocities.push({ timestamp, speed: r.gs, track: r.trk ?? 0, nacv, adsb_version: track.version });
    }
  }
  return segments;
}

function errorM(p, q) {
  return 60*1852*Math.hypot(p.lat-q.lat, (((p.lon-q.lon+540)%360)-180)*Math.cos(q.lat*Math.PI/180));
}

function score(segment, totals, samples, trials) {
  for (const horizon of segment.ground ? [6] : [6, 300]) {
    let previousBlock = -1;
    for (const target of segment.positions) {
      const block = Math.floor(target.timestamp / 32000);
      const now = target.timestamp - horizon * 1000;
      if (block === previousBlock || now < 20000) continue;
      previousBlock = block;
      const inWindow = r => r.timestamp <= now && r.timestamp >= now - 20000;
      const positions = segment.positions.filter(inWindow), velocities = segment.velocities.filter(inWindow);
      const last = positions.at(-1);
      if (!last || now-last.timestamp > 4000) continue;
      const verticalReports = segment.reports.filter(inWindow), intents = segment.intents.filter(inWindow);
      const alerts = segment.alerts.filter(inWindow);
      const emergency = alerts.findLast(x => x.emergency !== undefined);
      const advisory = alerts.findLast(x => x.active !== undefined);
      const aircraft = { ...last, speed: velocities.at(-1)?.speed, gs: velocities.at(-1)?.speed,
        track: velocities.at(-1)?.track, on_ground: segment.ground, observation: { intent: intents.at(-1),
          motion: verticalReports.at(-1), emergency: emergency && {...emergency,code:emergency.emergency}, advisory } };
      const entry = { aircraft, positions, velocities, verticalReports, intents };
      if (segment.ground) {
        const path = surfacePath(entry, now);
        if (path) samples.surface.push(errorM(path.at(-1),target));
        continue;
      }
      const classified = courseCohort(positions, velocities, now);
      // Targeted reports also score recent position histories lacking a course
      // classification. Keep these endpoints out of the calibration cohorts.
      const hasHistory = last.timestamp > positions[0].timestamp;
      const cohort = classified ?? (trials && horizon === 6 && hasHistory ? 'unclassified' : null);
      if (!cohort) continue;
      const vertical = verticalState(entry, now);
      const paths = sixSecondForecasts(entry, now, vertical);
      if (horizon === 6) {
        if (Number.isFinite(utcStart) && paths[1]) {
          aircraft.observation.utcMs = utcStart + aircraft.timestamp;
          const base = paths[1].at(-1);
          const next = airborneOutlook(entry,now,vertical,paths).shortAlternative;
          routeScores[6].push([errorM(base,target), errorM(next ?? base,target), next?.kind]);
        }
        const trial = trials && {cutoffMs:now, targetMs:target.timestamp, cohort};
        if (values['map-paths']) {
          const point = p => [p.lat, p.lon, p.altitude];
          trial.map = {
            reference: point(target),
            constantVelocity: paths[0].map(point),
            turnAware: paths[1]?.map(point) ?? [],
          };
        }
        paths.forEach((path,i) => {
          if (!path) return;
          const error = errorM(path.at(-1),target);
          if (trial) trial[i === 0 ? 'constantVelocityErrorM' : 'turnAwareErrorM'] = error;
          totals[cohort][i][0] += Number(error <= radiusM);
          totals[cohort][i][1]++;
        });
        if (trial && paths.some(Boolean)) trials.push(trial);
      } else {
        const p = airborneOutlook(entry,now,vertical,paths);
        if (Number.isFinite(utcStart)) {
          aircraft.observation.utcMs = utcStart + aircraft.timestamp;
          const aided = airborneOutlook(entry,now,vertical,paths);
          routeScores[300].push([errorM(p,target),errorM(aided.route ?? aided,target),aided.route?.kind]);
        }
        samples.long.push(errorM(p,target));
        if (p.altitudeReference === target.altitudeReference) {
          samples.height.push(Math.abs(p.altitude-target.altitude));
          samples.linear.push(Math.abs(vertical.altitude+300*vertical.rateFps-target.altitude));
          if (p.capture) samples.captures++;
        }
      }
    }
  }
}

const empty = () => ({
  lower: [[0,0],[0,0]], higher: [[0,0],[0,0]],
  ...(requestedAircraft ? {unclassified: [[0,0],[0,0]]} : {}),
});
const samples = { surface: [], long: [], height: [], linear: [], captures: 0 };
const pooled = empty();
const trials = requestedAircraft ? [] : undefined;
for (const path of positionals) {
  const totals = empty();
  for (const track of await readTracks(path)) score(track,totals,samples,trials);
  if (!requestedAircraft) console.log(basename(path), JSON.stringify(totals));
  for (const cohort of Object.keys(totals)) {
    totals[cohort].forEach((counts,model) => counts.forEach((n,i) => pooled[cohort][model][i] += n));
  }
}
if (requestedAircraft) {
  console.log(JSON.stringify({icao:requestedAircraft, horizonSeconds:6, radiusM, counts:pooled, trials}));
} else {
  console.log('pooled', JSON.stringify(pooled));
  for (const [name, values] of Object.entries(samples)) {
    if (!Array.isArray(values)) { console.log(name, values); continue; }
    values.sort((a,b) => a-b);
    console.log(name, JSON.stringify({n: values.length, median: values[Math.floor(values.length*.5)],
      p95: values[Math.ceil(values.length*.95)-1]}));
  }
}

for (const [horizon, rows] of Object.entries(routeScores)) {
  if (!Number.isFinite(utcStart)) continue;
  const matched = rows.filter(r => r[2]);
  const describe = i => {
    const errors = matched.map(r => r[i]).sort((a,b) => a-b);
    return {median:errors[Math.floor(errors.length/2)],p95:errors[Math.ceil(errors.length*.95)-1],
      within100:errors.filter(e => e <= 100).length};
  };
  console.log('routes', horizon, JSON.stringify({eligible:rows.length, matched:matched.length,
    byKind:Object.fromEntries(['airway','SID','STAR'].map(k=>[k,matched.filter(r=>r[2]===k).length])),
    improved:matched.filter(r=>r[1]<r[0]).length, baseline:describe(0), guided:describe(1)}));
}
