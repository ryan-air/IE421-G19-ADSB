// Reconstruct the origin axis omitted from the compact historical feature matrix.
import {createInterface} from 'node:readline';
import {windows} from './forecast_geometry.mjs';

for await (const line of createInterface({input:process.stdin})) {
  const f = JSON.parse(line);
  for (const {now,horizon,history} of windows(f.points)) {
    if (horizon !== 120) continue;
    const p = history.at(-1);
    console.log(JSON.stringify([parseInt(f.icao,16),now,p.lat,p.lon,p.altitude]));
  }
}
