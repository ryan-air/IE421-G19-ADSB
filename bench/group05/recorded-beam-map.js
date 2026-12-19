// Group 05 owns its live track entities. Keep this historical overlay distinct.
function bindRecordedBeamMap(viewer, matchesTrack) {
  const helicopter = document.getElementById('helicopter-open');
  if (helicopter) import('./beamforming/helicopter-map.mjs').then(({bindHelicopterMap}) => {
    bindHelicopterMap(viewer, helicopter);
  }).catch(error => {
    helicopter.textContent = 'Helicopter demo unavailable';
    helicopter.title = error.message;
  });
  let generation = 0;
  const indicator = viewer.selectionIndicator.viewModel;
  const project = indicator.computeScreenSpacePosition;
  const scratch = new Cesium.Cartesian3();
  let aircraftAnchor;
  // Cesium's default center includes the velocity line. Project the same position
  // used to draw the aircraft on this tick, even if its cone was picked.
  indicator.computeScreenSpacePosition = (boundsCenter, result) => {
    const position = aircraftAnchor?.position?.getValue(viewer.clock.currentTime, scratch);
    return project(position ?? boundsCenter, result);
  };
  viewer.selectedEntityChanged.addEventListener(entity => {
    const match = /^(?:rf-track-)?([0-9a-f]{6,8})(?:_cone)?$/i.exec(entity?.id || '');
    aircraftAnchor = entity?.model || match ? entity : undefined;
    if (entity?.id.endsWith('_cone')) aircraftAnchor = viewer.entities.getById(entity.id.slice(0, -5));
    window.dispatchEvent(new CustomEvent('beam-map-aircraft', {detail: match?.[1].toUpperCase() || null}));
  });
  const panel = document.getElementById('beamforming-panel');
  const frame = panel.querySelector('iframe');
  const clear = document.getElementById('beamforming-clear');
  const demo = document.getElementById('beam-replay-demo');
  let updatePassVisibility;
  if (demo) import('./beamforming/pass-replay.mjs').then(({bindPassReplay}) => {
    updatePassVisibility = bindPassReplay(viewer, matchesTrack);
    demo.disabled = false;
    window.dispatchEvent(new Event('beam-replay-ready'));
  }).catch(error => {
    const status = document.getElementById('beam-demo-error');
    status.textContent = 'Beamforming replay unavailable. ' + error.message;
    status.hidden = false;
  });
  let entity, selectedPass;
  window.addEventListener('beam-replay-source', () => clear.onclick());
  clear.onclick = () => {
    generation++;
    if (entity) viewer.entities.remove(entity);
    entity = selectedPass = undefined;
    clear.hidden = true;
  };

  window.addEventListener('message', async event => {
    if (event.origin !== location.origin || event.source !== frame.contentWindow ||
        event.data?.type !== 'beamforming-map-pass') return;
    const request = ++generation;
    const {loadRecording, originalRecording, recordings} = await import('./beamforming/recordings.mjs');
    const recording = event.data.recording || originalRecording;
    const source = recordings.find(item => item.id === recording);
    if (!source || request !== generation) return;
    const report = await loadRecording(recording);
    if (request !== generation) return;
    const key = event.data.track;
    if (!Object.hasOwn(report.tracks, key)) return;
    const pass = report.tracks[key];
    const points = pass.fixes.map(([,lat,lon,ft]) => Cesium.Cartesian3.fromDegrees(lon,lat,ft*.3048));
    if (!points.length) return;
    clear.onclick();
    const label = (pass.callsign || key) + ' · ' + source.label;
    selectedPass = new URLSearchParams({recording, track:key});
    entity = viewer.entities.add({
      id: 'beam-pass-' + recording + '-' + key, name: label, position: points[points.length-1],
      label: {text:label, font:'15px sans-serif', pixelOffset:new Cesium.Cartesian2(0,-20),
        showBackground:true, disableDepthTestDistance:Number.POSITIVE_INFINITY},
      point:{pixelSize:9, color:Cesium.Color.AQUAMARINE},
      polyline:{positions:points, width:4, material:Cesium.Color.AQUAMARINE}
    });
    viewer.selectedEntity = entity;
    clear.hidden = false;
    panel.close();
    const sphere = Cesium.BoundingSphere.fromPoints(points);
    viewer.camera.flyToBoundingSphere(sphere, {duration:.5,
      offset:new Cesium.HeadingPitchRange(0,-Math.PI/2,Math.max(7000,4*sphere.radius))});
  });
  document.getElementById('beamforming-open').addEventListener('click', () => {
    if (entity && viewer.selectedEntity === entity) {
      const src = 'beamforming/recorded.html?' + selectedPass;
      frame.src = src;
    }
  });
  return () => updatePassVisibility?.();
}
