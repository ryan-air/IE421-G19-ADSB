import {loadRecording, recordings} from './recordings.mjs';

import {parseMeasurements, describeReply, windowSnr, windowStats, describeWindow, describeSite, drawPaths} from './replay-rf.mjs';

const radioHz = 12_000_000;

export function passAtTime(pass, seconds) {
  const row = pass.trials.find(trial => trial.start <= seconds && seconds < trial.end);
  const fixes = pass.fixes.filter(fix => fix[0] <= seconds);
  const received = pass.trials.flatMap(trial => [...(trial.additions || []), ...(trial.weighted?.added || [])])
    .sort((a,b) => a.tick - b.tick)
    .filter(event => event.tick / radioHz <= seconds);
  const last = received.at(-1);
  const windowNew = row ? received.filter(event => event.tick >= row.start * radioHz).length : 0;
  const restored = pass.trials.flatMap(trial => trial.weighted?.restored || [])
    .filter(event => event.tick / radioHz <= seconds);
  return {row, fixes, last, total: received.length, windowNew, restored};
}

export function steeringLabel(row, seconds) {
  if (row.status !== 'scored') return 'Insufficient phase calibration';
  if (!row.phaseFits) return 'Fixed RX2 phase ' + row.rx2AppliedDeg + '°';
  const fit = row.phaseFits[Math.floor(seconds - row.start)];
  const angle = -(fit.phaseRad + fit.rateRadPerSec * (seconds - fit.second));
  const degrees = Math.round(Math.atan2(Math.sin(angle), Math.cos(angle)) * 180 / Math.PI);
  const source = fit.method === 'payload-pilots' ? ' · decoded-payload reference' :
    fit.method === 'union-validated' ? ' · validated prior fit' : '';
  return 'Phase tracking · RX2 ' + degrees + '° · updated each second' + source;
}

