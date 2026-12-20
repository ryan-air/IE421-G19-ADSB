// Stage the adapter against the Spring 2025 Group 05 Box revision.
// Group 05's source, models, Cesium setup and renderer remain external.
import {constants} from 'node:fs';
import {access, cp, mkdir, readFile, realpath, symlink, writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {parseArgs} from 'node:util';
import {validateSite} from '../matlab/beamforming/site-trace.mjs';
import {playbackSpeedSelect, workbenchPanel} from './workbench-panel.mjs';

const {values, positionals: [source, destination, socket = 'ws://127.0.0.1:8080/gateway/ws', extra]} = parseArgs({
  options: {'with-postgres': {type: 'boolean'}, 'with-workbench': {type: 'boolean'}, 'without-workbench': {type: 'boolean'}, 'iq-build': {type: 'string'}, 'beam-site': {type: 'string'}},
  allowPositionals: true
});
if (!source || !destination || extra) {
  throw new Error('usage: prepare.mjs GROUP05_SOURCE NEW_STAGE [GATEWAY_WS_URL] [--with-postgres] [--iq-build BUILD_DIR] [--beam-site SURVEY.json] [--with-workbench | --without-workbench]');
}
const postgres = values['with-postgres'];
const bundled = values['with-workbench'];
const managed = !values['without-workbench'];
if (bundled && !managed) throw new Error('Choose either --with-workbench or --without-workbench.');
const workbenchOrigin = process.env.GROUP05_IQ_WORKBENCH || (managed ? 'http://127.0.0.1:8765' : undefined);
const panel = workbenchPanel(workbenchOrigin, managed);
const beamPresets = JSON.parse(await readFile(new URL('./beam-replay-presets.json', import.meta.url), 'utf8'));
const root = fileURLToPath(new URL('../../', import.meta.url));
const build = resolve(values['iq-build'] || join(root, 'core/build/release'));
const tools = join(build, 'tools');
const binaries = ['adsb-iqsynth', 'adsb-demod', 'adsb-carrier', 'adsb-beast-import', 'adsb-decode', 'adsb-publish'];
if (bundled) {
  for (const binary of binaries) {
    const executable = join(tools, binary);
    await access(executable, constants.X_OK).catch(() => {
      throw new Error('Build the Workbench tools first. Executable missing: ' + executable);
    });
  }
}
const url = new URL(socket);
if (url.pathname === '/gateway/ws') url.pathname = '/gateway/map/ws';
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

function replaceSection(text, start, end, replacement) {
  const from = text.indexOf(start);
  const to = text.indexOf(end, from);
  if (from < 0 || to < 0) throw new Error('unsupported Group 05 revision: ' + start);
  return replaceOnce(text, text.slice(from, to), replacement);
}

let renderer = await load('public/atc_collision_tracker.js');
renderer = replaceOnce(renderer, 'baseLayerPicker: false',
  `baseLayer: window.CESIUM_ION_TOKEN ? undefined : ${imagery},
  geocoder: Boolean(window.CESIUM_ION_TOKEN),
  navigationInstructionsInitiallyVisible: false,
  baseLayerPicker: false`);
renderer = replaceOnce(renderer, '\nviewer.camera.flyTo({',
  '\nbindGroup05TouchControls(viewer);\n\nviewer.camera.flyTo({');
renderer = replaceOnce(renderer, 'duration: 2', 'duration: 0');
renderer = replaceOnce(renderer, 'fromDegrees(-87.6298, 41.8781, 15000)',
  'fromDegrees(-87.6298, 41.8781, 45000)');
// Keep Group 05's designator table and lookup, replacing its fixed multiselect.
renderer = replaceSection(renderer, 'let selectedTypes =', 'const icao_lookup', '');
renderer = replaceSection(renderer, '// ============ Aircraft Type Filter', 'function getAircraftCategory(', '');
renderer = replaceSection(renderer, 'function applyTypeFilter()', '// ============ Parameters Tuning', '');
renderer = replaceOnce(renderer, 'aircraftStates.push(...generateTestAircraft(50)); // more realistic congestion',
  `// Group 09: use received snapshots and deletes without advancing event positions locally.
const canPredict = a => !a.on_ground && a.track !== null && a.gs > 0 && a.baro_rate !== null;
const typeFilter = bindAircraftFilter(document.getElementById('aircraft-filter'), getAircraftCategory, applyTypeFilter);
const {classOf, matches: matchesType} = typeFilter;
// Measured fixes can precede the first positioned feed track.
const updateBeamVisibility = bindRecordedBeamMap(viewer, hex =>
  aircraftEntities.get(hex)?.show ?? matchesType({emitterClass: 'Unknown'}));
const control = document.getElementById('group05-controlled-conflict');
control.checked = new URLSearchParams(location.search).get('conflict') === '1';
let receivedTracks = [];
let kalman;
import('./kalman-panel.mjs').then(({ setupGroup05Kalman }) => {
  kalman = setupGroup05Kalman(viewer);
  updateKalmanTracks();
}).catch(error => console.error('Could not initialize Kalman forecasts', error));
function updateKalmanTracks() {
  kalman?.update(receivedTracks, matchesType, classOf);
}
window.group05Tracks.connect(tracks => {
  receivedTracks = tracks;
  renderTracks();
}, tracks => {
  const positions = tracks.map(a => Cesium.Cartesian3.fromDegrees(a.lon, a.lat, a.alt_baro * 0.3048));
  const area = Cesium.BoundingSphere.fromPoints(positions);
  viewer.camera.flyToBoundingSphere(area, {
    offset: new Cesium.HeadingPitchRange(0, -Math.PI / 2, Math.max(60000, area.radius * 3)),
    duration: 0
  });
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
}
function applyTypeFilter() {
  typeFilter.update(aircraftStates);
  for (const ac of aircraftStates) {
    const visible = matchesType(ac);
    const model = aircraftEntities.get(ac.hex);
    const cone = coneEntities.get(ac.hex + '_cone');
    for (const entity of [model, cone]) {
      if (!entity) continue;
      entity.show = visible;
      if (!visible && viewer.selectedEntity === entity) viewer.selectedEntity = undefined;
      if (!visible && viewer.trackedEntity === entity) viewer.trackedEntity = undefined;
    }
  }
  updateBeamVisibility();
  updateKalmanTracks();
  detectCollisions();
  viewer.scene.requestRender();
}`);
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
  'const grid = new Map([[0, aircraftStates.filter(a => canPredict(a) && matchesType(a))]]);');
