// Stage the adapter against the Spring 2025 Group 05 Box revision.
// Group 05's source, models, Cesium setup and renderer remain external.
import {cp, mkdir, readFile, realpath, symlink, writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {join, resolve} from 'node:path';
import {workbenchPanel} from './workbench-panel.mjs';

const [source, destination, socket = 'ws://127.0.0.1:8080/gateway/ws'] = process.argv.slice(2);
if (!source || !destination) throw new Error('usage: prepare.mjs GROUP05_SOURCE NEW_STAGE [GATEWAY_WS_URL]');
const url = new URL(socket);
if (!['ws:', 'wss:'].includes(url.protocol)) throw new Error('expected a WebSocket URL');
const typeFile = process.env.GROUP05_TYPE_LOOKUP;
const rawTypes = typeFile ? JSON.parse(await readFile(typeFile, 'utf8')) : {};
const types = Object.fromEntries(Object.entries(rawTypes).filter(([key, value]) =>
  /^[A-F0-9]{6}$/.test(key) && typeof value === 'string' && /^[A-Z0-9]{2,4}$/.test(value)));
const offline = process.env.GROUP05_OFFLINE_IMAGERY === '1';
const imagery = offline
  ? "Cesium.ImageryLayer.fromProviderAsync(Cesium.TileMapServiceImageryProvider.fromUrl('/Cesium/Assets/Textures/NaturalEarthII'))"
  : `new Cesium.ImageryLayer(new Cesium.UrlTemplateImageryProvider({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      credit: 'Imagery © Esri and contributors'
    }))`;

async function load(path) {
  return readFile(join(source, path), 'utf8');
}

function replaceOnce(text, needle, replacement) {
  if (text.split(needle).length !== 2) throw new Error('unsupported Group 05 revision: ' + needle);
  return text.replace(needle, () => replacement);
}

let renderer = await load('public/atc_collision_tracker.js');
renderer = replaceOnce(renderer, 'baseLayerPicker: false',
  `baseLayer: window.CESIUM_ION_TOKEN ? undefined : ${imagery},
  geocoder: Boolean(window.CESIUM_ION_TOKEN),
  navigationInstructionsInitiallyVisible: false,
  baseLayerPicker: false`);
renderer = replaceOnce(renderer, 'duration: 2', 'duration: 0');
renderer = replaceOnce(renderer, 'fromDegrees(-87.6298, 41.8781, 15000)',
  'fromDegrees(-87.6298, 41.8781, 45000)');
renderer = replaceOnce(renderer, 'aircraftStates.push(...generateTestAircraft(50)); // more realistic congestion',
  `// Group 09: use received snapshots and deletes without advancing event positions locally.
const canPredict = a => !a.on_ground && a.track !== null && a.gs > 0 && a.baro_rate !== null;
const classOf = a => {
  const exact = getAircraftCategory(a.icaoType);
  if (exact !== 'Unknown') return exact;
  return ['Light Aircraft', 'Rotary Wing'].includes(a.emitterClass) ? a.emitterClass : 'Unknown';
};
const control = document.getElementById('group05-controlled-conflict');
control.checked = new URLSearchParams(location.search).get('conflict') === '1';
let receivedTracks = [];
window.group05Tracks.connect(tracks => {
  receivedTracks = tracks;
  renderTracks();
});
control.addEventListener('change', renderTracks);
function renderTracks() {
  const tracks = control.checked ? receivedTracks.concat(window.group05Tracks.demoTraffic()) : receivedTracks;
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
}`);
renderer = replaceOnce(renderer, 'const type = getAircraftCategory(ac.icaoType);', 'const type = classOf(ac);');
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
      new Cesium.HeadingPitchRoll(Cesium.Math.toRadians(direction - getHeadingDeduction()), 0, 0));`);
renderer = replaceOnce(renderer, 'uri: getModelUriForAircraft(ac.icaoType),', 'uri: getModelUriForAircraft(),');
renderer = replaceOnce(renderer, 'scale: getModelSizeForAircraft(ac.icaoType),', 'scale: getModelSizeForAircraft(),');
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
const cpaStart = renderer.indexOf('function cpa(a, b) {');
const cpaEnd = renderer.indexOf('\n/**', cpaStart);
if (cpaStart < 0 || cpaEnd < 0) throw new Error('unsupported Group 05 CPA function');
renderer = renderer.slice(0, cpaStart) + `function cpa(a, b) {
  const pa = Cesium.Cartesian3.fromDegrees(a.lon, a.lat, a.alt_baro * 0.3048);
  const pb = Cesium.Cartesian3.fromDegrees(b.lon, b.lat, b.alt_baro * 0.3048);
  const r = Cesium.Cartesian3.subtract(pb, pa, new Cesium.Cartesian3());
  const v = Cesium.Cartesian3.subtract(getVelocityMeterSec(b), getVelocityMeterSec(a), new Cesium.Cartesian3());
  return window.group05Tracks.closestApproach(r, v, params.horizonSec);
}
` + renderer.slice(cpaEnd);
renderer = replaceOnce(renderer, 'const grid = buildGrid(aircraftStates);',
  'const grid = new Map([[0, aircraftStates.filter(canPredict)]]);');
renderer = replaceOnce(renderer, 'const typeA = getAircraftCategory(A.icaoType);\n    const typeB = getAircraftCategory(B.icaoType);',
  'const typeA = classOf(A);\n    const typeB = classOf(B);');
renderer = replaceOnce(renderer, 'getAircraftCategory(A.icaoType)} ⇄ ${getAircraftCategory(B.icaoType)',
  'classOf(A)} ⇄ ${classOf(B)');
renderer = replaceOnce(renderer, 'const { t, d, diverging } = cpa(A, B);\n    if (diverging) continue;',
  `if (Boolean(A.demo) !== Boolean(B.demo)) continue;
    const closest = cpa(A, B);
    if (!closest || closest.d > params.maxHorizSepNM * 1852) continue;
    const {t, d} = closest;`);
renderer = replaceOnce(renderer, 'const distanceAtCPA = d.toFixed(1);', 'const distanceAtCPA = (d / 1852).toFixed(2);');
renderer = replaceOnce(renderer, 'Risk: ${riskPercent}%', 'Score: ${riskPercent}%');
renderer = replaceOnce(renderer, '${(score * 100).toFixed(1)}% risk', '${(score * 100).toFixed(1)}% score');
renderer = replaceOnce(renderer, 'if (!selectedTypes.has(typeA) || !selectedTypes.has(typeB)) continue;',
  'if (!selectedTypes.has("Show All") && (!selectedTypes.has(typeA) || !selectedTypes.has(typeB))) continue;');
renderer = replaceOnce(renderer, '\u0024{A.flight}', '\u0024{A.label}');
renderer = replaceOnce(renderer, '\u0024{B.flight}', '\u0024{B.label}');
const loop = renderer.indexOf('setInterval(() => {', renderer.indexOf('// ============ Main Loop ============'));
const loopEnd = renderer.indexOf('}, 2000);', loop);
if (loop < 0 || loopEnd < 0) throw new Error('unsupported Group 05 simulation loop');
renderer = renderer.slice(0, loop) + renderer.slice(loopEnd + '}, 2000);'.length);

let index = await load('public/index.html');
index = replaceOnce(index, '<option value="Military">Military</option>',
  '<option value="Military">Military</option>\n            <option>Unknown</option>');
index = replaceOnce(index, '<script src="config-fetch.js"></script>',
  `<label style="position:absolute;bottom:65px;left:10px;background:#151515;color:white;padding:6px;z-index:2">
      <input id="group05-controlled-conflict" type="checkbox"> Show controlled conflict (synthetic aircraft)
    </label>
    ${workbenchPanel(process.env.GROUP05_IQ_WORKBENCH)}
    <script src="live-feed.js"></script>
    <script src="gateway-address.js"></script>
    <script src="track-adapter.js"></script>
    <script src="config-fetch.js"></script>`);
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
await writeFile(join(stage, 'public/gateway-address.js'),
  'window.group05Gateway = ' + JSON.stringify(url.href) + ';\nwindow.group05Types = ' + JSON.stringify(types) + ';\n');
const hash = createHash('sha256').update(await load('public/atc_collision_tracker.js')).digest('hex');
console.log('Staged Group 05 renderer SHA-256 ' + hash + ' at ' + stage);