export function bindPassReplay(viewer, matchesTrack = () => true) {
  const el = name => document.getElementById('beam-replay-' + name);
  const panel = el('panel'), toggle = el('toggle'), details = el('details'), tracks = el('track');
  let report, measurements, rfError, entity, rayEvent, rays = [], seconds = 0, generation = 0;
  let selectedAircraft;
  const position = ([,lat,lon,feet]) => Cesium.Cartesian3.fromDegrees(lon, lat, feet * .3048);

  // A type change must also hide the measured track while playback is paused.
  let recentFix = false;
  function updateVisibility() {
    if (!entity) return;
    const visible = matchesTrack(tracks.value);
    entity.show = visible && recentFix;
    for (const ray of rays) ray.show = visible;
    if (!entity.show && viewer.selectedEntity === entity) viewer.selectedEntity = undefined;
    if (!entity.show && viewer.trackedEntity === entity) viewer.trackedEntity = undefined;
  }

  function removeEntity() {
    for (const ray of rays) viewer.entities.remove(ray);
    rays = [];
    rayEvent = undefined;
    if (entity) viewer.entities.remove(entity);
    entity = undefined;
  }

  function draw() {
    details.hidden = !toggle.checked;
    if (!report || !toggle.checked) {
      removeEntity();
      viewer.scene.requestRender();
      return;
    }
    const pass = report.tracks[tracks.value];
    el('measured').hidden = !pass;
    el('missing').hidden = Boolean(pass);
    if (!pass) {
      el('missing').textContent = 'No measured replies for ' + tracks.value + ' in this pass.';
      removeEntity();
      viewer.scene.requestRender();
      return;
    }
    const {row, fixes, last, total, windowNew, restored} = passAtTime(pass, seconds);
    const scored = row?.status === 'scored';
    const outside = seconds < pass.trials[0].start ? 'Collecting phase references' :
      seconds >= pass.trials.at(-1).end ? 'Scoring interval finished' : 'Between measured windows';
    el('window').textContent = row ? row.start + '–' + row.end + ' s · ' + steeringLabel(row, seconds) : outside;
    el('counts').textContent = row ? 'Full window: RX1 ' + row.rx1 + ' · RX2 ' + row.rx2 +
      ' · either ' + row.union + ' · magnitude ' + row.magnitude + ' · beam ' + (scored ? row.beam : '—') +
      (scored ? ' · missed from either RX ' + row.missedByBeam : '') : '';
    if (row?.weighted) {
      el('counts').textContent += ' (equal weighting) · weighted beams ' + row.weighted.count +
        ' · missed from either RX after weighting ' + row.weighted.missed;
    }
    el('extra').textContent = total + ' additional ' + (total === 1 ? 'reply' : 'replies') + ' so far' +
      (last ? ' · latest at ' + (last.tick / radioHz).toFixed(2) + ' s' : '');
    if (report.weightedAmplitudeRatios) {
      const latest = restored.at(-1);
      el('extra').textContent += ' · weighting recovered ' + restored.length + (restored.length === 1 ? ' receiver reply' : ' receiver replies') +
        (latest ? ' · last at ' + (latest.tick / radioHz).toFixed(2) + ' s' : '');
    }
    const events = measurements?.tracks.get(tracks.value) || [];
    const event = events.findLast(e => e.tick / radioHz <= seconds);
    const recent = events.filter(e => e.tick / radioHz > seconds - 6 && e.tick / radioHz <= seconds);
    el('live-stats').textContent = measurements ? 'Last 6 seconds · ' + recent.length + ' replies\n' +
      describeWindow(windowStats(recent, {start:-Infinity, end:Infinity}, measurements.centerHz)) : '';
    el('snr').textContent = rfError || (row && measurements ? windowSnr(events, row) : '');
    el('reply').textContent = event ? describeReply(event, measurements.centerHz) : 'Waiting for a measured reply.';
    const recentRecovery = restored.at(-1);
    if (last?.matlabPaths && (!event || last.tick > event.tick)) {
      el('reply').textContent = last.payload + ' · additional weighted decode · RX1:RX2 ' + last.paths.join(', ');
    } else if (event && recentRecovery?.tick === event.tick && recentRecovery.payload === event.payload) {
      el('reply').textContent += ' · recovered by RX1:RX2 ' + recentRecovery.paths.join(', ');
    }
    el('stats').textContent = row && measurements ?
      describeWindow(windowStats(events, row, measurements.centerHz)) : '';
    const site = describeSite(report.site, measurements?.calibration, tracks.value, pass, event);
    el('site').textContent = site.text;
    if (rayEvent !== event) {
      for (const ray of rays) viewer.entities.remove(ray);
      rays = drawPaths(viewer, report.site, site.path);
      rayEvent = event;
    }
    if (!entity) {
      entity = viewer.entities.add({
        id: 'rf-track-' + tracks.value, name: pass.callsign + ' · measured RX1/RX2 replay',
        point: {pixelSize: 13, outlineColor: Cesium.Color.BLACK, outlineWidth: 2,
          disableDepthTestDistance: Number.POSITIVE_INFINITY},
        label: {font: '14px sans-serif', showBackground: true, pixelOffset: new Cesium.Cartesian2(0, -25),
          disableDepthTestDistance: Number.POSITIVE_INFINITY},
        polyline: {width: 3, material: Cesium.Color.AQUAMARINE}
      });
    }
    const fix = fixes.at(-1);
    recentFix = Boolean(fix && seconds - fix[0] <= 15);
    updateVisibility();
    if (recentFix) {
      entity.position = position(fix);
      entity.polyline.positions = fixes.map(position);
      entity.point.color = !scored ? Cesium.Color.LIGHTGRAY :
        windowNew ? Cesium.Color.LIMEGREEN : Cesium.Color.DEEPSKYBLUE;
      entity.label.text = pass.callsign + (scored ? ' · +' + windowNew + ' this window' : ' · ' + (row ? 'insufficient calibration' : outside));
    }
    viewer.scene.requestRender();
  }

  function locate() {
    if (!report?.tracks[tracks.value] || !toggle.checked) return;
    const points = report.tracks[tracks.value].fixes.map(position);
    if (!points.length) return;
    const sphere = Cesium.BoundingSphere.fromPoints(points);
    viewer.camera.flyToBoundingSphere(sphere, {duration: .5,
      offset: new Cesium.HeadingPitchRange(0, -Math.PI / 2, Math.max(7000, 4 * sphere.radius))});
  }

  window.addEventListener('beam-replay-source', async ({detail: {beamPass, enableBeam}}) => {
    const current = ++generation;
    removeEntity();
    report = measurements = selectedAircraft = undefined;
    viewer.scene.requestRender();
    rfError = '';
    panel.hidden = true;
    tracks.replaceChildren();
    seconds = beamPass?.firstSampleSeconds || 0;
    if (!beamPass) return;
    try {
      const data = await loadRecording(beamPass.recording);
      if (generation !== current) return;
      let evidence;
      try {
        const file = recordings.find(item => item.id === beamPass.recording).file.replace('.json', '-rf.jsonl');
        const response = await fetch(new URL(file, import.meta.url));
        if (!response.ok) throw Error('Could not load per-reply measurements.');
        evidence = parseMeasurements(await response.text(), data);
      } catch (error) {
        if (generation !== current) return;
        rfError = 'RF measurements unavailable. ' + error.message;
      }
      if (generation !== current) return;
      measurements = evidence;
      report = data;
      for (const [key, pass] of Object.entries(data.tracks)) {
        tracks.add(new Option(pass.callsign || key, key));
      }
      // Show the pass with the most calibrated windows on first open.
      const eligible = pass => pass.trials.filter(row => row.status === 'scored').length;
      tracks.value = Object.keys(data.tracks).sort((a,b) => eligible(data.tracks[b]) - eligible(data.tracks[a]))[0];
      panel.hidden = false;
      toggle.checked = Boolean(enableBeam);
      if (selectedAircraft) followAircraft(selectedAircraft);
      else { draw(); locate(); }
    } catch (error) {
      if (current !== generation) return;
      const output = document.getElementById('beam-demo-error');
      output.textContent = 'Beamforming evidence unavailable. ' + error.message;
      output.hidden = false;
    }
  });
  window.addEventListener('beam-replay-time', ({detail}) => {
    seconds = detail;
    if (report && toggle.checked) draw();
  });
  function followAircraft(key) {
    if (tracks.value !== key) removeEntity();
    tracks.querySelector('[data-missing]')?.remove();
    if (!Object.hasOwn(report.tracks, key)) {
      const missing = new Option(key, key);
      missing.dataset.missing = 'true';
      tracks.add(missing);
    }
    tracks.value = key;
    toggle.checked = true;
    draw();
  }
  window.addEventListener('beam-map-aircraft', ({detail}) => {
    selectedAircraft = detail;
    if (detail && report) followAircraft(detail);
  });
  toggle.onchange = () => { draw(); locate(); };
  tracks.onchange = () => { removeEntity(); draw(); locate(); };
  el('locate').onclick = locate;
  return updateVisibility;
}