renderer = replaceSection(renderer, '// Skip if either aircraft\'s type', 'if (getVertSepFt(A, B)', '');
renderer = replaceOnce(renderer, 'const { t, d, diverging } = cpa(A, B);\n    if (diverging) continue;',
  `if (Boolean(A.demo) !== Boolean(B.demo)) continue;
    const closest = cpa(A, B);
    if (!closest || closest.d > params.maxHorizSepNM * 1852) continue;
    const {t, d} = closest;`);
renderer = replaceOnce(renderer, '${(score * 100).toFixed(1)}% risk', '${(score * 100).toFixed(1)}% score');
const oldCamera = renderer.indexOf('// Function to track camera to a specific aircraft');
const mainLogic = renderer.indexOf('// ============ Main Logic', oldCamera);
if (oldCamera < 0 || mainLogic < 0) throw new Error('unsupported Group 05 conflict panel');
renderer = renderer.slice(0, oldCamera) + `const updateCollisionBox = bindConflictNotices(
  collisionBox, (a, b) => {
    const positions = [a, b].map(ac => Cesium.Cartesian3.fromDegrees(ac.lon, ac.lat, ac.alt_baro * 0.3048));
    const area = Cesium.BoundingSphere.fromPoints(positions);
    area.radius = Math.max(1000, area.radius) * 1.6;
    viewer.camera.flyToBoundingSphere(area, {
      offset: new Cesium.HeadingPitchRange(0, -Math.PI / 2, 0),
      duration: 0.8
    });
  }, ac => classOf(ac)
);

` + renderer.slice(mainLogic);
const loop = renderer.indexOf('setInterval(() => {', renderer.indexOf('// ============ Main Loop ============'));
const loopEnd = renderer.indexOf('}, 2000);', loop);
if (loop < 0 || loopEnd < 0) throw new Error('unsupported Group 05 simulation loop');
renderer = renderer.slice(0, loop) + renderer.slice(loopEnd + '}, 2000);'.length);

let index = await load('public/index.html');
index = replaceOnce(index, '<meta charset="UTF-8">',
  '<meta charset="UTF-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1">');
index = replaceOnce(index, '</style>', '</style>\n  <link rel="stylesheet" href="touch-controls.css?v=5">');
index = replaceOnce(index, '    <div id="collisionBox">', `    <div id="group05-map-ui">
    <div id="group05-traffic">
    <div id="collisionBox">`);
