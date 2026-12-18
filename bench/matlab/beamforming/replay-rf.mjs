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
  return {tracks, calibration};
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

export function describeReply(e) {
  return (e.tick / 12e6).toFixed(3) + ' s · ' + e.payload + ' · ' + e.source +
    ' · SNR (RX1 / RX2 / beam) ' + e.snrDb.map(fmt).join(' / ') + ' dB';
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
