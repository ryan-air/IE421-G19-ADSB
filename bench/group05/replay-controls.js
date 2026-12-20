(function () {
  const panel = document.getElementById('group05-iq-panel');
  const frame = panel.querySelector('iframe');
  const importPanel = document.getElementById('group05-import-panel');
  const importFrame = importPanel.querySelector('iframe');
  const origin = new URL(frame.dataset.src).origin;
  const stop = document.getElementById('group05-stop-replay');
  const api = '/api/workbench/replay';
  const headers = {'X-IQ-Workbench': '1'};
  const linkedRun = new URLSearchParams(location.search).get('run');
  const hasLinkedRun = /^[a-f0-9]{16}$/.test(linkedRun || '');
  const linkedPlay = document.getElementById('group05-play-linked-run');
  const playback = document.getElementById('group05-playback');
  const toggle = document.getElementById('group05-replay-toggle');
  const speed = document.getElementById('group05-replay-speed');
  const loop = document.getElementById('group05-replay-loop');
  const progress = document.getElementById('group05-replay-progress');
  const time = document.getElementById('group05-replay-time');
  const demo = document.getElementById('beam-replay-demo');
  const demoError = document.getElementById('beam-demo-error');
  const rf = document.getElementById('import-rf');
  const rfFrame = rf.querySelector('iframe');
  const mapStatus = document.getElementById('import-map-status');
  let rfRun, aircraft, iqSeconds;
  let beamSource;
  function announceBeamSource() {
    if (beamSource) window.dispatchEvent(new CustomEvent('beam-replay-source', {detail:beamSource}));
  }
  // The user can start playback while Cesium is still loading the pass viewer.
  window.addEventListener('beam-replay-ready', announceBeamSource);
  function sendPlayback() {
    if (rfRun) rfFrame.contentWindow.postMessage({type:'group05-rf-playback', run:rfRun,
      aircraft, seconds:iqSeconds}, origin);
  }
  rfFrame.addEventListener('load', sendPlayback);
  window.addEventListener('beam-map-aircraft', ({detail}) => {
    aircraft = detail;
    if (rfRun && aircraft) rf.open = true;
    sendPlayback();
  });
  function hideRF() {
    rfRun = aircraft = iqSeconds = null;
    rf.hidden = true;
    rfFrame.removeAttribute('src');
  }
  function openRF(run) {
    rfRun = run;
    aircraft = iqSeconds = null;
    rf.open = true;
    rfFrame.src = origin + '/beam.html?view=results&run=' + run;
    mapStatus.textContent = 'Preparing map replay…';
    rf.hidden = false;
    if (panel.open) panel.close();
    if (importPanel.open) importPanel.close();
  }
  let timer;
  let pending = false;

  function clock(ms) {
    const seconds = Math.floor(ms / 1000);
    const minutes = Math.floor(seconds / 60);
    const ss = String(seconds % 60).padStart(2, '0');
    return minutes < 60 ? minutes + ':' + ss :
      Math.floor(minutes / 60) + ':' + String(minutes % 60).padStart(2, '0') + ':' + ss;
  }

  let session, anchor, seeking = false, activeRun;
  function syncClock(state) {
    Object.assign(session, state);
    speed.value = String(session.rate);
    anchor = performance.now() - (state.paused || state.ended ? 0 : Math.max(0, Date.now() - state.startedAtMs));
  }
  function draw() {
    if (!session) return;
    const {durationMs, positionMs, paused, ended, beamPass, iqStartSeconds} = session;
    const elapsed = ended ? durationMs : Math.min(durationMs, positionMs + (paused ? 0 : (performance.now() - anchor) * session.rate));
    if (!seeking) progress.value = elapsed;
    const shown = seeking ? Number(progress.value) : elapsed;
    time.textContent = clock(shown) + ' / ' + clock(durationMs);
    progress.setAttribute('aria-valuetext', time.textContent);
    toggle.textContent = ended ? 'Replay' : paused ? 'Play' : 'Pause';
    toggle.disabled = speed.disabled = progress.disabled = pending;
    if (rfRun && activeRun === rfRun && Number.isFinite(iqStartSeconds)) {
      iqSeconds = iqStartSeconds + elapsed / 1000;
      sendPlayback();
    }
    if (window.bindOpticalReplay) window.dispatchEvent(new CustomEvent('group05-optical-clock',
      {detail:beamPass ? {recording:beamPass.recording, ms:elapsed} : null}));
    if (beamPass) window.dispatchEvent(new CustomEvent('beam-replay-time',
      {detail:beamPass.firstSampleSeconds + elapsed / 1000}));
    if (ended && loop.checked && !pending && !seeking && durationMs > 0) control('seek', 0, false);
  }

  function playResult(result, enableBeam = false, run, sameRecording = false) {
    clearInterval(timer);
    session = result;
    activeRun = run;
    seeking = false;
    syncClock(result);
    if (!sameRecording) {
      beamSource = {beamPass:result.beamPass, enableBeam};
      announceBeamSource();
    }
    progress.max = result.durationMs;
    linkedPlay.hidden = true;
    playback.hidden = false;
    demo.hidden = true;
    demoError.hidden = true;
    stop.hidden = false;
    stop.textContent = 'Return to usual feed';
    window.group05Tracks.useReplay(result.websocketUrl, () => {
      if (session !== result) return;
      session.ended = true;
      draw();
    });
    timer = setInterval(draw, 200);
    draw();
  }

  async function control(action, offset, paused) {
    if (pending || !session) return;
    pending = true;
    toggle.disabled = speed.disabled = progress.disabled = stop.disabled = true;
    demoError.hidden = true;
    const params = new URLSearchParams();
    if (action === 'speed') params.set('rate', speed.value);
    if (action === 'seek') {
      params.set('ms', offset);
      params.set('paused', paused ? '1' : '0');
    }
    const query = params.size ? '?' + params : '';
    try {
      const response = await fetch(api + '/' + session.replayId + '/control/' + action + query, {method:'POST', headers});
      const state = await response.json();
      if (!response.ok) throw Error(state.error);
      if (action === 'seek') playResult(state, beamSource?.enableBeam, activeRun, true);
      else syncClock(state);
    } catch (error) {
      speed.value = String(session.rate);
      loop.checked = false;
      demoError.textContent = 'Playback control failed. ' + error.message;
      demoError.hidden = false;
    } finally {
      pending = seeking = false;
      stop.disabled = false;
      draw();
    }
  }
  speed.onchange = () => control('speed');
  toggle.onclick = () => session.ended ? control('seek', 0, false) : control(session.paused ? 'resume' : 'pause');
  progress.oninput = () => { seeking = true; draw(); };
  progress.onchange = () => control('seek', Number(progress.value), session.paused || session.ended);
  progress.onblur = () => { if (!pending) seeking = false; };

  demo.addEventListener('click', async () => {
    if (pending) return;
    pending = true;
    demo.disabled = true;
    demoError.hidden = true;
    try {
      const response = await fetch(api + '/beamforming?recording=' + encodeURIComponent(document.getElementById('beam-pass-choice').value), {method: 'POST', headers});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      hideRF();
      playResult(result, true);
    } catch (error) {
      demoError.textContent = 'Replay could not start. ' + error.message;
      demoError.hidden = false;
    } finally {
      pending = false;
      demo.disabled = false;
    }
  });

  function openImport() {
    if (!importFrame.hasAttribute('src')) importFrame.src = importFrame.dataset.src;
    importPanel.showModal();
  }
  document.getElementById('dashboard-import').onclick = openImport;
  for (const child of [frame, importFrame]) {
    child.addEventListener('load', () => {
      if (child.hasAttribute('src')) child.contentWindow.postMessage({type:'group05-replay-ready'}, origin);
    });
  }
  if (new URLSearchParams(location.search).get('import') === '1') openImport();

  function inspectFile({file, name, offset}, notify) {
    return new Promise((resolve, reject) => {
      const upload = new XMLHttpRequest();
      upload.open('POST', '/api/workbench/capture');
      upload.responseType = 'json';
      upload.setRequestHeader('X-IQ-Workbench', '1');
      upload.setRequestHeader('Content-Type', 'application/octet-stream');
      upload.setRequestHeader('X-Capture-Name', encodeURIComponent(name));
      upload.setRequestHeader('X-SigMF-Meta-Bytes', String(offset || 0));
      upload.upload.onprogress = event => {
        if (event.lengthComputable) notify('group05-capture-progress',
          'Reading local file… ' + Math.round(100 * event.loaded / event.total) + '%');
      };
      upload.upload.onload = () => notify('group05-capture-progress', 'Identifying recordings…');
      upload.onerror = () => reject(new Error('The local dashboard could not read the upload.'));
      upload.onload = () => {
        if (upload.status === 200) resolve(upload.response);
        else reject(new Error(upload.response?.error || 'Could not inspect the capture.'));
      };
      upload.send(file);
    });
  }

  async function handleRequest(data, source = frame.contentWindow) {
    const notify = (type, message) => source.postMessage({type, message}, origin);
    const {type, id, index, format, rate, kind} = data || {};
    let run = data?.run;
    if (!['group05-import-start', 'group05-replay-start', 'group05-capture-inspect'].includes(type)) return;
    if (pending) {
      notify('group05-replay-result', 'A replay request is already in progress.');
      return;
    }
    pending = true;
    stop.disabled = true;
    try {
      if (type === 'group05-capture-inspect') {
        notify('group05-capture-choices', await inspectFile(data, notify));
        return;
      }
      let path;
      const replayHeaders = {...headers};
      let mapOnly = '';
      if (format) replayHeaders['X-IQ-Format'] = format;
      if (rate) replayHeaders['X-IQ-Rate'] = String(rate);
      if (id && /^[a-f0-9-]{36}$/.test(id) && Number.isSafeInteger(index) && index >= 0) {
        path = api + '/capture/' + id + '/' + index;
        if (kind === 'iq' || kind === 'sigmf') {
          try {
            notify('group05-capture-progress', 'Preparing recording for map and RF analysis…');
            const res = await fetch('/api/workbench/capture/' + id + '/' + index + '/analysis',
              {method:'POST', headers:replayHeaders});
            const value = await res.json();
            if (!res.ok) throw Error(value.error);
            run = value.id;
          } catch (error) { mapOnly = 'RF analysis unavailable. ' + error.message; }
        }
      }
      const integrated = run && (type === 'group05-import-start' || id);
      if (typeof run === 'string' && /^[a-f0-9]{16}$/.test(run)) {
        path = api + '/run/' + run;
        if (integrated) openRF(run);
      }
      if (!path) throw Error('Choose a capture first.');
      const response = await fetch(path, {method: 'POST', headers: replayHeaders});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      playResult(result, Boolean(result.beamPass), integrated ? run : null);
      if (integrated) mapStatus.textContent = 'Playing this recording on the map.';
      else hideRF();
      if (mapOnly) { demoError.textContent = mapOnly; demoError.hidden = false; }
      notify('group05-replay-result');
      if (panel.open) panel.close();
      if (importPanel.open) importPanel.close();
    } catch (error) {
      if (!rf.hidden) mapStatus.textContent = 'Map replay unavailable. ' + error.message;
      notify('group05-replay-result', error.message);
    } finally {
      pending = false;
      stop.disabled = false;
    }
  }

  window.addEventListener('message', event => {
    if (event.origin === origin && [frame.contentWindow, importFrame.contentWindow].includes(event.source)) {
      handleRequest(event.data, event.source);
    }
  });
  if (hasLinkedRun) {
    linkedPlay.hidden = false;
    linkedPlay.onclick = async () => {
      if (pending) return;
      linkedPlay.disabled = true;
      try {
        await handleRequest({type:'group05-import-start', run:linkedRun});
      } finally {
        linkedPlay.disabled = false;
      }
    };
  }

  stop.addEventListener('click', async () => {
    if (pending) return;
    pending = true;
    stop.disabled = true;
    try {
      const response = await fetch(api, {method: 'DELETE', headers});
      if (!response.ok) throw new Error('Could not stop the replay.');
      hideRF();
      session = null;
      window.dispatchEvent(new CustomEvent('group05-optical-clock', {detail:null}));
      seeking = loop.checked = false;
      window.group05Tracks.useReplay(null);
      clearInterval(timer);
      linkedPlay.hidden = !hasLinkedRun;
      playback.hidden = true;
      demo.hidden = false;
      beamSource = {};
      announceBeamSource();
      stop.hidden = true;
    } catch (error) {
      stop.textContent = error.message + ' Try again';
    } finally {
      pending = false;
      stop.disabled = false;
    }
  });
})();