index = replaceOnce(index, '    <div id="controlPanel">', `
    ${postgres ? '<label id="group05-source-control">Aircraft source <select id="group05-aircraft-source"><option value="feed">Track feed</option><option value="postgres">PostgreSQL</option></select></label>' : ''}
    <output id="group05-feed-status" aria-live="polite"></output>
    <div id="group05-activity">
      <details id="group05-tools" open>
        <summary>Replay and labs</summary>
        <div class="group05-actions">
          ${workbenchOrigin ? '<button type="button" id="group05-iq-open" aria-haspopup="dialog">IQ Workbench</button>' : ''}
          ${managed ? '<button type="button" id="dashboard-import" aria-haspopup="dialog">Import recording</button>' : ''}
          <button type="button" id="beamforming-open" aria-haspopup="dialog">Beamforming Lab</button>
          <button type="button" id="helicopter-open" disabled>Helicopter demo map</button>
          ${managed ? '<button type="button" id="beam-replay-demo" disabled>Replay beamforming pass</button>' : ''}
        </div>
        ${managed ? `<label class="beam-pass-choice">Beamforming pass
          <select id="beam-pass-choice">${beamPresets.map(p => `<option value="${p.id}">${p.label}</option>`).join('')}</select>
        </label>` : ''}
        <label class="group05-conflict-toggle"><input id="group05-controlled-conflict" type="checkbox"> Show controlled conflict (synthetic aircraft)</label>
      </details>
      <button type="button" id="beamforming-clear" hidden>Clear recorded pass</button>
      <section id="helicopter-demo" aria-labelledby="helicopter-title" hidden>
        <header><h2 id="helicopter-title">Helicopter passes</h2><button id="helicopter-close" aria-label="Exit helicopter demo">Close</button></header>
        <p>Dec 14 · Chicago · <strong id="helicopter-total"></strong></p>
        <div id="helicopter-tracks"></div>
        <div class="helicopter-playback">
          <label for="helicopter-time">Recording time</label>
          <span id="helicopter-clock" role="timer"></span>
          <input id="helicopter-time" type="range" step="any">
          <button type="button" id="helicopter-play">Play</button>
          <label><input id="helicopter-loop" type="checkbox"> Loop</label>
          ${playbackSpeedSelect('helicopter-speed')}
        </div>
        <p class="helicopter-legend"><span class="cv">━ Constant velocity</span> <span class="turn">┄ Turn-aware</span><br>
          <span class="weighted">◆ Unequal-weight addition</span><br><span class="equal">● Equal-weight addition</span></p>
        <label for="helicopter-event">Inspect a forecast or extra reply</label>
        <select id="helicopter-event"><option value="">Both tracks · overview</option></select>
        <div class="helicopter-nav"><button id="helicopter-overview">Fit both tracks</button><button id="helicopter-next">Next event →</button></div>
        <output id="helicopter-detail" aria-live="polite"></output>
      </section>
      ${panel}
    </div>
    </div>
    <div id="group05-map-dock">
    <div id="controlPanel" hidden>`);
index = replaceSection(index, '        <h3>Aircraft Type Filter</h3>', '    <script src="config-fetch.js">',
  `        <h3 id="aircraft-filter-heading">Aircraft Type Filter</h3>
        <div id="aircraft-filter" role="group" aria-labelledby="aircraft-filter-heading">
          <div><span></span><button type="button">Show All</button></div>
        </div>
    </div>
    <div id="group05-touch-controls" role="group" aria-label="Map controls">
      <button type="button" data-camera="zoomIn" aria-label="Zoom in">+</button>
      <button type="button" data-camera="zoomOut" aria-label="Zoom out">−</button>
      <button type="button" data-camera="tiltUp" aria-label="Tilt up">↑</button>
      <button type="button" data-camera="tiltDown" aria-label="Tilt down">↓</button>
      <button type="button" data-camera="rotateLeft" aria-label="Rotate left">⟲</button>
      <button type="button" data-camera="rotateRight" aria-label="Rotate right">⟳</button>
      <button type="button" aria-controls="controlPanel" aria-expanded="false">Settings</button>
    </div>
    </div>
    </div>

`);
index = replaceOnce(index, '<script src="config-fetch.js"></script>',
  `<dialog id="beamforming-panel" class="dashboard-dialog" aria-labelledby="beamforming-title">
      <form method="dialog" class="dialog-bar"><strong id="beamforming-title">Beamforming Lab</strong><button>Return to map</button></form>
      <iframe title="Beamforming Lab"></iframe>
    </dialog>
    <script>if (matchMedia('(max-width: 600px)').matches) document.getElementById('group05-tools').open = false;</script>
    <script src="beamforming-panel.js"></script>
    <script src="recorded-beam-map.js"></script>
    <script src="touch-controls.js?v=2"></script>
    <script src="live-feed.js"></script>
    <script src="gateway-address.js"></script>
    <script src="conflict-notices.js"></script>
    <script src="aircraft-filter.js"></script>
    <script src="track-adapter.js"></script>
    <script src="config-fetch.js"></script>`);
