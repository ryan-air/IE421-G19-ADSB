// Replay decoded aircraft traffic through the gateway forecast at fixed cutoffs.
// Usage: node core/bench/replay_turn_readiness.mjs decoded.jsonl [...]
import { createReadStream } from 'node:fs';
import { basename } from 'node:path';
import { createInterface } from 'node:readline';

import { ProbabilityCone } from '../../gateway/src/prediction.mjs';
import { fitThreeModeTrack, turnPoint } from '../../gateway/src/turn_forecast.mjs';

const horizons = [3, 6, 12, 30];
const radians = Math.PI / 180;
const metresPerDegree = 60 * 1852;
const bandMs = 250;

async function readTracks(path) {
  const tracks = new Map();
  for await (const line of createInterface({ input: createReadStream(path), crlfDelay: Infinity })) {
    const row = JSON.parse(line);
    if (row.df !== 17 || row.st !== 'ok' || row.ground) continue;
    const timestamp = Math.floor(row.t * 1000);
    let track = tracks.get(row.icao);
    if (!track) tracks.set(row.icao, (track = { fixes: [], velocities: [] }));
    if (row.pos?.[2] === 'global' && Number.isFinite(row.alt)) {
      const [lat, lon] = row.pos;
      track.fixes.push({ timestamp, lat, lon, altitude: row.alt });
    } else if (row.tc === 19 && (row.sub === 1 || row.sub === 2) &&
               Number.isFinite(row.gs) && Number.isFinite(row.trk)) {
      track.velocities.push({ timestamp, speed: row.gs, track: Math.round(row.trk * 100) / 100 });
    }
  }
  return tracks;
}

function courseGroup(motions, cutoff) {
  const recent = motions.filter((v) => v.timestamp >= cutoff - 6000);
  if (recent.length < 2) return 'unknown';
  const [a, b] = [recent[0], recent.at(-1)];
  const dt = (b.timestamp - a.timestamp) / 1000;
  if (dt < 3 || Math.min(a.speed, b.speed) * 1852 / 3600 < 35) return 'unknown';
  const change = Math.abs(((b.track - a.track + 540) % 360) - 180);
  return change / dt >= .8 ? 'higher' : 'lower';
}

function error(point, ref) {
  const lon = ((point.lon - ref.lon + 540) % 360) - 180;
  return metresPerDegree * Math.hypot(point.lat - ref.lat, lon * Math.cos(ref.lat * radians));
}

function* trials({ fixes, velocities }) {
  if (fixes.length < 2) return;
  fixes.sort((a, b) => a.timestamp - b.timestamp);
  velocities.sort((a, b) => a.timestamp - b.timestamp);
  const changes = velocities.filter((v, i) => i === 0 || v.speed !== velocities[i - 1].speed ||
    v.track !== velocities[i - 1].track);
  const positions = fixes.filter((fix, i) => i === 0 || fix.lat !== fixes[i - 1].lat ||
    fix.lon !== fixes[i - 1].lon);
  const first = Math.floor(fixes[0].timestamp / 32_000) * 32_000 + 20_000;
  for (let cutoff = first; cutoff < fixes.at(-1).timestamp; cutoff += 32_000) {
    const trail = positions.filter((p) => p.timestamp < cutoff).slice(-200);
    const aircraft = trail.at(-1);
    if (!aircraft || trail.length < 2) continue;
    const changesBefore = changes.filter((v) => v.timestamp < cutoff && v.timestamp >= cutoff - 20_000);
    const observedBefore = velocities.filter((v) => v.timestamp < cutoff && v.timestamp >= cutoff - 6000);
    const group = courseGroup(observedBefore, cutoff);
    for (const horizon of horizons) {
      const query = cutoff + horizon * 1000;
      const targets = fixes.filter((p) => Math.abs(p.timestamp - query) <= bandMs);
      if (!targets.length) continue;
      const target = targets.reduce((best, p) =>
        Math.abs(p.timestamp - query) < Math.abs(best.timestamp - query) ? p : best);
      const baseline = new ProbabilityCone(aircraft, trail, (target.timestamp - cutoff) / 1000, .95, cutoff)
        .getPredictionPoints().at(-1);
      const fit = fitThreeModeTrack(trail, changesBefore, cutoff);
      const candidate = fit ? turnPoint(fit, target.timestamp, .95) : baseline;
      yield [horizon, group, cutoff - aircraft.timestamp > 4000 ? 'stale' : 'recent',
        Boolean(fit), error(baseline, target), error(candidate, target), candidate.radius];
    }
  }
}

function percentile(values, p) {
  values.sort((a, b) => a - b);
  const index = p * (values.length - 1);
  const floor = Math.floor(index);
  return values[floor] + (index - floor) * (values[Math.ceil(index)] - values[floor]);
}

function summarise(label, records) {
  const groups = new Map();
  for (const [horizon, course, age, fit, baseline, candidate, radius] of records) {
    for (const group of ['all', course, age === 'stale' ? 'stale-position' : 'recent-position']) {
      const key = `${horizon},${group}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({ fit, baseline, candidate, radius });
    }
  }
  for (const [key, cases] of [...groups].sort((a, b) =>
    Number(a[0].split(',')[0]) - Number(b[0].split(',')[0]) || a[0].localeCompare(b[0]))) {
    const active = cases.filter((row) => row.fit);
    const coverage = active.length ? active.filter((row) => row.candidate <= row.radius).length / active.length : NaN;
    console.log([label, key, cases.length, active.length,
      percentile(cases.map((row) => row.baseline), .95).toFixed(2),
      percentile(cases.map((row) => row.candidate), .95).toFixed(2),
      coverage.toFixed(4),
      active.length ? percentile(active.map((row) => row.radius), .5).toFixed(2) : ''].join(','));
  }
}

console.log('source,horizon_s,group,forecasts,turn_used,gateway_p95_m,hybrid_p95_m,turn_circle_coverage95,turn_median_radius_m');
const combined = new Map();
for (const path of process.argv.slice(2)) {
  const label = basename(path, '.jsonl');
  const records = [...(await readTracks(path)).values()].flatMap((track) => [...trials(track)]);
  summarise(label, records);
  const day = label.slice(0, 8);
  if (!combined.has(day)) combined.set(day, []);
  combined.get(day).push(...records);
}
for (const [day, cases] of combined) summarise(day, cases);
summarise('pooled', [...combined.values()].flat());
