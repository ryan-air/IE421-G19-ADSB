import { radiusM, sixSecondForecasts } from './gateway/six_second_forecast.mjs';
import { canFitTurnTrack } from './gateway/turn_forecast.mjs';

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

function canForecast({ aircraft, positions }, nowMs) {
  const latest = positions.at(-1);
  return latest && nowMs - latest.timestamp <= positionTimeoutMs &&
    (positions.length >= 2 || (Number.isFinite(aircraft.gs) && aircraft.gs > 0 && Number.isFinite(aircraft.track)));
}

// Hold the current aircraft while it supports the requested models.
export function automaticTrack(histories, currentHex, nowMs, preferTurn) {
  const current = histories.get(currentHex);
  let fallback;
  if (current && canForecast(current, nowMs)) {
    if (!preferTurn || canFitTurnTrack(current.positions, current.velocities, nowMs)) return currentHex;
    fallback = currentHex;
  }
  for (const [hex, entry] of histories) {
    if (hex === currentHex || !canForecast(entry, nowMs)) continue;
    if (!preferTurn || canFitTurnTrack(entry.positions, entry.velocities, nowMs)) return hex;
    fallback ??= hex;
  }
  return fallback;
}

export function setupGroup05Kalman(viewer) {
  const controls = document.getElementById('controlPanel');
  controls.insertAdjacentHTML('afterbegin', `
    <details class="kalman-comparison">
      <summary>Kalman forecasts</summary>
      <p class="kalman-caption">6-second paths · nominal 95% endpoint radii</p>
      <label><input type="checkbox" id="kalman-constant" checked> <span class="kalman-line constant"></span> Constant velocity</label>
      <label><input type="checkbox" id="kalman-turn" checked> <span class="kalman-line turn"></span> Turn-aware (IMM)</label>
      <label for="kalman-aircraft">Track</label>
      <select id="kalman-aircraft"><option value="">Automatic</option><option value="sample">Sample turn (simulated)</option></select>
      <button type="button" id="kalman-focus" disabled>Zoom to forecast</button>
      <p id="kalman-status" role="status"></p>
      <p id="kalman-probability" hidden></p>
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
  const constantColor = Cesium.Color.fromCssColorString('#73ddff');
  const turnColor = Cesium.Color.fromCssColorString('#e9a1fc');
  const models = [
    { label: 'Constant velocity', input: document.getElementById('kalman-constant'), color: constantColor, material: constantColor, width: 5 },
    { label: 'Turn-aware', input: document.getElementById('kalman-turn'), color: turnColor,
      material: new Cesium.PolylineDashMaterialProperty({ color: turnColor, dashLength: 14 }), width: 3 },
  ];
  const layer = new Cesium.CustomDataSource('Kalman forecasts');
  viewer.dataSources.add(layer);
  const histories = new Map();
  const sample = sampleTurn();
  let nowMs = 0;
  let autoHex;
  let options = '';
  let focusSphere;
  let pendingRender;

  function draw(points, model) {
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
    const line = { material: model.material, arcType: Cesium.ArcType.NONE };
    layer.entities.add({
      position: endpoint,
      point: { pixelSize: 7, color: model.color, outlineColor: Cesium.Color.BLACK, outlineWidth: 1 },
      polyline: { ...line, positions, width: model.width },
    });
    layer.entities.add({ polyline: { ...line, positions: ring, width: 2 } });
    return { endpoint, bounds: positions.concat(ring) };
  }

  function renderPaths() {
    layer.entities.removeAll();
    focus.disabled = true;
    focusSphere = undefined;
    probability.hidden = true;
    probability.textContent = '';
    if (!select.value) {
      autoHex = automaticTrack(histories, autoHex, nowMs, models[1].input.checked);
      select.options[0].text = autoHex ? 'Automatic · ' + histories.get(autoHex).aircraft.label : 'Automatic';
    }
    const simulated = select.value === 'sample';
    const entry = simulated ? sample : histories.get(select.value || autoHex);
    const time = simulated ? sample.aircraft.timestamp : nowMs;
    if (models.every(({ input }) => !input.checked)) return 'Choose a filter to draw its path.';
    if (!entry && !histories.size) {
      return 'Waiting for airborne positions. Check the live feed, start a replay, or check the aircraft type filter.';
    }
    if (!entry || (!simulated && !canForecast(entry, nowMs))) {
      return 'Waiting for two recent positions, or a position with ground speed and track.';
    }
    const endpoints = [];
    const bounds = [];
    const forecasts = sixSecondForecasts(entry, time);
    const estimates = [];
    let courseChange;
    for (const [index, model] of models.entries()) {
      const path = forecasts[index];
      if (!model.input.checked || !path?.every(({ lat, lon, altitude, radius }) =>
        [lat, lon, altitude, radius].every(Number.isFinite) && radius > 0)) continue;
      const forecast = draw(path, model);
      const estimate = path.at(-1).horizontalContainment;
      if (estimate) {
        courseChange = estimate.cohort;
        estimates.push(model.label + ' ' + (estimate.probability * 100).toFixed(1) +
          '% (' + estimate.hits + '/' + estimate.trials + ')');
      }
      endpoints.push(forecast.endpoint);
      bounds.push(...forecast.bounds);
    }
    if (bounds.length) {
      probability.textContent = estimates.length
        ? 'Estimated chance within ' + radiusM + ' m horizontally at +6 s (' + courseChange +
          ' recent course change). ' + estimates.join(' · ') + ' in replay.'
        : 'Six-second probability unavailable for this track history.';
      probability.hidden = false;
      focusSphere = Cesium.BoundingSphere.fromPoints(bounds);
      focus.disabled = false;
    }
    if (endpoints.length === 2) {
      return `${Math.round(Cesium.Cartesian3.distance(...endpoints))} m between endpoints at +6 s.`;
    }
    if (models[1].input.checked && !forecasts[1]) {
      return (endpoints.length ? 'Showing constant velocity. ' : '') +
        'Turn-aware needs more recent position and velocity reports.';
    }
    return endpoints.length ? 'Showing one filter.' : 'Waiting for usable track measurements.';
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

  function update(tracks) {
    const airborne = tracks.filter(a => !a.on_ground && a.eventNs &&
      [a.lat, a.lon, a.altitude].every(Number.isFinite));
    const current = new Map(airborne.map((a) => [a.hex, { ...a, timestamp: Number(BigInt(a.eventNs) / 1_000_000n) }]));
    for (const hex of histories.keys()) if (!current.has(hex)) histories.delete(hex);
    nowMs = Array.from(current.values()).reduce((latest, a) => Math.max(latest, a.timestamp), 0);
    for (const [hex, a] of current) {
      let entry = histories.get(hex);
      if (!entry || a.timestamp < entry.aircraft.timestamp) {
        entry = { aircraft: a, positions: [], velocities: [] };
        histories.set(hex, entry);
      }
      entry.aircraft = { ...a, speed: a.gs };
      const { timestamp, lat, lon, altitude, track, eventMask } = a;
      const cutoff = nowMs - historyMs;
      addObservation(entry.positions, { timestamp, lat, lon, altitude }, ['lat', 'lon'], eventMask & positionReportMask, cutoff);
      if (Number.isFinite(a.gs) && a.gs > 0 && Number.isFinite(track)) {
        addObservation(entry.velocities, { timestamp, speed: a.gs, track }, ['speed', 'track'], eventMask & 12, cutoff);
      }
    }
    const sorted = airborne.sort((a, b) => a.label.localeCompare(b.label) || a.hex.localeCompare(b.hex));
    const key = JSON.stringify(sorted.map(({ hex, label }) => [hex, label]));
    if (key !== options) {
      const selected = select.value;
      select.length = 2;
      for (const { hex, label } of sorted) select.add(new Option(`${label} · ${hex}`, hex));
      select.value = selected === 'sample' || current.has(selected) ? selected : '';
      options = key;
    }
    if (select.value !== 'sample' && !pendingRender) pendingRender = setTimeout(render, 400);
  }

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
