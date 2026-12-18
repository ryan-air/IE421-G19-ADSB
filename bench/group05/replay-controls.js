(function () {
  const panel = document.getElementById('group05-iq-panel');
  const frame = panel.querySelector('iframe');
  const origin = new URL(frame.dataset.src).origin;
  const stop = document.getElementById('group05-stop-replay');
  const api = '/api/workbench/replay';
  const headers = {'X-IQ-Workbench': '1'};
  const playback = document.getElementById('group05-playback');
  const progress = document.getElementById('group05-replay-progress');
  const time = document.getElementById('group05-replay-time');
  const demo = document.getElementById('beam-replay-demo');
  const demoError = document.getElementById('beam-demo-error');
  let timer;
  let pending = false;

  function clock(ms) {
    const seconds = Math.floor(ms / 1000);
    const minutes = Math.floor(seconds / 60);
    const ss = String(seconds % 60).padStart(2, '0');
    return minutes < 60 ? minutes + ':' + ss :
      Math.floor(minutes / 60) + ':' + String(minutes % 60).padStart(2, '0') + ':' + ss;
  }

  function showProgress({startedAtMs, durationMs, beamPass}, enableBeam) {
    clearInterval(timer);
    playback.hidden = false;
    demo.hidden = true;
    demoError.hidden = true;
    window.dispatchEvent(new CustomEvent('beam-replay-source', {detail: {beamPass, enableBeam}}));
    const start = performance.now() - Math.max(0, Date.now() - (startedAtMs ?? Date.now()));
    const known = Number.isFinite(durationMs);
    function draw(ended) {
      let elapsed = Math.max(0, performance.now() - start);
      if (known) elapsed = ended ? durationMs : Math.min(elapsed, durationMs);
      if (known || ended) {
        progress.max = durationMs || 1;
        progress.value = ended ? progress.max : elapsed;
      } else {
        progress.removeAttribute('value');
      }
      if (beamPass) window.dispatchEvent(new CustomEvent('beam-replay-time',
        {detail: beamPass.firstSampleSeconds + elapsed / 1000}));
      time.textContent = clock(elapsed) + (known ? ' / ' + clock(durationMs) : '');
      progress.setAttribute('aria-valuetext', ended ? 'Replay complete' : time.textContent);
    }
    draw(false);
    timer = setInterval(() => draw(false), 250);
    return () => { clearInterval(timer); draw(true); };
  }

  function playResult(result, enableBeam = false) {
    window.group05Tracks.useReplay(result.websocketUrl, showProgress(result, enableBeam));
    stop.hidden = false;
    stop.textContent = 'Return to usual feed';
  }

  demo.addEventListener('click', async () => {
    if (pending) return;
    pending = true;
    demo.disabled = true;
    demoError.hidden = true;
    try {
      const response = await fetch(api + '/beamforming', {method: 'POST', headers});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      playResult(result, true);
    } catch (error) {
      demoError.textContent = 'Replay could not start. ' + error.message;
      demoError.hidden = false;
    } finally {
      pending = false;
      demo.disabled = false;
    }
  });

  function notify(type, message) {
    frame.contentWindow.postMessage({type, message}, origin);
  }

  frame.addEventListener('load', () => {
    if (frame.hasAttribute('src')) notify('group05-replay-ready');
  });

  function inspectFile({file, name, offset}) {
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

  window.addEventListener('message', async (event) => {
    if (event.origin !== origin || event.source !== frame.contentWindow) return;
    const {type, run, id, index, format, rate} = event.data || {};
    if (!['group05-replay-start', 'group05-capture-inspect'].includes(type)) return;
    if (pending) {
      notify('group05-replay-result', 'A replay request is already in progress.');
      return;
    }
    pending = true;
    stop.disabled = true;
    try {
      if (type === 'group05-capture-inspect') {
        notify('group05-capture-choices', await inspectFile(event.data));
        return;
      }
      let path;
      const replayHeaders = {...headers};
      if (typeof run === 'string' && /^[a-f0-9]{16}$/.test(run)) {
        path = api + '/run/' + run;
      } else {
        if (!/^[a-f0-9-]{36}$/.test(id) || !Number.isSafeInteger(index) || index < 0) {
          throw new Error('Choose a capture first.');
        }
        path = api + '/capture/' + id + '/' + index;
        if (format) replayHeaders['X-IQ-Format'] = format;
        if (rate) replayHeaders['X-IQ-Rate'] = String(rate);
      }
      const response = await fetch(path, {method: 'POST', headers: replayHeaders});
      const result = await response.json();
      if (!response.ok) throw new Error(result.error);
      playResult(result);
      notify('group05-replay-result');
      panel.close();
    } catch (error) {
      notify('group05-replay-result', error.message);
    } finally {
      pending = false;
      stop.disabled = false;
    }
  });

  stop.addEventListener('click', async () => {
    pending = true;
    stop.disabled = true;
    try {
      const response = await fetch(api, {method: 'DELETE', headers});
      if (!response.ok) throw new Error('Could not stop the replay.');
      window.group05Tracks.useReplay(null);
      clearInterval(timer);
      playback.hidden = true;
      demo.hidden = false;
      window.dispatchEvent(new CustomEvent('beam-replay-source', {detail: {}}));
      stop.hidden = true;
    } catch (error) {
      stop.textContent = error.message + ' Try again';
    } finally {
      pending = false;
      stop.disabled = false;
    }
  });
})();
