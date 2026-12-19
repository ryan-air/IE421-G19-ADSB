import playbackRates from './playback-rates.cjs';

export function playbackSpeedSelect(id) {
  const options = playbackRates.map(rate => `<option value="${rate}"${rate === 1 ? ' selected' : ''}>${rate}×</option>`);
  return `<label for="${id}">Playback speed</label><select id="${id}">${options.join('')}</select>`;
}

// Optional experiment panel. The dashboard owns the map and its track source.
export function workbenchPanel(origin, replay = false) {
  if (!origin) return '';
  const match = /^http:\/\/(127\.0\.0\.1|localhost):([1-9][0-9]{0,4})$/.exec(origin);
  if (!match || Number(match[2]) > 65535) {
    throw new Error('GROUP05_IQ_WORKBENCH must be a local origin such as http://127.0.0.1:8765');
  }
  return `
    <dialog id="group05-iq-panel" class="dashboard-dialog" aria-labelledby="group05-iq-title">
      <div class="dialog-bar">
        <strong id="group05-iq-title">IQ Workbench</strong>
        <a href="${origin}/" target="_blank" rel="noopener noreferrer">Open separately</a>
        <button type="button" id="group05-iq-close">Close</button>
      </div>
      <iframe title="ADS-B IQ Workbench" data-src="${origin}/" referrerpolicy="no-referrer"></iframe>
    </dialog>
    ${replay ? `<dialog id="group05-import-panel" class="dashboard-dialog" aria-labelledby="group05-import-title">
      <form method="dialog" class="dialog-bar">
        <strong id="group05-import-title">Import recording</strong>
        <a href="${origin}/beam.html" target="_blank" rel="noopener noreferrer">Open separately</a>
        <button>Close</button>
      </form>
      <iframe title="Analyze a recording" data-src="${origin}/beam.html" referrerpolicy="no-referrer"></iframe>
    </dialog>
    <button type="button" id="group05-play-linked-run" hidden>Play saved recording</button>
    <output id="beam-demo-error" hidden></output>
    <details id="import-rf" hidden open>
      <summary>Recording analysis</summary>
      <p id="import-map-status" role="status"></p>
      <iframe title="Imported recording RF measurements"></iframe>
    </details>
    <div id="group05-playback" hidden>
      <div class="playback-time"><span>Replay</span><span id="group05-replay-time"></span></div>
      <input id="group05-replay-progress" type="range" min="0" step="any" aria-label="Recording playback">
      <div class="playback-actions">
        <button type="button" id="group05-replay-toggle">Pause</button>
        <label><input type="checkbox" id="group05-replay-loop"> Loop</label>
      </div>
      <div class="playback-speed">${playbackSpeedSelect('group05-replay-speed')}</div>
      <section id="beam-replay-panel" hidden aria-label="Recorded beamforming">
        <label><input type="checkbox" id="beam-replay-toggle"> Show measured beamforming</label>
        <div id="beam-replay-details" hidden>
          <select id="beam-replay-track" aria-label="Beamforming replay track"></select>
          <p id="beam-replay-missing" hidden></p>
          <div id="beam-replay-measured">
          <button type="button" id="beam-replay-locate">Locate track</button>
          <p>Recorded IQ · 1 Pluto+ radio · 2 channels (RX1 and RX2)</p>
          <p id="beam-replay-window"></p><p id="beam-replay-extra"></p>
          <p id="beam-replay-reply"></p><p id="beam-replay-live-stats" style="white-space:pre-line"></p><details><summary>Full-window RF statistics</summary><p id="beam-replay-counts"></p><p id="beam-replay-snr" title="Matched replies with usable local noise estimates on every displayed path. Dash means unavailable."></p>
            <p id="beam-replay-stats" style="white-space:pre-line"></p>
            <small>Means and sample SD include all available fits. High confidence requires coherence ≥ 0.9 and fit SE ≤ 300 Hz. Carrier uses the nominal 1,090,000,000 Hz center without oscillator or Doppler correction.</small>
          </details><p id="beam-replay-site"></p>
          <small>The dot marks reception. Yellow cones show projected flight paths.</small>
          </div>
        </div>
      </section>
      <button type="button" id="group05-stop-replay" hidden>Return to usual feed</button>
    </div>` : ''}
    <script>
      (() => {
        const panel = document.getElementById('group05-iq-panel');
        const frame = panel.querySelector('iframe');
        document.getElementById('group05-iq-open').addEventListener('click', () => {
          if (!frame.hasAttribute('src')) frame.src = frame.dataset.src;
          panel.showModal();
        });
        document.getElementById('group05-iq-close').addEventListener('click', () => panel.close());
      })();
    </script>
    ${replay ? '<script src="replay-controls.js"></script>' : ''}`;
}
