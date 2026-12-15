// Group 09 adapter for Group 05's existing Cesium renderer.
(function () {
  const number = (value, min, max) =>
    Number.isFinite(value) && value >= min && value <= max ? value : null;
  const emitterClasses = {
    0xA1: 'Light Aircraft',
    0xA2: 'Small (ADS-B)',
    0xA3: 'Large (ADS-B)',
    0xA4: 'High-vortex large (ADS-B)',
    0xA5: 'Heavy (ADS-B)',
    0xA6: 'High performance (ADS-B)',
    0xA7: 'Rotary Wing',
  };

  function toGroup05(a, wire) {
    if (!wire || !/^[0-9A-F]{6,8}$/.test(a.hex)) return null;
    const lat = number(a.lat, -90, 90);
    const lon = number(a.lon, -180, 180);
    const altitude = number(a.altitude, -2000, 150000);
    if (lat === null || lon === null || altitude === null) return null;
    const v = new DataView(wire.buffer, wire.byteOffset, wire.byteLength);
    const gs = v.getUint16(36, true);
    const track = v.getUint16(38, true);
    const heading = v.getUint16(64, true);
    const callsign = typeof a.flight === 'string' && /^[A-Z0-9 ]{1,8}$/.test(a.flight) ? a.flight : null;
    return {
      ...a, flight: callsign, label: callsign ?? a.hex, lat, lon,
      emitterCategory: wire[52] || null,
      emitterClass: emitterClasses[wire[52]] ?? 'Unknown',
      // The upstream renderer names its plotting height alt_baro and converts feet to metres.
      alt_baro: altitude, altitudeReference: wire[54] & 1 ? 'gnss' : 'barometric',
      gs: gs === 65535 ? null : gs / 10,
      track: track >= 36000 ? null : track / 100,
      heading: heading >= 36000 ? null : heading / 100,
      baro_rate: number(a.vertical_rate, -32767, 32767),
      eventNs: v.getBigUint64(8, true).toString(),
    };
  }

  function connect(renderer) {
    const status = document.createElement('output');
    status.setAttribute('aria-live', 'polite');
    status.style.cssText = 'position:absolute;left:10px;bottom:32px;background:#151515;color:white;padding:6px;z-index:2';
    document.body.append(status);
    const link = window.startLiveFeed({
      websocketUrl: window.group05Gateway,
      onRender(aircraft, feed) {
        renderer(aircraft.map(a => toGroup05(a, feed.table.tracks.get(Number.parseInt(a.hex, 16))))
          .filter(Boolean));
      },
      onStatus(ok, message) {
        status.textContent = message;
        if (!ok && (message === 'Gateway disconnected' || message === 'Recovering feed...')) renderer([]);
      },
      onUnavailable() {
        status.textContent = 'Track protocol unavailable';
        renderer([]);
      },
    });
    return link;
  }

  window.group05Tracks = {connect, toGroup05};
})();
