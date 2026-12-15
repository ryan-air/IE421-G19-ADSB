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
      icaoType: (wire[54] & 4) === 0 ? window.group05Types?.[a.hex] : undefined,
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

  function closestApproach(r, v, horizon) {
    const speedSquared = v.x ** 2 + v.y ** 2 + v.z ** 2;
    const dot = r.x * v.x + r.y * v.y + r.z * v.z;
    if (!(horizon > 0) || !Number.isFinite(speedSquared) || !Number.isFinite(dot) || dot > 0) {
      return null;
    }
    const time = speedSquared > 0 ? Math.min(horizon, -dot / speedSquared) : 0;
    return {t: time, d: Math.hypot(r.x + v.x * time, r.y + v.y * time, r.z + v.z * time)};
  }

  function demoTraffic() {
    const shared = {alt_baro: 5000, baro_rate: 0, gs: 220, on_ground: false,
                    icaoType: 'E170', demo: true, lat: 41.88};
    return [
      {...shared, hex: 'demo-1', label: 'DEMO 101', lon: -87.64, track: 90},
      {...shared, hex: 'demo-2', label: 'DEMO 102', lon: -87.62, track: 270},
    ];
  }

  function connect(renderer) {
    const replay = new URLSearchParams(location.search).get('replay') === '1';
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
        status.textContent = replay && ok ? 'Recorded ADS-B replay' : message;
        if (!ok && (message === 'Gateway disconnected' || message === 'Recovering feed...')) renderer([]);
      },
      onUnavailable() {
        status.textContent = 'Track protocol unavailable';
        renderer([]);
      },
    });
    return link;
  }

    window.group05Tracks = {connect, toGroup05, closestApproach, demoTraffic};
})();