let server = await load('server.js');
if (postgres) {
  const staticFiles = "app.use(express.static(path.join(__dirname, 'public')));";
  server = replaceOnce(server, staticFiles,
    "require('./postgres-source.cjs').registerPostgres(app);\n" + staticFiles);
}
if (managed) {
  const originalListen = 'app.listen(PORT, () => {\n  console.log(`Server running at http://localhost:${PORT}`);\n});';
  const workbenchPort = Number(new URL(workbenchOrigin).port || 80);
  const runtime = bundled ? "path.join(__dirname, 'workbench')" : JSON.stringify(root);
  const runtimeBuild = bundled ? "path.join(runtime, 'core/build/release')" : JSON.stringify(build);
  const staticFiles = "app.use(express.static(path.join(__dirname, 'public')));";
  server = replaceOnce(server, staticFiles, `const {startWorkbench} = require('./workbench-launch.cjs');
const {registerReplay} = require('./dashboard-replay.cjs');
const runtime = ${runtime};
const build = ${runtimeBuild};
const dashboardPort = Number(PORT);
const routeGateway = registerReplay(app, {
  dashboardPort, usualGateway: ${JSON.stringify(url.href)},
  addressFile: path.join(__dirname, 'public/gateway-address.js'),
  workbenchOrigin: 'http://127.0.0.1:${workbenchPort}',
  gatewayModule: path.join(runtime, 'gateway/src/gateway.mjs'),
  captureScript: path.join(runtime, 'bench/iq-gui/map_capture.py'),
  publisher: path.join(build, 'tools/adsb-publish')
});
${staticFiles}`);
  server = replaceOnce(server, originalListen, `startWorkbench(dashboardPort, ${workbenchPort}, {
  script: path.join(runtime, 'bench/iq-gui/server.py'), build
}).then(() => {
  const server = app.listen(Number(PORT), '127.0.0.1', (error) => {
    if (error) throw error;
    console.log('Spring dashboard: http://127.0.0.1:' + PORT);
  });
  server.on('upgrade', routeGateway);
  server.requestTimeout = 60 * 60_000; // Large local capture uploads.
}).catch((error) => {
  console.error('Could not start the Spring dashboard bundle:', error.message);
  process.exit(1);
});`);
} else {
  server = replaceOnce(server, 'app.listen(PORT, () => {', "app.listen(PORT, '127.0.0.1', () => {");
}
const modelDir = await realpath(join(source, 'public/models'));
const dependencies = await realpath(join(source, 'node_modules'));
let siteReport;
if (values['beam-site']) {
  if (!managed) throw Error('--beam-site requires the replay controls.');
  siteReport = JSON.parse(await readFile(join(root, 'bench/matlab/beamforming/dec09-later.json'), 'utf8'));
  siteReport.site = JSON.parse(await readFile(values['beam-site'], 'utf8'));
  validateSite(siteReport.site, siteReport);
}
const stage = resolve(destination);
await mkdir(stage);
await mkdir(join(stage, 'public', 'gateway'), {recursive: true});
if (bundled) {
  await cp(dependencies, join(stage, 'node_modules'), {recursive: true, dereference: true});
  await cp(modelDir, join(stage, 'public/models'), {recursive: true, dereference: true});
  const workbench = join(stage, 'workbench');
  const files = [
    ...['server.py', 'generators.py', 'recordings.py', 'map_capture.py', 'beam.html', 'beam.js', 'index.html', 'app.css', 'app.js']
      .map(file => 'bench/iq-gui/' + file),
    ...['beast_frames.py', 'iq-score.py', 'compare-iq.py', 'carrier-study.py', 'coherent_iq.py']
      .map(file => 'core/scripts/' + file),
    ...['analyze_recording.py', 'measure_pass.py', 'track_pass.py', 'track_phase.py'].map(file => 'bench/coherent/' + file),
    ...['clock', 'feed', 'feed_client', 'forecast_observations', 'gateway', 'prediction', 'turn_forecast', 'websocket']
      .map(file => 'gateway/src/' + file + '.mjs'),
    'gateway/public/gateway_protocol.mjs',
    'protocol/generated/feed_messages.mjs',
    'bench/iq-scenarios/collision-and-horizon.csv'
  ];
  for (const file of files) await cp(join(root, file), join(workbench, file));
  await cp(join(root, 'bench/matlab'), join(workbench, 'bench/matlab'), {recursive: true});
  for (const binary of binaries) await cp(join(tools, binary), join(workbench, 'core/build/release/tools', binary));
} else {
  await symlink(dependencies, join(stage, 'node_modules'), 'dir');
  await symlink(modelDir, join(stage, 'public/models'), 'dir');
}
if (managed) {
  for (const {file} of beamPresets) await cp(join(root, 'bench/coherent', file), join(stage, file));
  await cp(new URL('./playback-rates.cjs', import.meta.url), join(stage, 'playback-rates.cjs'));
  await cp(new URL('./beam-replay-presets.json', import.meta.url), join(stage, 'beam-replay-presets.json'));
  for (const file of ['workbench-launch.cjs', 'dashboard-replay.cjs']) {
    await cp(new URL('./' + file, import.meta.url), join(stage, file));
  }
  await cp(new URL('./replay-controls.js', import.meta.url), join(stage, 'public/replay-controls.js'));
}
await cp(join(source, 'package.json'), join(stage, 'package.json'));
await cp(join(source, 'public/config-fetch.js'), join(stage, 'public/config-fetch.js'));
await cp(new URL('./track-adapter.js', import.meta.url), join(stage, 'public/track-adapter.js'));
for (const asset of ['touch-controls.css', 'touch-controls.js', 'conflict-notices.js', 'aircraft-filter.js', 'beamforming-panel.js', 'recorded-beam-map.js']) {
  await cp(new URL('./' + asset, import.meta.url), join(stage, 'public', asset));
}
await cp(join(root, 'bench/matlab/beamforming'), join(stage, 'public/beamforming'), {recursive: true});
for (const page of ['recorded.html', 'beamforming.html']) {
  const file = join(stage, 'public/beamforming', page);
  const html = await readFile(file, 'utf8');
  const link = '<a href="http://127.0.0.1:8765/beam.html" target="_blank" rel="noopener">Analyze your recording</a>';
  await writeFile(file, html.replace(link, managed ? '<a href="/?import=1" target="_top">Analyze your recording</a>' :
    workbenchOrigin ? link.replace('http://127.0.0.1:8765', workbenchOrigin) : ''));
}
if (siteReport) await writeFile(join(stage, 'public/beamforming/dec09-later.json'), JSON.stringify(siteReport));
for (const asset of ['kalman-panel.mjs', 'kalman-worker.mjs']) {
  await cp(new URL('./' + asset, import.meta.url), join(stage, 'public', asset));
}
for (const model of ['prediction.mjs', 'turn_forecast.mjs', 'flight_models.mjs', 'chicago_routes.mjs', 'chicago_navdata.mjs', 'six_second_forecast.mjs']) {
  await cp(new URL('../../gateway/src/' + model, import.meta.url), join(stage, 'public/gateway', model));
}
await cp(new URL('../../gateway/public/gateway_protocol.mjs', import.meta.url),
  join(stage, 'public/gateway/gateway_protocol.mjs'));
if (postgres) await cp(new URL('./postgres-source.cjs', import.meta.url), join(stage, 'postgres-source.cjs'));
await writeFile(join(stage, 'server.js'), server);
await writeFile(join(stage, 'public/index.html'), index);
await writeFile(join(stage, 'public/atc_collision_tracker.js'), renderer);
await cp(new URL('../../gateway/public/live-feed.js', import.meta.url), join(stage, 'public/live-feed.js'));
await writeFile(join(stage, 'public/gateway-address.js'),
  'window.group05Gateway = ' + JSON.stringify(url.href) + ';\nwindow.group05Types = ' + JSON.stringify(types) + ';\n');
const hash = createHash('sha256').update(await load('public/atc_collision_tracker.js')).digest('hex');
console.log('Staged Group 05 renderer SHA-256 ' + hash + ' at ' + stage);
