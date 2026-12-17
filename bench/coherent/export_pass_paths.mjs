// Export direct paths for RF events with time-bracketed track fixes.
import {readFile, writeFile} from 'node:fs/promises';
import {pathToFileURL} from 'node:url';
import {pathAt, pointFromEnu, validateSite} from '../matlab/beamforming/site-trace.mjs';

export function directPaths(report, site, icao, reflections = false) {
  const recording = report.schema === 'adsb-recording-rf-v1';
  // A reusable installation profile is explicitly supplied for recording analysis.
  if (recording && site.inputs === undefined) site = {...site, inputs:report.inputs};
  validateSite(site, report);
  if (reflections && !site.reflector) throw Error('Reflection export requires a documented surface');
  const keys = icao === '*' ? Object.keys(report.tracks) : [icao];
  if (keys.some(key => !report.tracks[key])) throw Error('Unknown aircraft');
  const coordinates = ([lat, lon, height]) => [lon, lat, height];
  const features = [];
  let missingFixes = 0;
  for (const key of keys) {
    const track = report.tracks[key];
    const events = recording ? track.events : track.trials.flatMap(row => row.additions || []);
    for (const event of events) {
      const seconds = event.tick / (report.clockHz || 12e6);
      const path = pathAt(site, track.fixes, seconds);
      if (!path) {
        missingFixes++;
        continue;
      }
      const degrees = 180 / Math.PI;
      const direct = {type:'Feature', properties:{icao:key, callsign:track.callsign, tick:event.tick,
        payload:event.payload, seconds, model:'Straight direct path', source:site.source,
        distanceM:path.directM, travelTimeUs:path.directM / 299792458 * 1e6,
        azimuthDeg:(Math.atan2(path.unit[0],path.unit[1])*degrees + 360) % 360,
        elevationDeg:Math.asin(path.unit[2])*degrees},
        geometry:{type:'LineString', coordinates:[coordinates(site.rx1),coordinates(path.target)]}};
      features.push(direct);
      if (reflections && path.bounce) {
        features.push({type:'Feature', properties:{...direct.properties, model:'Specular reflection',
          azimuthDeg:(Math.atan2(path.bounce[0],path.bounce[1])*degrees + 360) % 360,
          elevationDeg:Math.atan2(path.bounce[2],Math.hypot(...path.bounce.slice(0,2)))*degrees,
          reflector:site.reflector.source, distanceM:path.reflectedM, excessDelayNs:path.excessNs,
          travelTimeUs:path.reflectedM / 299792458 * 1e6},
          geometry:{type:'LineString', coordinates:[coordinates(site.rx1),
            coordinates(pointFromEnu(site, path.bounce)), coordinates(path.target)]}});
      }
    }
  }
  return {type:'FeatureCollection', inputs:report.inputs, missingFixes, features};
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [reportFile, siteFile, icao, out, option, extra] = process.argv.slice(2);
  if (!out || extra || (option && option !== '--reflections'))
    throw Error('usage: node export_pass_paths.mjs REPORT SITE ICAO_OR_* OUTPUT.geojson [--reflections]');
  const [report, site] = await Promise.all([reportFile,siteFile].map(async f => JSON.parse(await readFile(f,'utf8'))));
  await writeFile(out, JSON.stringify(directPaths(report, site, icao.toUpperCase(), option === '--reflections'), null, 2) + '\n');
}
