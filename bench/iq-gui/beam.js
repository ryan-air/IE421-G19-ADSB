import {sampleStats, receivedHz, repliesThrough} from './replay-rf.mjs';

const el = id => document.getElementById(id);
const fmt = (v, digits = 0) => Number.isFinite(v) ? v.toLocaleString('en-US',
  {minimumFractionDigits: digits, maximumFractionDigits: digits}) : '—';
let report;

function fileMode() {
  const sigmf = el('kind').value === 'sigmf';
  for (const id of ['rx1', 'rx2']) {
    el(id).value = '';
    el(id).multiple = sigmf;
    el(id).accept = sigmf ? '.sigmf-meta,.sigmf-data' : '';
  }
  el('raw-settings').hidden = sigmf;
  el('rate').disabled = el('center').disabled = sigmf;
  el('file-help').textContent = sigmf ? 'For each channel choose its matching .sigmf-meta and .sigmf-data files together. Up to 1 GiB of IQ per channel.' :
    'Choose one headerless IQ file per channel (up to 1 GiB each). Extract IQ archive members first. Decoded Beast and ADSBREC files lack the phase samples needed for steering.';
}
el('kind').onchange = fileMode;
fileMode();

function upload() {
  const spec = {channels: []}, parts = [];
  for (const id of ['rx1', 'rx2']) {
    const files = [...el(id).files];
    if (!files.length) continue;
    let meta, data;
    if (el('kind').value === 'raw') {
      [data] = files;
      if (/\.(zip|gz|bz2|tar|beast|adsbrec|sigmf-meta|sigmf-data)$/i.test(data.name))
        throw Error('Use extracted raw IQ, or choose SigMF for a metadata/data pair.');
      spec.format = el('format').value;
      spec.rate = el('rate').valueAsNumber;
      spec.center = el('center').valueAsNumber || null;
    } else {
      meta = files.find(f => f.name.endsWith('.sigmf-meta'));
      data = files.find(f => f.name.endsWith('.sigmf-data'));
      if (files.length !== 2 || !meta || !data || meta.name.slice(0, -4) !== data.name.slice(0, -4))
        throw Error('Choose the matching SigMF metadata and data files for ' + id.toUpperCase() + '.');
      parts.push(meta);
    }
    if (!data.size || data.size > 2 ** 30 || (meta && (!meta.size || meta.size > 32 * 2 ** 20)))
      throw Error('Select nonempty files with up to 1 GiB of IQ and 32 MiB of metadata per channel.');
    spec.channels.push({meta: meta?.size || 0, data: data.size, name: data.name});
    parts.push(data);
  }
  if (el('delay').value !== '') spec.delay = el('delay').valueAsNumber;
  return {method:'POST', headers:{'Content-Type':'application/octet-stream', 'X-IQ-Workbench':'1',
    'X-IQ-Options':JSON.stringify(spec).replace(/[^\x20-\x7e]/g, ch => '\\u' + ch.charCodeAt(0).toString(16).padStart(4, '0'))}, body:new Blob(parts)};
}

async function json(url, init) {
  const res = await fetch(url, init);
  const value = await res.json();
  if (!res.ok) throw Error(value.error || 'Request failed.');
  return value;
}

function addRow(body, values) {
  const row = body.insertRow();
  for (const v of values) row.insertCell().textContent = v;
}

const params = new URLSearchParams(location.search);
const id = params.get('run');
const embeddedReplay = params.get('view') === 'results' && parent !== window;
let seconds = null, mapAircraft = null, renderedKey, renderedCount, renderedStart;

