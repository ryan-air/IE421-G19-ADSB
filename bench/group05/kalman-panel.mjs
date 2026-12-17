import { radiusM, sixSecondForecasts } from './gateway/six_second_forecast.mjs';

import { windEstimate, windVelocity } from './gateway/flight_models.mjs';

const historyMs = 20_000;
const positionReportMask = 1 | (1 << 12); // kPosition and kPositionRefresh
const positionTimeoutMs = 15_000;
const feetToMetres = 0.3048;

function addObservation(samples, observation, fields, reported, cutoff) {
  const last = samples.at(-1);
  if (!last || (last.timestamp < observation.timestamp &&
    (reported || fields.some((field) => last[field] !== observation[field])))) {
    samples.push(observation);
  }
  while (samples.length && samples[0].timestamp < cutoff) samples.shift();
}

function sampleTurn() {
  const altitude = 5500;
  const speed = 255;
  const positions = [];
  const velocities = [];
  let lat = 41.828;
  let lon = -87.743;
  for (let i = 0; i <= 20; i++) {
    const timestamp = i * 500;
    const track = 35 + i * 1.4;
    positions.push({ timestamp, lat, lon, altitude });
    velocities.push({ timestamp, speed, track });
    const radians = track * Math.PI / 180;
    const distance = speed * 1852 / 7200;
    lat += distance * Math.cos(radians) / 111120;
    lon += distance * Math.sin(radians) / (111120 * Math.cos(lat * Math.PI / 180));
  }
  const aircraft = { ...positions.at(-1), ...velocities.at(-1) };
  return { aircraft, positions, velocities };
}

export function canForecast({ aircraft, positions }, nowMs) {
  const latest = positions.at(-1);
  return latest && nowMs - latest.timestamp <= positionTimeoutMs &&
    (positions.length >= 2 || (aircraft.on_ground && aircraft.gs === 0) || (Number.isFinite(aircraft.gs) && aircraft.gs > 0 && Number.isFinite(aircraft.track)));
}

const displayRadiusNm = 10;
const radians = Math.PI / 180;
const maxHaversine = Math.sin(displayRadiusNm * 1852 / (2 * 6371008.8)) ** 2;

export function withinDisplayRadius(aircraft, center) {
  if (!center) return false;
  const dLat = (aircraft.lat - center.lat) * radians;
  const dLon = (aircraft.lon - center.lon) * radians;
  const haversine = Math.sin(dLat / 2) ** 2 + Math.cos(aircraft.lat * radians) *
    Math.cos(center.lat * radians) * Math.sin(dLon / 2) ** 2;
  return haversine <= maxHaversine;
}

function mapCenter(viewer) {
  const { canvas, camera } = viewer;
  if (!canvas.clientWidth || !canvas.clientHeight) return null;
  const globe = viewer.scene.globe;
  const pixel = new Cesium.Cartesian2(canvas.clientWidth / 2, canvas.clientHeight / 2);
  const ray = camera.getPickRay(pixel);
  const hit = (ray && globe.pick(ray, viewer.scene)) || camera.pickEllipsoid(pixel, globe.ellipsoid);
  if (!hit) return null;
  const p = globe.ellipsoid.cartesianToCartographic(hit);
  return { lat: Cesium.Math.toDegrees(p.latitude), lon: Cesium.Math.toDegrees(p.longitude) };
}

