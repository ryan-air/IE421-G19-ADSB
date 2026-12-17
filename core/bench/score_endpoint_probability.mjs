// Usage: node core/bench/score_endpoint_probability.mjs capture-rx1.jsonl [...]
import { createReadStream } from 'node:fs';
import { basename } from 'node:path';
import { createInterface } from 'node:readline';
import { courseCohort, radiusM, sixSecondForecasts } from '../../gateway/src/six_second_forecast.mjs';

async function readTracks(path) {
  const tracks = new Map();
  for await (const line of createInterface({ input: createReadStream(path), crlfDelay: Infinity })) {
    const r = JSON.parse(line);
    if (r.df !== 17 || r.st !== 'ok' || r.ground || !r.icao) continue;
    if (!tracks.has(r.icao)) tracks.set(r.icao, { positions: [], velocities: [] });
    const { positions, velocities } = tracks.get(r.icao);
    const timestamp = Math.floor(r.t * 1000);
    if (r.pos?.[2] === 'global' && Number.isFinite(r.alt)) {
      positions.push({ timestamp, lat: r.pos[0], lon: r.pos[1], altitude: r.alt });
    } else if (r.tc === 19 && [1, 2].includes(r.sub) && Number.isFinite(r.gs) && Number.isFinite(r.trk)) {
      velocities.push({ timestamp, speed: Math.round(r.gs * 10) / 10, track: Math.round(r.trk * 100) / 100 });
    }
  }
  return tracks;
}

function score({ positions, velocities }, totals) {
  // Take the first reference fix in each 32 s block, at least 26 s into the
  // clip. The exact target time sets the cutoff; its position is withheld.
  let previousBlock = -1;
  for (const target of positions) {
    const block = Math.floor(target.timestamp / 32_000);
    if (block === previousBlock || target.timestamp < 26_000) continue;
    previousBlock = block;
    const now = target.timestamp - 6000;
    const inWindow = r => r.timestamp <= now && r.timestamp >= now - 20_000;
    const fixes = positions.filter(inWindow);
    const motions = velocities.filter(inWindow);
    const cohort = courseCohort(fixes, motions, now);
    if (!cohort) continue;
    const aircraft = { ...fixes.at(-1), ...motions.at(-1) };
    const paths = sixSecondForecasts({ aircraft, positions: fixes, velocities: motions }, now);
    paths.forEach((path, i) => {
      if (!path) return;
      const endpoint = path.at(-1);
      const deltaLon = ((endpoint.lon - target.lon + 540) % 360) - 180;
      const errorM = 60 * 1852 * Math.hypot(endpoint.lat - target.lat,
        deltaLon * Math.cos(target.lat * Math.PI / 180));
      if (!Number.isFinite(errorM)) throw new Error('Nonfinite endpoint');
      totals[cohort][i][0] += Number(errorM <= radiusM);
      totals[cohort][i][1]++;
    });
  }
}

const empty = () => ({ lower: [[0, 0], [0, 0]], higher: [[0, 0], [0, 0]] });
const pooled = empty();
for (const path of process.argv.slice(2)) {
  const totals = empty();
  for (const track of (await readTracks(path)).values()) score(track, totals);
  console.log(basename(path), JSON.stringify(totals));
  for (const cohort of Object.keys(totals)) {
    totals[cohort].forEach((counts, model) => counts.forEach((n, i) => pooled[cohort][model][i] += n));
  }
}
console.log('pooled', JSON.stringify(pooled));