function renderReply(e, window, interval) {
  const n = report.inputs.length;
  el('decoded').textContent = e.payload + ' · ' + e.decodedChannels.length + '/' + n + ' independent decodes · ' +
    e.decodedChannels.map(i => 'RX' + i).join(' + ');
  el('steering').textContent = n === 1 ? 'A synchronized RX2 channel is required for steering.' :
    (e.rx2AppliedDeg === null ? 'Steering skipped · insufficient usable prior phase references or IQ.' :
      'Applied RX2 phase ' + fmt(e.rx2AppliedDeg, 1) + '°') + ' · measured RX2−RX1 phase ' + fmt(e.rx2MinusRx1Deg, 1) + '°';
  el('interval').textContent = interval + ' · ' + window.length + ' replies';
  el('paths').replaceChildren();
  el('stats').replaceChildren();
  for (const [i, name] of (n === 2 ? ['RX1','RX2','Beam'] : ['RX1']).entries()) {
    const snr = v => i === 2 ? v.beamSnrDb : v.channelSnrDb[i];
    const fit = e.carriers?.[i];
    addRow(el('paths'), [name, fmt(snr(e), 1), fmt(receivedHz(report.centerHz[i], fit)), fmt(fit?.offsetHz), fmt(fit?.fitErrorHz, 1)]);
    const signal = sampleStats(window.map(snr));
    const carrier = sampleStats(window.map(v => v.carriers?.[i]?.offsetHz));
    addRow(el('stats'), [name, fmt(signal.mean, 1), fmt(signal.sd, 1), signal.n, fmt(receivedHz(report.centerHz[i], {offsetHz:carrier.mean})), fmt(carrier.mean), fmt(carrier.sd), i === 2 ? '—' : carrier.n]);
  }
}

function replyOption(e, index) {
  return new Option((e.tick / report.clockHz).toFixed(6) + ' s · ' +
    e.decodedChannels.map(ch => 'RX' + ch).join('+'), index);
}

function selectReply() {
  const events = report.tracks[el('aircraft').value]?.events;
  const e = events?.[el('reply').selectedIndex];
  if (!e) return;
  const start = Math.floor(e.tick / report.clockHz / 6) * 6;
  const window = events.filter(v => start <= v.tick / report.clockHz && v.tick / report.clockHz < start + 6);
  renderReply(e, window, 'IQ time ' + start + '–' + (start + 6) + ' s');
}

function renderPlayback() {
  if (!report || !embeddedReplay || !el('follow').checked) return;
  const key = el('aircraft').value;
  const events = report.tracks[key]?.events || [];
  const count = Number.isFinite(seconds) ? repliesThrough(events, seconds, report.clockHz) : 0;
  const start = count ? repliesThrough(events, seconds - 6, report.clockHz) : 0;
  if (renderedKey === key && renderedCount === count && renderedStart === start) return;
  const reply = el('reply');
  if (renderedKey !== key || count < renderedCount) reply.replaceChildren();
  const additions = document.createDocumentFragment();
  for (let i = reply.options.length; i < count; i++) additions.append(replyOption(events[i], i));
  reply.append(additions);
  reply.selectedIndex = count - 1;
  reply.disabled = true;
  el('reply-detail').hidden = !count;
  el('follow-status').hidden = false;
  el('follow-status').textContent = !events.length ? 'No measured replies for ' + (mapAircraft || key) + '.' :
    count ? count + (count === 1 ? ' reply' : ' replies') + ' received so far · showing the latest' :
      'Waiting for the first measured reply from ' + key + '.';
  if (count) renderReply(events[count - 1], events.slice(start, count), 'Last 6 seconds of replay');
  renderedKey = key;
  renderedCount = count;
  renderedStart = start;
}

function selectTrack(preferredReply) {
  renderedKey = undefined;
  if (embeddedReplay && el('follow').checked) { renderPlayback(); return; }
  const events = report.tracks[el('aircraft').value]?.events || [];
  el('reply-detail').hidden = !events.length;
  el('follow-status').hidden = Boolean(events.length);
  if (!events.length) return;
  const reply = el('reply'), choices = document.createDocumentFragment();
  events.forEach((e, i) => choices.append(replyOption(e, i)));
  reply.replaceChildren(choices);
  reply.disabled = false;
  const firstBeam = events.findIndex(e => Number.isFinite(e.beamSnrDb));
  reply.selectedIndex = Number.isInteger(preferredReply) && preferredReply >= 0 ? preferredReply : Math.max(0, firstBeam);
  selectReply();
}

function selectMapAircraft() {
  if (!report || !mapAircraft) return;
  const aircraft = el('aircraft');
  if (!Object.hasOwn(report.tracks, mapAircraft)) {
    aircraft.add(new Option(mapAircraft, mapAircraft));
    aircraft.lastElementChild.dataset.missing = 'true';
  }
  aircraft.value = mapAircraft;
  el('tracks').hidden = false;
}