export function setupGroup05Kalman(viewer) {
  const controls = document.getElementById('controlPanel');
  controls.insertAdjacentHTML('afterbegin', `
    <details class="kalman-comparison">
      <summary>Kalman forecasts</summary>
      <p class="kalman-caption">6-second paths · nominal 95% endpoint radii</p>
      <label><input type="checkbox" id="kalman-constant" checked> <span class="kalman-line constant"></span> Constant velocity</label>
      <label><input type="checkbox" id="kalman-turn" checked> <span class="kalman-line turn"></span> Turn-aware (IMM)</label>
      <label><input type="checkbox" id="kalman-surface" checked> Surface motion</label>
      <label for="kalman-aircraft">Forecast details</label>
      <select id="kalman-aircraft"><option value="">All within ${displayRadiusNm} NM of map center</option><option value="sample">Sample turn (simulated)</option></select>
      <button type="button" id="kalman-focus" disabled>Zoom to forecast</button>
      <p id="kalman-status" role="status"></p>
      <p id="kalman-probability" hidden></p>
      <p id="kalman-outlook" hidden></p>
    </details>
    <style>
      #controlPanel .kalman-comparison { margin-bottom: 14px; padding: 9px 10px; border: 1px solid #5a6574; border-radius: 5px; background: #131922; }
      .kalman-comparison summary { cursor: pointer; font-weight: 700; color: #f0f5fc; }
      .kalman-comparison p { margin: 8px 0; line-height: 1.4; color: #c8d3e3; }
      .kalman-comparison .kalman-caption { font-size: 11px; }
      #controlPanel .kalman-comparison label { justify-content: flex-start; gap: 7px; margin-bottom: 6px; }
      #controlPanel .kalman-comparison input { margin: 0; }
      .kalman-line { width: 17px; border-top: 2px solid #73ddff; }
      .kalman-line.turn { border-top: 2px dashed #e9a1fc; }
      .kalman-comparison select, .kalman-comparison button { box-sizing: border-box; width: 100%; margin-bottom: 6px; padding: 5px; background: #232c3a; border: 1px solid #677489; border-radius: 3px; color: #f0f5fc; }
      .kalman-comparison button:disabled { opacity: 0.45; }
      #kalman-status { margin: 2px 0 0; }
    </style>`);
  const select = document.getElementById('kalman-aircraft');
  const focus = document.getElementById('kalman-focus');
  const status = document.getElementById('kalman-status');
  const probability = document.getElementById('kalman-probability');
  const outlook = document.getElementById('kalman-outlook');
  const constantColor = Cesium.Color.fromCssColorString('#73ddff');
  const turnColor = Cesium.Color.fromCssColorString('#e9a1fc');
  const models = [
    { label: 'Constant velocity', input: document.getElementById('kalman-constant'), color: constantColor, material: constantColor, width: 5 },
    { label: 'Turn-aware', input: document.getElementById('kalman-turn'), color: turnColor,
      material: new Cesium.PolylineDashMaterialProperty({ color: turnColor, dashLength: 14 }), width: 3 },
  ];
  const surfaceColor = Cesium.Color.fromCssColorString('#9ce6ac');
  models.push({ label: 'Surface motion', input: document.getElementById('kalman-surface'),
    color: surfaceColor, material: surfaceColor, width: 3 });
  const layer = new Cesium.CustomDataSource('Kalman forecasts');
  viewer.dataSources.add(layer);
  const histories = new Map();
  const sample = sampleTurn();
  let nowMs = 0;
  const worker = new Worker(new URL('./kalman-worker.mjs', import.meta.url), { type: 'module' });
  const drawings = new Map();
  sample.forecasts = sixSecondForecasts(sample, sample.aircraft.timestamp);
  let inFlight;
  let workTimer;
  let dirty = false;
  let workerFailed = false;
  let visible = () => true;
  let options = '';
  let focusSphere;
  let pendingRender;

  function draw(points, model, hex, index, previous) {
    const positions = points.map(({ lat, lon, altitude }) =>
      Cesium.Cartesian3.fromDegrees(lon, lat, altitude * feetToMetres));
    const endpoint = positions.at(-1);
    const radius = points.at(-1).radius;
    const frame = Cesium.Transforms.eastNorthUpToFixedFrame(endpoint);
    const ring = Array.from({ length: 41 }, (_, i) => {
      const angle = 2 * Math.PI * i / 40;
      return Cesium.Matrix4.multiplyByPoint(frame,
        new Cesium.Cartesian3(radius * Math.cos(angle), radius * Math.sin(angle), 0), new Cesium.Cartesian3());
    });
    const line = { material: model.material, arcType: index === 2 ? Cesium.ArcType.GEODESIC : Cesium.ArcType.NONE, clampToGround: index === 2 };
    const pathEntity = previous?.path ?? layer.entities.add({
      id: hex + '-' + index + '-path',
      point: { heightReference: index === 2 ? Cesium.HeightReference.CLAMP_TO_GROUND : Cesium.HeightReference.NONE, pixelSize: 7, color: model.color, outlineColor: Cesium.Color.BLACK, outlineWidth: 1 },
      polyline: { ...line, width: model.width },
    });
    const ringEntity = previous?.ring ?? layer.entities.add({
      id: hex + '-' + index + '-ring', polyline: { ...line, width: 2 },
    });
    pathEntity.position = endpoint;
    pathEntity.polyline.positions = positions;
    ringEntity.polyline.positions = ring;
    return { path: pathEntity, ring: ringEntity, points, bounds: positions.concat(ring) };
  }

  function renderPaths() {
    const simulated = select.value === 'sample';
    const center = mapCenter(viewer);
    const nextKeys = new Set();
    const bounds = [];
    let nearby = 0;
    let available = 0;
    let detail;
    for (const [hex, entry] of simulated ? [['sample', sample]] : histories) {
      if (!simulated && (!canForecast(entry, nowMs) || !visible(entry.aircraft))) continue;
      const paths = entry.forecasts;
      if (!paths) continue;
      const inRadius = simulated || withinDisplayRadius(entry.aircraft, center);
      const selected = select.value === hex;
      const endpoints = [];
      const estimates = [];
      let cohort;
      let hasPath = false;
      for (const [index, model] of models.entries()) {
        const path = paths[index];
        if (!model.input.checked || !path) continue;
        hasPath = true;
        const key = hex + '-' + index;
        if (inRadius) {
          nextKeys.add(key);
          let drawing = drawings.get(key);
          if (drawing?.points !== path) {
            drawing = draw(path, model, hex, index, drawing);
            drawings.set(key, drawing);
          }
          if (!select.value || selected) bounds.push(...drawing.bounds);
        }
        if (selected) {
          const end = path.at(-1);
          endpoints.push(Cesium.Cartesian3.fromDegrees(end.lon, end.lat, end.altitude * feetToMetres));
          if (!inRadius) bounds.push(...path.map(p => Cesium.Cartesian3.fromDegrees(p.lon, p.lat, p.altitude * feetToMetres)));
          const est = end.horizontalContainment;
          if (est) {
            cohort = est.cohort;
            estimates.push(model.label + ' ' + (est.probability * 100).toFixed(1) +
              '% (' + est.hits + '/' + est.trials + ')');
          }
        }
      }
      if (hasPath) {
        available++;
        if (inRadius) nearby++;
      }
      if (selected) detail = { endpoints, estimates, cohort, inRadius, outlook: entry.outlook, ground: entry.aircraft.on_ground };
    }
    for (const [key, drawing] of drawings) {
      if (nextKeys.has(key)) continue;
      layer.entities.remove(drawing.path);
      layer.entities.remove(drawing.ring);
      drawings.delete(key);
    }
    focusSphere = bounds.length ? Cesium.BoundingSphere.fromPoints(bounds) : undefined;
    focus.disabled = !focusSphere;
    const projection = detail?.outlook;
    outlook.hidden = !projection;
    if (projection) {
      const items = ['Experimental 5-minute projection ' + projection.lat.toFixed(3) + '°, ' + projection.lon.toFixed(3) + '°'];
      if (projection.route) {
        const r = projection.route;
        items.push('5 min alternative along ' + r.kind + ' ' + r.route + ' toward ' + r.nextFix +
          ' at ' + r.lat.toFixed(3) + '°, ' + r.lon.toFixed(3) + '°');
      }
      if (projection.shortAlternative) {
        const r = projection.shortAlternative;
        items.push('6 s alternative along ' + r.route + ' toward ' + r.nextFix + ' differs by ' + Math.round(r.shiftM) + ' m');
      }
      if (Number.isFinite(projection.altitude)) items.push(Math.round(projection.altitude) + ' ft ' + (projection.altitudeReference ?? ''));
      if (projection.intent?.valid & 1) items.push((projection.intent.fms ? 'FMS' : 'MCP/FCU') +
        ' selected ' + projection.intent.altFt + ' ft' + (projection.capture ? ' (capture projected)' : ''));
      if (projection.intent?.valid & 2) items.push('setting ' + projection.intent.qnh + ' hPa');
      if (projection.intent?.valid & 4) items.push('selected heading ' + Math.round(projection.intent.heading) + '°');
      if (projection.intent?.valid & 8) {
        const modes = ['ap', 'hold', 'vnav', 'lnav', 'approach'].filter(name => projection.intent[name]);
        if (modes.length) items.push(modes.join(' / ').toUpperCase());
      }
      if (projection.advisory) items.push('active resolution advisory');
      if (projection.emergency) items.push('emergency code ' + projection.emergency);
      if (projection.wind) items.push('wind E/N ' + projection.wind.east.toFixed(1) + '/' + projection.wind.north.toFixed(1) + ' m/s');
      items.push(projection.doppler ? 'Doppler at +6 s ' + Math.round(projection.doppler.hz) + ' Hz' : 'receiver Doppler unavailable');
      outlook.textContent = items.join(' · ');
    }
    probability.hidden = !detail?.endpoints.length || detail.ground;
    probability.textContent = probability.hidden ? '' : detail.estimates.length
      ? 'Estimated chance within ' + radiusM + ' m horizontally at +6 s (' + detail.cohort +
        ' recent course change). ' + detail.estimates.join(' · ') + ' in replay.'
      : 'Six-second probability unavailable for this track history.';
    if (workerFailed && !simulated) return 'Forecast worker unavailable. Reload the dashboard to retry.';
    if (models.every(model => !model.input.checked)) return 'Choose a filter to draw its path.';
    if (!simulated && !histories.size) return 'Waiting for aircraft positions. Check the live feed or start a replay.';
    if (!simulated && !center && !select.value) return 'Point the center of the map at the globe to see nearby forecasts.';
    if (!select.value && !available) return 'Waiting for visible aircraft with enough reports for the selected filters.';
    if (!select.value) return nearby + ' of ' + available + ' forecastable aircraft within ' + displayRadiusNm + ' NM of map center.';
    if (!detail?.endpoints.length) return 'Waiting for recent reports for the selected filter.';
    if (!detail.inRadius) return 'Selected aircraft is outside the display radius. Zoom to forecast to see its paths.';
    if (detail.ground) return 'Six-second surface motion forecast.';
    if (detail.endpoints.length === 2) return Math.round(Cesium.Cartesian3.distance(...detail.endpoints)) + ' m between endpoints at +6 s.';
    return models[1].input.checked && models[0].input.checked
      ? 'Showing constant velocity. Turn-aware needs more recent reports.' : 'Showing one filter.';
  }

  function render() {
    clearTimeout(pendingRender);
    pendingRender = undefined;
    layer.entities.suspendEvents();
    try {
      const message = renderPaths();
      if (status.textContent !== message) status.textContent = message;
    } finally {
      layer.entities.resumeEvents();
      viewer.scene.requestRender();
    }
  }

  function scheduleRender() {
    if (!pendingRender) pendingRender = setTimeout(render, 80);
  }

  // Coalesce feed updates while the worker is busy. Panning only redraws the
  // cached paths and never schedules a Kalman fit.
  function scheduleWork() {
    if (workTimer || inFlight || !dirty || workerFailed) return;
    workTimer = setTimeout(() => {
      workTimer = undefined;
      dirty = false;
      const eligible = [...histories.values()].filter(entry => canForecast(entry, nowMs));
      if (!eligible.length) return;
      inFlight = { eligible, time: nowMs };
      worker.postMessage({ nowMs, tracks: eligible.map(({ aircraft, positions, velocities, intents, verticalReports }) =>
        ({ aircraft, positions, velocities, intents, verticalReports })) });
    }, 400);
  }

  worker.onmessage = ({ data }) => {
    const { eligible, time } = inFlight;
    inFlight = undefined;
    eligible.forEach((entry, index) => {
      if (histories.get(entry.aircraft.hex) === entry && time <= nowMs) Object.assign(entry, data[index]);
    });
    scheduleRender();
    scheduleWork();
  };
  worker.onerror = () => {
    workerFailed = true;
    for (const entry of histories.values()) delete entry.forecasts;
    scheduleRender();
  };

  function update(tracks, isVisible = () => true, classify = a => a.emitterClass) {
    visible = isVisible;
    const located = tracks.filter(a => a.eventNs && Number.isFinite(a.lat) && Number.isFinite(a.lon) &&
      (a.on_ground || Number.isFinite(a.altitude)));
    const current = new Map(located.map((a) => [a.hex, { ...a, timestamp: Number(BigInt(a.eventNs) / 1_000_000n) }]));
    for (const hex of histories.keys()) {
      if (!current.has(hex)) {
        histories.delete(hex);
        dirty = true;
      }
    }
    nowMs = Array.from(current.values()).reduce((latest, a) => Math.max(latest, a.timestamp), 0);
    for (const [hex, a] of current) {
      let entry = histories.get(hex);
      if (!entry || a.timestamp !== entry.aircraft.timestamp || a.eventMask !== entry.aircraft.eventMask ||
          a.lat !== entry.aircraft.lat || a.lon !== entry.aircraft.lon || a.altitude !== entry.aircraft.altitude ||
          a.gs !== entry.aircraft.gs || a.track !== entry.aircraft.track) dirty = true;
      if (!entry || a.timestamp < entry.aircraft.timestamp || a.on_ground !== entry.aircraft.on_ground) {
        entry = { aircraft: a, positions: [], velocities: [], intents: [], verticalReports: [] };
        dirty = true;
        histories.set(hex, entry);
      }
      entry.aircraft = { ...a, speed: a.gs, dynamicsClass: classify(a) };
      const { timestamp, lat, lon, altitude, track, eventMask } = a;
      const cutoff = nowMs - historyMs;
      const { altitudeReference, adsb_version, nac_p, nic, sil, nuc_p } = a;
      if (!a.on_ground || a.surfacePosition) {
        addObservation(entry.positions, { timestamp, lat, lon, altitude, altitudeReference, adsb_version, nac_p, nic, sil, nuc_p },
          ['lat', 'lon'], eventMask & positionReportMask, cutoff);
      }
      const observed = a.observation?.motion;
      const wind = windEstimate(a, nowMs);
      if (wind) entry.wind = { ...wind, timestamp: Math.min(observed.timestamp, a.observation.air.timestamp) };
      const bridged = windVelocity(a, entry.wind, nowMs);
      if (bridged) {
        Object.assign(entry.aircraft, { speed: bridged.speed, gs: bridged.speed, track: bridged.track });
        addObservation(entry.velocities, bridged, ['speed', 'track'], true, cutoff);
      } else if (observed?.hasGS && !a.on_ground) {
        addObservation(entry.velocities, { timestamp: observed.timestamp, speed: observed.gs, track: observed.track,
          nacv: observed.nacv, adsb_version }, ['speed', 'track'], true, cutoff);
      } else if (Number.isFinite(a.gs) && ((a.gs > 0 && Number.isFinite(track)) || (a.on_ground && a.gs === 0))) {
        addObservation(entry.velocities, { timestamp, speed: a.gs, track: track ?? 0, adsb_version },
          ['speed', 'track'], eventMask & 12, cutoff);
      }
      for (const r of [a.observation?.motion, a.observation?.air].filter(Boolean).sort((x, y) => x.timestamp - y.timestamp)) {
        if (r.hasDiff || r.hasRate) addObservation(entry.verticalReports, r, ['vr', 'diffFt'], true, cutoff);
      }
      const intent = a.observation?.intent;
      if (intent) addObservation(entry.intents, intent, ['heading', 'altFt', 'valid'], true, cutoff);
    }
    const sorted = located.filter(visible).sort((a, b) => a.label.localeCompare(b.label) || a.hex.localeCompare(b.hex));
    const key = JSON.stringify(sorted.map(({ hex, label }) => [hex, label]));
    if (key !== options) {
      const selected = select.value;
      select.length = 2;
      for (const { hex, label } of sorted) select.add(new Option(`${label} · ${hex}`, hex));
      select.value = selected === 'sample' || sorted.some(a => a.hex === selected) ? selected : '';
      options = key;
    }
    scheduleWork();
    if (select.value !== 'sample') scheduleRender();
  }

  const lastView = new Cesium.Matrix4();
  viewer.scene.preRender.addEventListener(() => {
    const view = viewer.camera.viewMatrix;
    if (!Cesium.Matrix4.equals(view, lastView)) {
      Cesium.Matrix4.clone(view, lastView);
      scheduleRender();
    }
  });
  viewer.camera.moveEnd.addEventListener(scheduleRender);
  window.addEventListener('resize', scheduleRender);
  select.addEventListener('change', render);
  for (const { input } of models) input.addEventListener('change', render);
  focus.addEventListener('click', () => {
    const viewport = viewer.canvas.getBoundingClientRect();
    const covered = Cesium.Math.clamp((viewport.right - controls.getBoundingClientRect().left) / viewport.width, 0, 0.75);
    const frustum = viewer.camera.frustum;
    const halfWidth = Math.tan(frustum.fovy / 2) * frustum.aspectRatio;
    const range = Math.max(950, 3.5 * focusSphere.radius, focusSphere.radius / (halfWidth * (1 - covered) * 0.8));
    const frame = Cesium.Transforms.eastNorthUpToFixedFrame(focusSphere.center);
    const center = Cesium.Matrix4.multiplyByPoint(frame,
      new Cesium.Cartesian3(range * halfWidth * covered, 0, 0), new Cesium.Cartesian3());
    viewer.camera.flyToBoundingSphere(new Cesium.BoundingSphere(center, focusSphere.radius), {
      duration: 1.25,
      offset: new Cesium.HeadingPitchRange(0, Cesium.Math.toRadians(-65), range),
    });
  });
  return { update };
}
