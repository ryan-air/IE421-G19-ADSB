import {bearings, fitReference, pathAt} from './site-trace.mjs';

export function parseMeasurements(text, report) {
  const [header, ...events] = text.trim().split('\n').map(line => JSON.parse(line));
  if (header.clockHz !== 12e6 || header.decoderSha256 !== report.decoderSha256 ||
      JSON.stringify(header.inputs) !== JSON.stringify(report.inputs) ||
      JSON.stringify(header.snrOrder) !== '["RX1","RX2","beam"]')
    throw Error('RF measurements and pass provenance differ.');
  const tracks = new Map(Object.keys(report.tracks).map(key => [key, []]));
  for (const event of events) tracks.get(event.payload.slice(2, 8)).push(event);
  const calibration = report.site && fitReference(report.site, report, events);
  return {tracks, calibration, centerHz: header.nominalCenterHz};
}

const fmt = value => Number.isFinite(value) ? value.toFixed(1) : '—';
const median = values => {
  if (!values.length) return null;
  values.sort((a, b) => a - b);
  return (values[Math.floor((values.length - 1) / 2)] + values[Math.floor(values.length / 2)]) / 2;
};

export function windowSnr(events, row) {
  const end = row.end * 12e6, start = row.start * 12e6;
  const paths = row.status === 'scored' ? 3 : 2;
  const values = events.filter(e => e.tick >= start && e.tick < end);
  const matched = values.filter(e => e.snrDb.slice(0, paths).every(Number.isFinite));
  const medians = Array.from({length: paths}, (_, i) => median(matched.map(e => e.snrDb[i])));
  return 'Full-window median SNR · ' + medians.map((v, i) => ['RX1', 'RX2', 'beam'][i] + ' ' + fmt(v)).join(' / ') +
    ' dB · ' + matched.length + '/' + values.length + ' matched replies';
}

export function reception(event) {
  const channels = ['RX1', 'RX2'].filter(ch => event.source.split('+').includes(ch));
  return channels.length ? channels.length + '/2 independent decodes · ' + channels.join(' + ') :
    '0/2 independent decodes · steered beam addition';
}

// Count replies at or before the replay cursor. Each aircraft's events are in radio-tick order.
export function repliesThrough(events, seconds, clockHz) {
  let lo = 0, hi = events.length;
  while (lo < hi) {
    const mid = lo + Math.floor((hi - lo) / 2);
    if (events[mid].tick / clockHz <= seconds) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

export function sampleStats(values) {
  const valid = values.filter(Number.isFinite);
  const n = valid.length;
  if (!n) return {n, mean: null, sd: null};
  const mean = valid.reduce((sum, value) => sum + value, 0) / n;
  const sd = n > 1 ? Math.sqrt(valid.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (n - 1)) : null;
  return {n, mean, sd};
}

const hz = value => Number.isFinite(value) ? value.toLocaleString('en-US', {maximumFractionDigits: 0}) : '—';
export const receivedHz = (center, fit) => Number.isFinite(center) && Number.isFinite(fit?.offsetHz) ?
  center + fit.offsetHz : null;

export const strongFit = fit => fit?.coherence >= .9 && fit.fitErrorHz <= 300;

export function describeReply(e, centerHz) {
  return (e.tick / 12e6).toFixed(6) + ' s · ' + e.payload + ' · ' + reception(e) +
    ' · SNR (RX1 / RX2 / beam) ' + e.snrDb.map(fmt).join(' / ') + ' dB' +
    ' · Estimated carrier (Hz, ± fit SE) ' + ['RX1', 'RX2'].map((name, i) => {
      const fit = e.carriers?.[i], value = receivedHz(centerHz, fit);
      return name + ' ' + (value === null ? '—' : hz(value) + ' ± ' + fmt(fit.fitErrorHz) +
        (strongFit(fit) ? '' : ' (low confidence)'));
    }).join(' / ');
}

export function windowStats(events, row, centerHz) {
  const replies = events.filter(e => row.start <= e.tick / 12e6 && e.tick / 12e6 < row.end);
  return ['RX1', 'RX2', 'beam'].map((path, i) => ({
    path, strong: replies.filter(e => strongFit(e.carriers?.[i])).length,
    carrier: sampleStats(replies.map(e => receivedHz(centerHz, e.carriers?.[i]))),
    snr: sampleStats(replies.map(e => e.snrDb[i]))
  }));
}

export function describeWindow(stats) {
  return stats.map(({path, carrier, snr, strong}) => {
    const items = [path + ' · SNR ' + fmt(snr.mean) + ' dB (SD ' + fmt(snr.sd) + ', n=' + snr.n + ')'];
    if (path !== 'beam') items.push('carrier ' + hz(carrier.mean) + ' Hz (SD ' + hz(carrier.sd) + ', n=' + carrier.n + ', high confidence ' + strong + ')');
    return items.join(' · ');
  }).join('\n');
}

export function describeSite(site, calibration, track, pass, event) {
  if (!site) return {text: 'Absolute bearing and RF paths await a site survey.'};
  const path = event && pathAt(site, pass.fixes, event.tick / 12e6);
  if (!path) return {text: 'Site: ' + site.source + ' · awaiting a reply bracketed by track fixes.'};
  const trackAzimuth = (Math.atan2(path.unit[0], path.unit[1]) * 180 / Math.PI + 360) % 360;
  const parts = ['Modeled direct ' + (path.directM / 1000).toFixed(2) + ' km (' +
    fmt(path.directM / 299792458 * 1e6) + ' µs)', 'ADS-B bearing ' + fmt(trackAzimuth) + '° true'];
  if (path.bounce) parts.push('reflected ' + (path.reflectedM / 1000).toFixed(3) + ' km · +' +
    fmt(path.excessNs) + ' ns (' + site.reflector.source + ')');
  else if (site.reflector) parts.push('bounce outside modeled surface');
  parts.push(site.source);
  if (calibration?.offsetDeg != null && track !== site.calibration.icao &&
      event.tick / 12e6 >= site.calibration.interval[1] && event.rx2MinusRx1Deg != null) {
    const azimuths = bearings(site.baselineEnuM, path.unit[2], event.rx2MinusRx1Deg - calibration.offsetDeg);
    parts.push(azimuths.length ? 'RF azimuth candidates ' + azimuths.map(fmt).join(' / ') + '° true' :
      'No resolved azimuth at track elevation');
    parts.push('Reference ' + site.calibration.icao + ', n=' + calibration.n + ', R=' + calibration.concentration.toFixed(2));
  } else parts.push('Absolute RF bearing unavailable');
  return {text: parts.join(' · '), path};
}

export function drawPaths(viewer, site, path) {
  if (!path) return [];
  const cart = ([lat, lon, h]) => Cesium.Cartesian3.fromDegrees(lon, lat, h);
  const start = cart(site.rx1), end = cart(path.target);
  const line = (name, positions, material) => viewer.entities.add({name, polyline: {
    positions, width: 2, material, arcType: Cesium.ArcType.NONE}});
  const rays = [line('Modeled direct RF path', [start, end], Cesium.Color.WHITE)];
  if (path.bounce) {
    const frame = Cesium.Transforms.eastNorthUpToFixedFrame(start);
    const bounce = Cesium.Matrix4.multiplyByPoint(frame, new Cesium.Cartesian3(...path.bounce), new Cesium.Cartesian3());
    rays.push(line('Modeled reflected RF path', [start, bounce, end], Cesium.Color.ORANGE));
  }
  return rays;
}