async function results(id) {
  const url = '/api/runs/' + id;
  let state;
  for (;;) {
    state = await json(url);
    const status = state.beamStatus || state.status;
    if (status === 'error') throw Error(state.beamError || state.stage);
    if (status === 'ready') break;
    el('status').textContent = state.stage + '…';
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  report = await json(url + '/beam.json');
  const tracks = Object.entries(report.tracks).map(([key, track]) => ({
    key, track, beams: track.events.filter(e => Number.isFinite(e.beamSnrDb)).length
  })).sort((a, b) => b.beams - a.beams || b.track.events.length - a.track.events.length);
  const count = tracks.reduce((total, t) => total + t.track.events.length, 0);
  const beams = tracks.reduce((total, t) => total + t.beams, 0);
  el('status').textContent = count + ' independently decoded DF17 replies · ' + tracks.length + ' aircraft' +
    (report.inputs.length === 2 ? ' · ' + beams + ' replies with measured beam SNR' : '');
  el('coverage').textContent = state.channels.map((name, i) => 'RX' + (i + 1) + ' · ' + name).join(' / ') +
    ' · ' + fmt(report.rate) + ' samples/s' +
    (report.timing ? ' · RX2 delay ' + report.timing.rx2DelaySamples + ' samples (' + report.timing.source + ')' : '');
  el('download').href = url + '/beam.json';
  el('rx2-download').hidden = !state.files.includes('rx2.adsbrec');
  el('rx2-download').href = url + '/rx2.adsbrec';
  if (embeddedReplay) {
    el('result-title').textContent = 'Aircraft RF measurements';
    el('recording-summary').append(el('status'), el('coverage'), el('download'));
    el('recording-summary').hidden = false;
  }
  el('result').hidden = false;
  el('tracks').hidden = !count;
  if (count || mapAircraft) {
    el('aircraft').replaceChildren(...tracks.map(({key, track}) => new Option([track.callsign, key].filter(Boolean).join(' · '), key)));
    selectMapAircraft();
    selectTrack();
  }
}

async function run(existing, replay = false) {
  el('result').hidden = true;
  try {
    const request = existing ? null : upload();
    el('beam-inputs').disabled = true;
    el('prepared').disabled = true;
    el('status').textContent = existing ? 'Loading analysis…' : 'Uploading IQ to the local analyzer…';
    const id = existing || (await json('/api/beam', request)).id;
    if (!existing || replay) {
      history.replaceState(null, '', '?run=' + id);
      if (dashboardOrigin) parent.postMessage({type:'group05-import-start', run:id}, dashboardOrigin);
      else if (window === parent) {
        // Standalone workbenches can also serve saved runs without a dashboard.
        const response = await fetch('/api/dashboard');
        const {origin} = response.ok ? await response.json() : {};
        if (origin) { location.assign(origin + '/?run=' + id); return; }
      }
    }
    await results(id);
  } catch (error) {
    el('status').textContent = error.message;
  } finally {
    el('beam-inputs').disabled = false;
    el('prepared').disabled = false;
  }
}
el('follow-control').hidden = !embeddedReplay;
el('follow').onchange = () => selectTrack(el('reply').selectedIndex);
el('aircraft').onchange = selectTrack;
el('reply').onchange = selectReply;
el('beam-form').onsubmit = e => { e.preventDefault(); run(); };
let dashboardOrigin;
window.addEventListener('message', e => {
  if (window.parent === window || e.source !== parent ||
      !/^http:\/\/(127\.0\.0\.1|localhost):[0-9]+$/.test(e.origin)) return;
  if (e.data?.type === 'group05-replay-ready') dashboardOrigin = e.origin;
  if (!embeddedReplay || e.data?.type !== 'group05-rf-playback' || e.data.run !== id) return;
  seconds = e.data.seconds;
  if (mapAircraft !== e.data.aircraft) {
    mapAircraft = e.data.aircraft;
    el('aircraft').querySelector('[data-missing]')?.remove();
    if (mapAircraft) {
      el('follow').checked = true;
      selectMapAircraft();
    }
  }
  renderPlayback();
});
if (params.get('view') === 'results') document.body.classList.add('beam-results-only');
if (params.get('view') !== 'results') {
  json('/api/prepared-recordings').then(runs => {
    for (const {id, label} of runs) el('prepared-choice').add(new Option(label, id));
    el('prepared').hidden = !runs.length;
  }).catch(() => {});
  el('open-prepared').onclick = () => run(el('prepared-choice').value, true);
}
if (/^[0-9a-f]{16}$/.test(id || '')) run(id);
