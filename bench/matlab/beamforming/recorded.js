import {loadRecording, originalRecording, recordings, summarizePass} from './recordings.mjs';
import {parseMeasurements, reception, receivedHz, strongFit, windowStats} from './replay-rf.mjs';

{
  const el = id => document.getElementById(id);
  const selector = el('track');
  const capture = el('recording');
  const reports = new Map();
  let report;

  function showForecasts(track) {
    el('kalman').hidden = !track.kalman;
    const table = el('kalman-rows');
    table.replaceChildren();
    const trialsTable = el('kalman-trials');
    trialsTable.replaceChildren();
    if (!track.kalman) return;
    const classified = track.kalman.some(({counts}) => [...counts.lower, ...counts.higher].some(([, n]) => n));
    el('kalman-summary').textContent = track.callsign + (classified
      ? ' · Forecasts scored separately on each receiver.'
      : ' · No forecast qualified for the standard course-change groups on any receiver.');
    for (const {receiver, counts, trials} of track.kalman) {
      for (const [group, label] of [['lower','Lower'], ['higher','Higher'], ['unclassified','Unclassified']]) {
        const row = table.insertRow();
        const scores = counts[group].map(([hits, n]) => n ? hits + ' / ' + n : '—');
        for (const value of [receiver, label, ...scores]) row.insertCell().textContent = value;
      }
      for (const t of trials) {
        const row = trialsTable.insertRow();
        const errors = [t.constantVelocityErrorM, t.turnAwareErrorM].map(m => Number.isFinite(m) ? m.toFixed(1) : '—');
        for (const value of [receiver, (t.cutoffMs / 1000).toFixed(3), (t.targetMs / 1000).toFixed(3), ...errors]) {
          row.insertCell().textContent = value;
        }
      }
    }
    el('kalman-details').hidden = !trialsTable.rows.length;
  }

  function choose(key, steered = false) {
    if (!report.tracks[key]) return;
    selector.value = key;
    for (const row of el('comparison-rows').rows) {
      row.classList.toggle('selected', row.dataset.recording === capture.value && row.dataset.track === key);
    }
    const track = report.tracks[key];
    showForecasts(track);
    selection++;
    el('results').hidden = true;
    const total = track.trials.reduce((sum, r) => sum + r.union, 0);
    el('pass-baseline').textContent = total + ' distinct replies decoded by RX1 or RX2 across ' +
      track.trials.length + (track.trials.length === 1 ? ' test window.' : ' test windows.') + ' The simulated array controls are separate from this recorded comparison.';
    el('steer-pass').disabled = false;
    if (steered || track.kalman) showResults();
  }

  const evidence = new Map();
  let selection = 0;
  async function showMeasurements() {
    const version = ++selection;
    const id = capture.value, key = selector.value;
    const picker = el('rf-reply');
    el('rf-window').hidden = el('rf-paths').hidden = true;
    el('rf-detail').textContent = 'Loading reply measurements…';
    picker.disabled = true;
    picker.replaceChildren();
    try {
      if (!evidence.has(id)) {
        const file = recordings.find(r => r.id === id).file.replace('.json', '-rf.jsonl');
        const response = await fetch(new URL(file, import.meta.url));
        if (!response.ok) throw Error('Could not load reply measurements.');
        const raw = await response.text();
        evidence.set(id, parseMeasurements(raw, reports.get(id)));
      }
      if (version !== selection) return;
      const {tracks, centerHz} = evidence.get(id);
      const events = tracks.get(key);
      if (!events.length) {
        el('rf-detail').textContent = 'No measured replies for this track.';
        return;
      }
      events.forEach((event, i) => picker.add(new Option((event.tick / 12e6).toFixed(6) +
        ' s · ' + event.source, i)));
      picker.disabled = false;
      picker.onchange = () => {
        const event = events[Number(picker.value)];
        const format = (v, digits) => Number.isFinite(v) ? v.toLocaleString('en-US',
          {minimumFractionDigits: digits, maximumFractionDigits: digits}) : '—';
        const pathRows = el('rf-path-rows');
        pathRows.replaceChildren();
        ['RX1', 'RX2', 'Beam'].forEach((path, i) => {
          const fit = event.carriers?.[i], tr = pathRows.insertRow();
          for (const v of [path, format(event.snrDb[i], 1), format(receivedHz(centerHz, fit), 0),
            format(fit?.fitErrorHz, 1), fit ? format(fit.coherence, 3) + (strongFit(fit) ? '' : ' · low confidence') : '—'])
            tr.insertCell().textContent = v;
        });
        el('rf-paths').hidden = false;
        el('rf-detail').textContent = event.payload + ' · ' + reception(event);
        const row = reports.get(id).tracks[key].trials.find(r => r.start <= event.tick / 12e6 && event.tick / 12e6 < r.end);
        el('rf-window').hidden = !row;
        if (!row) return;
        const addition = row.additions?.find(e => e.tick === event.tick && e.payload === event.payload);
        if (addition?.alsoMagnitude) el('rf-detail').textContent += ' · also recovered by magnitude combining';
        el('rf-interval').textContent = 'Window statistics · IQ time ' + row.start + '–' + row.end + ' s · ' + key;
        const body = el('rf-stats');
        body.replaceChildren();
        for (const {path, carrier, snr, strong} of windowStats(events, row, centerHz)) {
          const tr = body.insertRow();
          for (const v of [path, format(snr.mean, 1), format(snr.sd, 1), snr.n,
            format(carrier.mean, 0), format(carrier.sd, 0), path === 'beam' ? '—' : carrier.n, path === 'beam' ? '—' : strong]) tr.insertCell().textContent = v;
        }
      };
      picker.onchange();
    } catch (error) {
      if (version === selection) el('rf-detail').textContent = 'Reply measurements unavailable. ' + error.message;
    }
  }

  function showWeighted(rows, previousAdditions) {
    const weighted = rows.map(r => r.weighted);
    const available = weighted.length > 0 && weighted.every(Boolean);
    for (const id of ['weight-summary','weight-events','weighted-count-head','weighted-miss-head','equal-rf-note']) {
      el(id).hidden = !available;
    }
    const table = el('weight-rows');
    table.replaceChildren();
    if (!available) return;
    const recovered = weighted.flatMap(w => w.restored);
    const additions = weighted.flatMap(w => w.added);
    const count = weighted.reduce((n,w) => n + w.count, 0);
    const missed = weighted.reduce((n,w) => n + w.missed, 0);
    const replies = n => n === 1 ? 'reply' : 'replies';
    el('weight-summary').textContent = 'Weighted beams decoded ' + count + ' distinct replies. They recovered ' +
      recovered.length + ' receiver ' + replies(recovered.length) + ' and missed ' + (missed || 'none') + '. ' +
      'They retained all ' + previousAdditions + (previousAdditions === 1 ? ' original beam addition and added ' : ' original beam additions and added ') + additions.length +
      ' further MATLAB-confirmed ' + replies(additions.length) + '. Each reply is counted once across equal weighting and ' +
      report.weightedAmplitudeRatios.map(ratio => ratio + ':1').join(' and ') + ' weighting toward either channel.';
    for (const event of [...recovered, ...additions].sort((a,b) => a.tick - b.tick)) {
      const tr = table.insertRow();
      const receiver = [event.rx1 && 'RX1', event.rx2 && 'RX2'].filter(Boolean).join(' + ');
      for (const value of [(event.tick / 12e6).toFixed(6), event.payload, receiver || 'Additional reply',
        event.paths.join(', '), event.matlabPaths.join(', ') || '—']) tr.insertCell().textContent = value;
    }
  }

  function showResults() {
    const rows = report.tracks[selector.value].trials;
    const scored = rows.filter(r => r.status === 'scored');
    const phaseLabel = r => {
      if (!r.phaseFits) return r.rx2AppliedDeg + '°';
      const extra = r.phaseFits.filter(fit => fit.method).length;
      return extra ? 'Tracked · ' + extra + '/6 updates used fallback pilots' : 'Tracked · 1 s updates';
    };
    const added = scored.flatMap(r => r.additions);
    const beamLost = scored.reduce((sum,r) => sum + r.missedByBeam, 0);
    const baseline = scored.reduce((sum,r) => sum + r.union, 0);
    el('pass-summary').textContent = added.length + (added.length === 1 ? ' additional reply' : ' additional replies') +
      ' over the ' + baseline + ' decoded by either channel in ' + scored.length +
      (scored.length === 1 ? ' scored window.' : ' scored windows.');
    if (scored.some(r => r.weighted)) el('pass-summary').prepend('Equal weighting · ');
    const alsoSingle = added.filter(e => e.windowedSingle).length;
    const matlabMatches = added.filter(e => e.matlab?.beam).length;
    const matlabSingles = added.filter(e => e.matlab?.rx1 || e.matlab?.rx2).length;
    showWeighted(scored, added.length);
    el('pass-check').textContent = 'MATLAB decoded ' + matlabMatches + ' of the additions on combined IQ and ' + matlabSingles + ' on individual IQ. ' +
      'Magnitude combining recovered ' + added.filter(e => e.alsoMagnitude).length +
      ' of the additions. A second individual-channel run with the same windows and scaling recovered ' +
      alsoSingle + '. The equal-weight beam missed ' + beamLost + (beamLost === 1 ? ' baseline reply.' : ' baseline replies.');
    el('pass-rows').replaceChildren();
    for (const r of rows) {
      const row = el('pass-rows').insertRow();
      for (const value of [r.start + '–' + r.end, r.status === 'scored' ? phaseLabel(r) : '—',
        r.rx1, r.rx2, r.union, r.magnitude, r.beam ?? '—', r.additions?.length ?? '—',
        ...(el('weighted-count-head').hidden ? [] : [r.weighted?.count ?? '—', r.weighted?.missed ?? '—'])]) {
        row.insertCell().textContent = value;
      }
    }
    el('events').textContent = added.map(e => (e.tick / 12e6).toFixed(6) + ' s  ' + e.payload +
      (e.matlab?.beam ? '  MATLAB beam' : '') + (e.matlab?.rx1 ? '  MATLAB RX1' : '') +
      (e.matlab?.rx2 ? '  MATLAB RX2' : '') + (e.alsoMagnitude ? '  magnitude' : '')).join('\n') || (scored.length ? 'No additional replies' : 'No scored windows');
    if (!scored.length) {
      el('pass-summary').textContent = 'No window met the phase-calibration threshold for this track.';
      el('pass-check').textContent = 'The individual-channel and magnitude counts are available below.';
    }
    el('results').hidden = false;
    showMeasurements();
  }

  function selectRecording(id, requestedTrack, steered = false) {
    capture.value = id;
    report = reports.get(id);
    el('capture').textContent = report.capture + ' · 2.4 MS/s paired recording';
    selector.replaceChildren();
    for (const [key, track] of Object.entries(report.tracks)) {
      selector.add(new Option((track.callsign || 'Aircraft') + ' · ' + key, key));
    }
    choose(Object.hasOwn(report.tracks, requestedTrack) ? requestedTrack : selector.value, steered);
  }

  function comparison() {
    let baseline = 0, allBaseline = 0, extra = 0, positive = 0, tested = 0, unscored = 0;
    for (const {id, label} of recordings) {
      for (const [key, track] of Object.entries(reports.get(id).tracks)) {
        const s = summarizePass(track);
        const scored = track.trials.filter(r => r.status === 'scored');
        if (id !== originalRecording) {
          baseline += s.baseline;
          allBaseline += s.allBaseline;
          extra += s.newReplies;
          if (s.scored) tested++;
          else unscored++;
          if (s.newReplies) positive++;
        }
        const row = el('comparison-rows').insertRow();
        row.dataset.recording = id;
        row.dataset.track = key;
        row.insertCell().textContent = label;
        const button = document.createElement('button');
        button.textContent = track.callsign || key;
        button.onclick = () => {
          selectRecording(id, key, true);
          el('pass-detail').scrollIntoView({block:'start'});
        };
        row.insertCell().append(button);
        for (const value of [s.scored + ' / ' + s.attempted, s.baseline, s.scored ? s.newReplies : '—',
          s.baseline ? (100 * s.newReplies / s.baseline).toFixed(1) + '%' : '—',
          s.scored ? s.beyondMagnitude : '—', s.scored ? s.corroborated : '—', s.scored ? s.lost : '—',
          scored.length && scored.every(r => r.weighted) ? scored.reduce((n,r) => n+r.weighted.missed, 0) : '—']) {
          row.insertCell().textContent = value;
        }
      }
    }
    el('repeat-summary').textContent = 'Follow-up excerpts added ' + extra + ' replies to ' + baseline +
      ' distinct replies from RX1 or RX2 in scored windows (' + (baseline ? (100 * extra / baseline).toFixed(1) + '%' : 'gain unavailable') +
      '). ' + positive + ' of ' + tested + ' scored tracks gained replies. ' +
      (unscored ? unscored + ' tracks had no qualifying windows. ' : '') +
      (allBaseline ? 'Including windows where steering was skipped, the gain was ' +
        (100 * extra / allBaseline).toFixed(1) + '%.' : '');
  }

  try {
    const data = await Promise.all(recordings.map(item => loadRecording(item.id)));
    recordings.forEach(({id,label}, i) => {
      reports.set(id, data[i]);
      capture.add(new Option(label, id));
    });
    comparison();
    const params = new URLSearchParams(location.search);
    const id = params.get('recording');
    selectRecording(reports.has(id) ? id : originalRecording, params.get('track'), params.has('track'));
    if (Object.hasOwn(report.tracks, params.get('track'))) el('pass-detail').scrollIntoView({block:'start'});
    capture.disabled = selector.disabled = false;
    capture.onchange = () => selectRecording(capture.value);
    selector.onchange = () => choose(selector.value);
    el('steer-pass').onclick = showResults;
    el('map-pass').hidden = window.parent === window;
    el('map-pass').disabled = false;
    el('map-pass').onclick = () => parent.postMessage({type:'beamforming-map-pass', recording:capture.value,
      track:selector.value}, location.origin);
  } catch (error) {
    el('capture').textContent = 'Recorded-pass comparison unavailable. ' + error.message;
  }
}
