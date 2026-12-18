// Group 05 owns its live track entities. Keep this historical overlay distinct.
function bindRecordedBeamMap(viewer) {
  let generation = 0;
  const panel = document.getElementById('beamforming-panel');
  const frame = panel.querySelector('iframe');
  const clear = document.getElementById('beamforming-clear');
  const demo = document.getElementById('beam-replay-demo');
  if (demo) import('./beamforming/pass-replay.mjs').then(({bindPassReplay}) => {
    bindPassReplay(viewer);
    demo.disabled = false;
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
}
