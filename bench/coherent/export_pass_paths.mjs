// Export straight geometric paths to the beam additions for a single replay track.
import {readFile, writeFile} from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
import {pathAt, validateSite} from '../matlab/beamforming/site-trace.mjs';

export function directPaths(report, site, icao) {
  validateSite(site, report);
  const track = report.tracks[icao];
  if (!track) throw Error('Unknown replay aircraft');
  const coordinates = ([lat, lon, height]) => [lon, lat, height];
  const features = [];
  let missingFixes = 0;
  for (const event of track.trials.flatMap(row => row.additions || [])) {
    const seconds = event.tick / 12e6;
    const path = pathAt(site, track.fixes, seconds);
    if (!path) {
      missingFixes++;
      continue;
    }
    const degrees = 180 / Math.PI;
    features.push({type:'Feature', properties:{icao, callsign:track.callsign, tick:event.tick,
      payload:event.payload, seconds, model:'Straight direct path', source:site.source,
      distanceM:path.directM, travelTimeUs:path.directM / 299792458 * 1e6,
      azimuthDeg:(Math.atan2(path.unit[0],path.unit[1])*degrees + 360) % 360,
      elevationDeg:Math.asin(path.unit[2])*degrees},
      geometry:{type:'LineString', coordinates:[coordinates(site.rx1),coordinates(path.target)]}});
  }
  return {type:'FeatureCollection', inputs:report.inputs, missingFixes, features};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [reportFile, siteFile, icao, out] = process.argv.slice(2);
  if (!out) throw Error('usage: node export_pass_paths.mjs REPORT SITE ICAO OUTPUT.geojson');
  const [report, site] = await Promise.all([reportFile,siteFile].map(async f => JSON.parse(await readFile(f,'utf8'))));
  await writeFile(out, JSON.stringify(directPaths(report, site, icao.toUpperCase()), null, 2) + '\n');
}
