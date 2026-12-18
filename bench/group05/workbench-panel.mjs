// Optional experiment panel. The dashboard owns the map and its track source.
export function workbenchPanel(origin, replay = false) {
  if (!origin) return '';
  const match = /^http:\/\/(127\.0\.0\.1|localhost):([1-9][0-9]{0,4})$/.exec(origin);
  if (!match || Number(match[2]) > 65535) {
    throw new Error('GROUP05_IQ_WORKBENCH must be a local origin such as http://127.0.0.1:8765');
  }
  return `
    <button type="button" id="group05-iq-open" aria-haspopup="dialog"
      style="position:absolute;left:10px;bottom:108px;z-index:2;color:white;background:#151515;border:1px solid #aaa;padding:7px 12px;cursor:pointer">
      IQ Workbench
    </button>
    <dialog id="group05-iq-panel" aria-labelledby="group05-iq-title"
      style="padding:0;width:min(1320px,94vw);height:90vh;border:none;border-radius:10px">
      <div style="display:flex;align-items:center;gap:16px;padding:0 16px;height:48px;color:white;background:#211b36">
        <strong id="group05-iq-title" style="margin-right:auto">IQ Workbench</strong>
        <a href="${origin}/" target="_blank" rel="noopener noreferrer" style="color:white">Open separately</a>
        <button type="button" id="group05-iq-close">Close</button>
      </div>
      <iframe title="ADS-B IQ Workbench" data-src="${origin}/" referrerpolicy="no-referrer"
        style="display:block;border:0;width:100%;height:calc(100% - 48px)"></iframe>
    </dialog>
    ${replay ? `<button type="button" id="beam-replay-demo" disabled>Replay beamforming pass</button>
    <output id="beam-demo-error" hidden></output>
    <details id="import-rf" hidden open>
      <summary>Recording analysis</summary>
      <p id="import-map-status" role="status"></p>
      <iframe title="Imported recording RF measurements"></iframe>
    </details>
    <div id="group05-playback" hidden>
      <div class="playback-time"><span>Replay</span><span id="group05-replay-time"></span></div>
      <progress id="group05-replay-progress" aria-label="Recording playback"></progress>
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
      <button type="button" id="group05-repeat-replay" hidden>Replay recording</button>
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
