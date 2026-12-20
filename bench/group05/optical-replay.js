/* Reads the managed replay clock. Owns only optics entities and controls. */
(function () {
  function opticalFrame(sidecar, ms) {
    const {frames, holdMs} = sidecar;
    let low = 0;
    let high = frames.length;
    while (low < high) {
      const middle = Math.floor((low + high) / 2);
      if (frames[middle].ms <= ms) low = middle + 1;
      else high = middle;
    }
    const frame = frames[low - 1];
    return frame && ms - frame.ms < holdMs ? frame : undefined;
  }

  function bindOpticalReplay(viewer) {
    const mode = new URLSearchParams(location.search).get('optical');
    if (!['demo', '1'].includes(mode)) return;
    const synthetic = mode === 'demo';
    const tag = synthetic ? 'Synthetic optical demo' : 'Optical replay';
    const panel = document.createElement('div');
    const toggle = document.createElement('button');
    const zoom = document.createElement('button');
    const status = document.createElement('div');
    status.setAttribute('role', 'status');
    toggle.textContent = 'Hide optics';
    zoom.textContent = 'View optical camera';
    zoom.hidden = true;
    panel.append(toggle, zoom, status);
    document.getElementById('group05-tools').append(panel);
    const colors = {matched: Cesium.Color.LIME, unmatched: Cesium.Color.ORANGE,
      ambiguous: Cesium.Color.MAGENTA};
    let data, clock, frame, camera, shown = true;
    const marks = [];
    function clearMarks() {
      for (const mark of marks) viewer.entities.remove(mark);
      marks.length = 0;
    }
    function clear() {
      clearMarks();
      if (camera) viewer.entities.remove(camera);
      camera = frame = undefined;
      zoom.hidden = true;
    }
    function draw() {
      if (!shown || !data || !clock || data.recording !== clock.recording) {
        clear();
        status.textContent = tag + (shown ? ' · awaiting matching replay' : ' · hidden');
        return;
      }
      const origin = Cesium.Cartesian3.fromArray(data.cameraEcefM);
      if (!camera) {
        camera = viewer.entities.add({name:tag + ' camera', position:origin,
          point:{color:Cesium.Color.CYAN, pixelSize:11},
          label:{text:tag + ' camera', font:'14px sans-serif',
            pixelOffset:new Cesium.Cartesian2(0, -20)}});
        zoom.hidden = false;
      }
      const nextFrame = opticalFrame(data, clock.ms);
      if (frame === nextFrame && status.textContent.startsWith(tag + ' · ray drawing')) return;
      frame = nextFrame;
      clearMarks();
      status.textContent = tag + ' · ray drawing length ' + (data.drawLengthM / 1000) + ' km' +
        (frame ? '' : ' · no observation at this time');
      for (const observation of frame?.observations || []) {
        const {track, label, direction, status:association, confidence, adsb} = observation;
        const color = colors[association] || Cesium.Color.WHITE;
        const name = [track, label, association,
          ...(Number.isFinite(confidence) ? [confidence.toFixed(2)] : []),
          ...(adsb ? [adsb.icao, adsb.residualPx.toFixed(1) + ' px residual'] : [])].join(' · ');
        const endpoint = Cesium.Cartesian3.add(origin, Cesium.Cartesian3.multiplyByScalar(
          Cesium.Cartesian3.fromArray(direction), data.drawLengthM, new Cesium.Cartesian3()
        ), new Cesium.Cartesian3());
        marks.push(viewer.entities.add({name, position:endpoint,
          label:{text:name, font:'13px sans-serif', fillColor:color,
            outlineColor:Cesium.Color.BLACK, outlineWidth:3, style:Cesium.LabelStyle.FILL_AND_OUTLINE},
          polyline:{positions:[origin, endpoint], width:3, material:color,
            arcType:Cesium.ArcType.NONE}}));
        if (adsb) {
          const position = Cesium.Cartesian3.fromDegrees(adsb.lon, adsb.lat, adsb.heightM);
          marks.push(viewer.entities.add({name:tag + ' ADS-B ' + adsb.icao, position,
            point:{pixelSize:9, color, outlineColor:Cesium.Color.BLACK, outlineWidth:2},
            label:{text:(synthetic ? 'Synthetic ADS-B ' : 'ADS-B ') + adsb.icao, font:'13px sans-serif',
              pixelOffset:new Cesium.Cartesian2(0, -16)}}));
        }
      }
    }
    toggle.onclick = () => {
      shown = !shown;
      toggle.textContent = shown ? 'Hide optics' : 'Show optics';
      draw();
    };
    zoom.onclick = () => {
      if (camera) viewer.camera.flyToBoundingSphere(
        new Cesium.BoundingSphere(Cesium.Cartesian3.fromArray(data.cameraEcefM), data.drawLengthM),
        {duration:0.5});
    };
    window.addEventListener('group05-optical-clock', ({detail}) => {
      clock = detail;
      if (data) draw();
    });
    status.textContent = 'Loading ' + tag.toLowerCase();
    fetch(synthetic ? '/optical-demo.json' : '/optical-sidecar.json')
      .then(response => {
        if (!response.ok) throw new Error('sidecar unavailable');
        return response.json();
      })
      .then(sidecar => {
        if (sidecar.version !== 1 || sidecar.synthetic !== synthetic || !Array.isArray(sidecar.frames)) {
          throw new Error('sidecar version or provenance does not match this mode');
        }
        data = sidecar;
        draw();
      })
      .catch(error => {
        status.textContent = tag + ' · ' + error.message;
      });
  }

  if (typeof window !== 'undefined') window.bindOpticalReplay = bindOpticalReplay;
  if (typeof module !== 'undefined') module.exports = {opticalFrame, bindOpticalReplay};
})();
