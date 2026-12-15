// Stage the adapter against the Spring 2025 Group 05 Box revision.
// Group 05's source, models, Cesium setup and renderer remain external.
import {cp, mkdir, readFile, realpath, symlink, writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {join, resolve} from 'node:path';

const [source, destination, socket = 'ws://127.0.0.1:8080/gateway/ws'] = process.argv.slice(2);
if (!source || !destination) throw new Error('usage: prepare.mjs GROUP05_SOURCE NEW_STAGE [GATEWAY_WS_URL]');
const url = new URL(socket);
if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error('expected a WebSocket URL');

async function load(path) {
  return readFile(join(source, path), 'utf8');
}

function replaceOnce(text, needle, replacement) {
  if (text.split(needle).length !== 2) throw new Error('unsupported Group 05 revision: ' + needle);
  return text.replace(needle, () => replacement);
}

let renderer = await load('public/atc_collision_tracker.js');
renderer = replaceOnce(renderer, 'baseLayerPicker: false',
  `baseLayer: window.CESIUM_ION_TOKEN ? undefined : Cesium.ImageryLayer.fromProviderAsync(
    Cesium.TileMapServiceImageryProvider.fromUrl('/Cesium/Assets/Textures/NaturalEarthII')),
  geocoder: Boolean(window.CESIUM_ION_TOKEN),
  navigationInstructionsInitiallyVisible: false,
  baseLayerPicker: false`);
renderer = replaceOnce(renderer, 'duration: 2', 'duration: 0');
renderer = replaceOnce(renderer, 'aircraftStates.push(...generateTestAircraft(50)); // more realistic congestion',
  `// Group 09: use received snapshots and deletes without advancing event positions locally.
const canPredict = a => !a.on_ground && a.track !== null && a.gs > 0 && a.baro_rate !== null;
window.group05Tracks.connect(tracks => {
  const current = new Set(tracks.map(a => a.hex));
  for (const [hex, entity] of aircraftEntities) {
    if (current.has(hex)) continue;
    viewer.entities.remove(entity);
    aircraftEntities.delete(hex);
    const cone = coneEntities.get(hex + "_cone");
    if (cone) viewer.entities.remove(cone);
    coneEntities.delete(hex + "_cone");
  }
  aircraftStates.splice(0, aircraftStates.length, ...tracks);
  updateEntities();
  applyTypeFilter();
  detectCollisions();
  viewer.scene.requestRender();
});`);
renderer = replaceOnce(renderer, 'const type = getAircraftCategory(ac.icaoType);', 'const type = ac.emitterClass;');
renderer = replaceOnce(renderer, 'const isVisible = selectedTypes.has(type);',
  'const isVisible = selectedTypes.has("Show All") || selectedTypes.has(type);');
renderer = replaceOnce(renderer, '    // If "Show All" is selected, select all options\n    Array.from(typeFilterSelect.options).forEach(opt => opt.selected = true);\n    selectedTypes = new Set(Array.from(typeFilterSelect.options).map(opt => opt.value));',
  '    selectedTypes = new Set(["Show All"]);');
renderer = replaceOnce(renderer, 'new Set(["Large Jet",', 'new Set(["Show All", "Large Jet",');
renderer = replaceOnce(renderer, 'const future = predictFuturePosition(ac);', 'const moving = canPredict(ac);\n    const future = moving ? predictFuturePosition(ac) : pos;');
renderer = replaceOnce(renderer, 'const velECEF  = getVelocityMeterSec(ac);',
  'let coneCenter, quat;\n    if (moving) {\n    const velECEF  = getVelocityMeterSec(ac);');
renderer = replaceOnce(renderer, 'const quat  = Cesium.Quaternion.fromAxisAngle(axis, angle);',
  'quat = Cesium.Cartesian3.magnitudeSquared(axis) > 0\n      ? Cesium.Quaternion.fromAxisAngle(axis, angle)\n      : angle < Math.PI / 2 ? Cesium.Quaternion.IDENTITY : Cesium.Quaternion.fromAxisAngle(Cesium.Cartesian3.UNIT_X, Math.PI);');
renderer = replaceOnce(renderer, 'const coneCenter = Cesium.Cartesian3.subtract(pos, halfVec, new Cesium.Cartesian3());',
  'coneCenter = Cesium.Cartesian3.subtract(pos, halfVec, new Cesium.Cartesian3());\n    }');
renderer = replaceOnce(renderer, 'const hpr = new Cesium.HeadingPitchRoll(Cesium.Math.toRadians(ac.track - getHeadingDeduction(ac.icaoType)), 0, 0);\n    const orientation = Cesium.Transforms.headingPitchRollQuaternion(pos, hpr);',
  `const direction = ac.heading_ref === 'true' ? (ac.heading ?? ac.track) : ac.track;
    const orientation = direction === null ? undefined : Cesium.Transforms.headingPitchRollQuaternion(pos,
      new Cesium.HeadingPitchRoll(Cesium.Math.toRadians(direction - getHeadingDeduction(ac.icaoType)), 0, 0));`);
renderer = replaceOnce(renderer, 'name: ac.flight,', 'name: ac.label,');
renderer = replaceOnce(renderer, 'text: ac.flight,', 'text: ac.label,');
renderer = replaceOnce(renderer, 'modelEnt.position    = pos;', 'modelEnt.name = ac.label;\n      modelEnt.label.text = ac.label;\n      modelEnt.position = pos;');
renderer = replaceOnce(renderer, 'const coneId = ac.hex + "_cone";',
  `const coneId = ac.hex + "_cone";
    if (!moving) {
      const cone = coneEntities.get(coneId);
      if (cone) viewer.entities.remove(cone);
      coneEntities.delete(coneId);
      continue;
    }`);
renderer = replaceOnce(renderer, 'const grid = buildGrid(aircraftStates);', 'const grid = buildGrid(aircraftStates.filter(canPredict));');
renderer = replaceOnce(renderer, 'const typeA = getAircraftCategory(A.icaoType);\n    const typeB = getAircraftCategory(B.icaoType);',
  'const typeA = A.emitterClass;\n    const typeB = B.emitterClass;');
renderer = replaceOnce(renderer, 'getAircraftCategory(A.icaoType)} ⇄ ${getAircraftCategory(B.icaoType)',
  'A.emitterClass} ⇄ ${B.emitterClass');
renderer = replaceOnce(renderer, 'if (!selectedTypes.has(typeA) || !selectedTypes.has(typeB)) continue;',
  'if (!selectedTypes.has("Show All") && (!selectedTypes.has(typeA) || !selectedTypes.has(typeB))) continue;');
renderer = replaceOnce(renderer, '\u0024{A.flight}', '\u0024{A.label}');
renderer = replaceOnce(renderer, '\u0024{B.flight}', '\u0024{B.label}');
const loop = renderer.indexOf('setInterval(() => {', renderer.indexOf('// ============ Main Loop ============'));
const loopEnd = renderer.indexOf('}, 2000);', loop);
if (loop < 0 || loopEnd < 0) throw new Error('unsupported Group 05 simulation loop');
renderer = renderer.slice(0, loop) + renderer.slice(loopEnd + '}, 2000);'.length);

let index = await load('public/index.html');
index = replaceOnce(index, '<option value="Large Jet">Large Jet</option>\n            <option value="Small Jet">Small Jet</option>',
  `<option>Small (ADS-B)</option>
            <option>Large (ADS-B)</option>
            <option>High-vortex large (ADS-B)</option>
            <option>Heavy (ADS-B)</option>
            <option>High performance (ADS-B)</option>`);
index = replaceOnce(index, '<option value="Military">Military</option>', '<option>Unknown</option>');
index = replaceOnce(index, '<script src="config-fetch.js"></script>',
  '<script src="live-feed.js"></script>\n    <script src="gateway-address.js"></script>\n    <script src="track-adapter.js"></script>\n    <script src="config-fetch.js"></script>');
const server = replaceOnce(await load('server.js'), 'app.listen(PORT, () => {', "app.listen(PORT, '127.0.0.1', () => {");
const feed = await readFile(new URL('../../ads/live-feed.js', import.meta.url), 'utf8');
const adjustedFeed = replaceOnce(feed, 'new WebSocket(`', 'new WebSocket(opts.websocketUrl ?? `');
const modelDir = await realpath(join(source, 'public/models'));
const dependencies = await realpath(join(source, 'node_modules'));
const stage = resolve(destination);
await mkdir(stage);
await mkdir(join(stage, 'public', 'gateway'), {recursive: true});
await symlink(dependencies, join(stage, 'node_modules'), 'dir');
await symlink(modelDir, join(stage, 'public/models'), 'dir');
await cp(join(source, 'package.json'), join(stage, 'package.json'));
await cp(join(source, 'public/config-fetch.js'), join(stage, 'public/config-fetch.js'));
await cp(new URL('./track-adapter.js', import.meta.url), join(stage, 'public/track-adapter.js'));
await cp(new URL('../../gateway/public/gateway_protocol.mjs', import.meta.url),
  join(stage, 'public/gateway/gateway_protocol.mjs'));
await writeFile(join(stage, 'server.js'), server);
await writeFile(join(stage, 'public/index.html'), index);
await writeFile(join(stage, 'public/atc_collision_tracker.js'), renderer);
await writeFile(join(stage, 'public/live-feed.js'), adjustedFeed);
await writeFile(join(stage, 'public/gateway-address.js'), 'window.group05Gateway = ' + JSON.stringify(url.href) + ';\n');
const hash = createHash('sha256').update(await load('public/atc_collision_tracker.js')).digest('hex');
console.log('Staged Group 05 renderer SHA-256 ' + hash + ' at ' + stage);
