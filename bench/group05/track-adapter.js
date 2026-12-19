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

  function positionedTrack(a, metadata) {
    if (!/^[0-9A-F]{6,8}$/.test(a.hex)) return null;
    const lat = number(a.lat, -90, 90);
    const lon = number(a.lon, -180, 180);
    const altitude = number(a.altitude, -2000, 150000);
    if (lat === null || lon === null || (altitude === null && !a.on_ground)) return null;
    const callsign = typeof a.flight === 'string' && /^[A-Z0-9 ]{1,8}$/.test(a.flight) ? a.flight : null;
    return {
      ...a, ...metadata, flight: callsign, label: callsign ?? a.hex, lat, lon,
      icaoType: metadata.nonIcao ? undefined : window.group05Types?.[a.hex],
      emitterClass: emitterClasses[metadata.emitterCategory] ?? 'Unknown',
      // Group 05 calls its plotting height alt_baro and converts feet to metres.
      alt_baro: altitude ?? 0,
    };
  }

  function toGroup05(a, wire) {
    if (!wire) return null;
    const v = new DataView(wire.buffer, wire.byteOffset, wire.byteLength);
    const gs = v.getUint16(36, true);
    const track = v.getUint16(38, true);
    const heading = v.getUint16(64, true);
    let observation;
    if (wire.length > 74 && wire[72] === 70 && wire[73] === 49) {
      try { observation = JSON.parse(new TextDecoder().decode(wire.subarray(74))); } catch { /* old or incomplete extension */ }
    }
    return positionedTrack(a, {
      observation, surfacePosition: Boolean(wire[54] & 8),
      nonIcao: Boolean(wire[54] & 4), emitterCategory: wire[52] || null,
      altitudeReference: wire[54] & 1 ? 'gnss' : 'barometric',
      gs: gs === 65535 ? null : gs / 10,
      track: track >= 36000 ? null : track / 100,
      heading: heading >= 36000 ? null : heading / 100,
      baro_rate: number(a.vertical_rate, -32767, 32767),
      eventNs: v.getBigUint64(8, true).toString(),
      eventMask: v.getUint16(2, true),
    });
  }

  function fromPostgres(row) {
    return positionedTrack({
      hex: row.hex, flight: row.callsign, lat: row.lat, lon: row.lon,
      altitude: row.altitude, on_ground: row.surface,
    }, {
      nonIcao: row.nonIcao, emitterCategory: Number.parseInt(row.category, 16) || null,
      surfacePosition: row.surface, altitudeReference: row.surface ? null : row.gnss ? 'gnss' : 'barometric',
      eventNs: row.eventNs, gs: null, track: null, heading: null, baro_rate: null,
    });
  }

  function pollPostgres(renderer, status) {
    const abort = new AbortController();
    let timer;
    let last = {};
    const utc = value => value ? new Date(value).toISOString() : '—';
    const updateStatus = (connection, freshness) => {
      status.textContent = 'PostgreSQL · ' + connection +
        ' · Last successful check ' + utc(last.checkedAt) +
        ' · Latest committed batch loaded ' + utc(last.latestBatch) + ' · ' + freshness;
    };
    updateStatus('Connecting…', 'Waiting for positions');

    async function poll() {
      try {
        const signal = AbortSignal.any([abort.signal, AbortSignal.timeout(4500)]);
        const response = await fetch('/api/group05/postgres', {signal, cache: 'no-store'});
        const data = await response.json();
        if (abort.signal.aborted) return;
        if (!response.ok) {
          if (data.checkedAt) last = data;
          throw new Error('Database unavailable');
        }
        last = data;
        const tracks = data.tracks.map(fromPostgres).filter(Boolean);
        renderer(tracks);
        const age = (Date.parse(data.checkedAt) - Date.parse(data.latestPosition)) / 1000;
        updateStatus('Connected', tracks.length ? 'Newest position ' + age.toFixed(1) + ' s old' : 'No fresh positions');
      } catch {
        if (abort.signal.aborted) return;
        renderer([]);
        updateStatus('Unavailable', 'Waiting to reconnect');
      } finally {
        if (!abort.signal.aborted) timer = setTimeout(poll, 1000);
      }
    }

    poll();
    return {stop() { abort.abort(); clearTimeout(timer); }};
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

  let replayUrl;
  let switchFeed;
  let onReplayEnd;

  function useReplay(url, onEnd) {
    replayUrl = url;
    onReplayEnd = onEnd;
    switchFeed?.();
  }

  function connect(renderer, focusReplay) {
    const params = new URLSearchParams(location.search);
    const recorded = params.get('replay') === '1';
    const source = document.getElementById('group05-aircraft-source');
    if (source) source.value = !recorded && params.get('source') === 'postgres' ? 'postgres' : 'feed';
    const status = document.getElementById('group05-feed-status');
    let link;
    let generation = 0;
    switchFeed = () => {
      const current = ++generation;
      link?.stop();
      renderer([]);
      const replay = Boolean(replayUrl);
      if (source) source.disabled = replay || recorded;
      if (!replay && !recorded && source?.value === 'postgres') {
        link = pollPostgres(renderer, status);
        return;
      }
      let sawPosition = false;
      let ended = false;
      status.textContent = replay ? 'Connecting to replay…' : 'Connecting to track feed…';
      link = window.startLiveFeed({
        websocketUrl: replayUrl || window.group05Gateway,
        onRender(aircraft, feed) {
          if (current !== generation) return;
          const tracks = aircraft.map(a => toGroup05(a, feed.table.tracks.get(Number.parseInt(a.hex, 16))))
            .filter(Boolean);
          renderer(tracks);
          if (replay && !sawPosition && tracks.length) {
            sawPosition = true;
            focusReplay?.(tracks);
            if (ended) status.textContent = 'Replay complete';
          }
        },
        onStatus(ok, message) {
          if (current !== generation) return;
          ended = message === 'Feed ended';
          if (replay && ended && onReplayEnd) {
            onReplayEnd();
            onReplayEnd = undefined;
          }
          if (replay) status.textContent = ended ? (sawPosition ? 'Replay complete' : 'Replay complete · no decoded aircraft positions') :
            ok ? 'Recorded ADS-B replay' : 'Replay · ' + message;
          else status.textContent = (recorded ? 'Recorded ADS-B replay · ' : 'Track feed · ') + message;
          if (!ok && (message === 'Gateway disconnected' || message === 'Recovering feed...')) renderer([]);
        },
        onUnavailable() {
          if (current !== generation) return;
          status.textContent = 'Track protocol unavailable';
          renderer([]);
        },
      });
    };
    source?.addEventListener('change', switchFeed);
    switchFeed();
    return link;
  }

  window.group05Tracks = {connect, useReplay, toGroup05, fromPostgres, closestApproach, demoTraffic};
})();
