// Historical overlay for the December 14 paired capture. Fixes use IQ seconds,
// latitude, longitude and feet. The RX1 forecast geometry uses the same units.
import {loadRecording} from './recordings.mjs';

const gapSeconds = 10;
const colors = {A4F110:'#6ddfff', A0B659:'#82efb3'};
const demoId = 'dec14-helicopters';
const clockHz = 12e6;

// Keep the original receiver fixes and scored windows intact for the recorded lab.
export function demoTracks(report, recovery) {
  if (JSON.stringify(recovery.inputs) !== JSON.stringify(report.inputs))
    throw Error('Recovered replies belong to a different recording.');
  const tracks = {};
  for (const [icao, track] of Object.entries(report.tracks)) {
    const replies = recovery.tracks[icao];
    if (!replies?.length || replies.some(r => r.payload.slice(2,8) !== icao))
      throw Error('Missing or mismatched helicopter replies for ' + icao);
    const fixes = replies.filter(r => r.position).map(r => [r.tick / clockHz, ...r.position]);
    tracks[icao] = {...track, recovered:replies, fixes:[...track.fixes, ...fixes].sort((a,b) => a[0] - b[0])};
  }
  return tracks;
}

export function trackSegments(fixes) {
  const segments = [];
  for (const fix of fixes) {
    const last = segments.at(-1);
    if (!last || fix[0] - last.at(-1)[0] > gapSeconds) segments.push([fix]);
    else last.push(fix);
  }
  return segments;
}

export function replyPosition(fixes, seconds) {
  const index = fixes.findIndex(f => f[0] >= seconds);
  if (index < 0) return null;
  const next = fixes[index];
  if (next[0] === seconds) return next.slice(1);
  const prev = fixes[index - 1];
  if (!prev || next[0] - prev[0] > gapSeconds) return null;
  const t = (seconds - prev[0]) / (next[0] - prev[0]);
  return next.slice(1).map((v,i) => prev[i+1] + t * (v - prev[i+1]));
}

export function mapEvents(track) {
  const events = [];
  function addReply(kind, reply) {
    const seconds = reply.tick / clockHz;
    let position = replyPosition(track.fixes, seconds);
    let location = reply.position ? 'decoded position' : 'interpolated position';
    if (!position) {
      // Never draw a line across a gap. Anchor the marker to a recent fix if available.
      const last = track.fixes.findLast(f => f[0] < seconds);
      if (last && seconds - last[0] <= 5) {
        position = last.slice(1);
        const age = seconds - last[0];
        location = 'last fix ' + (age < .001 ? 'under 1 ms' : age.toFixed(2) + ' s') + ' earlier';
      } else location = 'no nearby fix';
    }
    events.push({kind, seconds, reply, position, location});
  }
  for (const trial of track.kalman.find(r => r.receiver === 'RX1').trials) {
    events.push({kind:'forecast', seconds:trial.cutoffMs / 1000, trial});
  }
  for (const row of track.trials) {
    for (const reply of row.additions ?? []) addReply('equal', reply);
    for (const reply of row.weighted?.added ?? []) addReply('weighted', reply);
  }
  for (const reply of track.recovered ?? []) {
    if (reply.weights.includes('1:1')) addReply('equal', reply);
    else addReply('weighted', {...reply, paths:reply.weights});
  }
  return events;
}

export function playbackTime(seconds, start, end, loop) {
  if (loop && seconds >= end && end > start) return start + (seconds - start) % (end - start);
  return Math.max(start, Math.min(seconds, end));
}

export function visibleAt(event, seconds) {
  return seconds === null || (event.seconds <= seconds &&
    (event.kind !== 'forecast' || seconds < event.trial.targetMs / 1000));
}

export function bindHelicopterMap(viewer, launcher) {
  const el = name => document.getElementById('helicopter-' + name);
  const select = el('event'), detail = el('detail'), panel = el('demo');
  const ui = document.getElementById('group05-map-ui');
  const C = Cesium;
  const color = css => C.Color.fromCssColorString(css);
  const position = ([lat,lon,ft]) => C.Cartesian3.fromDegrees(lon, lat, ft * .3048);
  const dot = (size, fill) => ({pixelSize:size, color:color(fill), outlineColor:C.Color.BLACK,
    outlineWidth:2, disableDepthTestDistance:Infinity});
  const label = (text, fill, offset) => ({text, font:'bold 14px sans-serif', fillColor:color(fill),
    pixelOffset:new C.Cartesian2(0,offset), showBackground:true, disableDepthTestDistance:Infinity});
  let source, previousShow, previousCamera, previousTracked, allPoints, events, selection, stopWatchingLayers;
  const timeline = el('time'), play = el('play'), loop = el('loop'), clock = el('clock');
  let tracks, start, end, seconds = null, frame = null, originMs, originSeconds, rate = 1;
  const otherLayers = new Map();
  function hideOtherLayer(collection, layer) {
    if (layer === source) return;
    otherLayers.set(layer, layer.show);
    layer.show = false;
  }
  const overview = 'RX1 forecasts look six seconds ahead. Track lines break at gaps over 10 s. In gaps, replies mark the last fix up to 5 s earlier.';
  const replayNote = 'Forecasts appear for their six-second horizon. Extra replies stay marked as the recording advances.';
  function drawTime(time) {
    seconds = time;
    const counts = new Map();
    for (const event of events) {
      const visible = visibleAt(event, time);
      for (const entity of event.entities) entity.show = visible;
      if (visible && event.kind !== 'forecast') counts.set(event.callsign, (counts.get(event.callsign) ?? 0) + 1);
    }
    for (const track of tracks) {
      let latest;
      for (const part of track.parts) {
        const next = time === null ? -1 : part.fixes.findIndex(f => f[0] > time);
        const n = next < 0 ? part.fixes.length : next;
        if (part.shown !== n) {
          if (part.entity.polyline && n >= 2) part.entity.polyline.positions = part.positions.slice(0,n);
          part.entity.show = n >= (part.entity.polyline ? 2 : 1);
          part.shown = n;
        }
        if (n) latest = {time:part.fixes[n-1][0], position:part.positions[n-1]};
      }
      track.marker.show = Boolean(latest && (time === null || time - latest.time <= gapSeconds));
      if (latest) track.marker.position = latest.position;
      const n = counts.get(track.callsign) ?? 0;
      track.count.textContent = '+' + n + (n === 1 ? ' reply' : ' replies');
    }
    const cursor = time ?? start;
    timeline.value = cursor;
    clock.textContent = cursor.toFixed(1) + (time === null ? '–' : ' / ') + end.toFixed(1) + ' s';
    timeline.setAttribute('aria-valuetext', cursor.toFixed(1) + ' seconds into recording');
    viewer.scene.requestRender();
  }

  function pause() {
    if (frame !== null) cancelAnimationFrame(frame);
    frame = null;
    play.textContent = 'Play';
  }
  function anchorClock(time, now = performance.now()) {
    originMs = now;
    originSeconds = time;
  }
  function sourceTime(now) {
    return originSeconds + Math.max(0, now - originMs) * rate / 1000;
  }
  function tick(now) {
    const elapsed = sourceTime(now);
    const time = playbackTime(elapsed, start, end, loop.checked);
    if (loop.checked && elapsed >= end) anchorClock(time, now);
    if (time === end || Math.abs(time - seconds) >= .05) drawTime(time);
    if (time === end) pause();
    else frame = requestAnimationFrame(tick);
  }
  function clearInspection() {
    viewer.selectedEntity = undefined;
    inspect(null, false);
    detail.textContent = replayNote;
  }
  play.onclick = () => {
    if (frame !== null) {
      drawTime(playbackTime(sourceTime(performance.now()), start, end, loop.checked));
      pause();
      return;
    }
    if (seconds === null || select.value !== '') focus(allPoints, 2500);
    drawTime(seconds === null || seconds >= end ? start : seconds);
    clearInspection();
    anchorClock(seconds);
    play.textContent = 'Pause';
    frame = requestAnimationFrame(tick);
  };
  const speed = el('speed');
  speed.onchange = () => {
    if (frame !== null) {
      const now = performance.now();
      const time = playbackTime(sourceTime(now), start, end, loop.checked);
      drawTime(time);
      anchorClock(time, now);
      if (time === end) pause();
    }
    rate = Number(speed.value);
  };
  timeline.oninput = () => {
    if (seconds === null) focus(allPoints, 2500);
    drawTime(Number(timeline.value));
    anchorClock(seconds);
    clearInspection();
  };
  function focus(points, minimumRange) {
    const sphere = C.BoundingSphere.fromPoints(points);
    viewer.camera.flyToBoundingSphere(sphere, {duration:.45, offset:
      new C.HeadingPitchRange(0, -Math.PI / 2, Math.max(minimumRange, sphere.radius * 3.6))});
  }
  function inspect(index, moveCamera = true) {
    select.value = index == null ? '' : String(index);
    if (selection) source.entities.remove(selection);
    selection = undefined;
    const event = events[index];
    for (const track of tracks) track.marker.label.show = !event?.reply || track.callsign !== event.callsign;
    if (!event) {
      detail.textContent = overview;
      if (moveCamera) focus(allPoints, 2500);
      return;
    }
    const {kind, seconds:eventTime, callsign, trial, reply} = event;
    let anchor;
    if (kind === 'forecast') {
      if (seconds !== null && seconds < trial.targetMs / 1000) {
        detail.textContent = callsign + ' · RX1 six-second forecast at ' + eventTime.toFixed(3) + ' s.';
        if (moveCamera) focus([...trial.map.constantVelocity, ...trial.map.turnAware].map(position), 540);
        return;
      }
      anchor = position(trial.map.reference);
      const errors = ['constantVelocityErrorM','turnAwareErrorM'].map(k => trial[k]?.toFixed(1) ?? 'unavailable');
      detail.textContent = callsign + ' · RX1 forecast at ' + eventTime.toFixed(3) + ' s. Six-second errors: constant velocity ' +
        errors[0] + ' m, turn-aware ' + (trial.turnAwareErrorM === undefined ? 'unavailable' : errors[1] + ' m') + '. Green dot marks the later recorded fix.';
      if (moveCamera) focus([...trial.map.constantVelocity, ...trial.map.turnAware, trial.map.reference].map(position), 540);
    } else {
      detail.textContent = callsign + ' · ' + eventTime.toFixed(6) + ' s · ' +
        (kind === 'weighted' ? 'RX1:RX2 weights ' + reply.paths.join(', ') : 'Equal-weight addition') +
        ' · ' + reply.payload + ' · ' + event.location + '.';
      if (!event.position) return;
      anchor = position(event.position);
      if (moveCamera) focus([anchor], 850);
    }
    selection = source.entities.add({position:anchor, label:label(kind === 'forecast' ? 'Recorded fix' : callsign + ' · ' + eventTime.toFixed(3) + ' s', '#ffffff', -25)});
    if (kind === 'forecast') selection.label.pixelOffset = new C.Cartesian2(0,-19);
    if (kind === 'forecast') selection.point = dot(6,'#99ff9f');
  }

  function render(report) {
    allPoints = [];
    events = [];
    tracks = [];
    for (const [icao, track] of Object.entries(report.tracks)) {
      const ink = colors[icao], {callsign, fixes} = track;
      const points = fixes.map(f => position(f.slice(1)));
      allPoints.push(...points);
      const parts = [];
      for (const segment of trackSegments(fixes)) {
        const positions = segment.map(f => position(f.slice(1)));
        const entity = source.entities.add(positions.length === 1 ? {position:positions[0], point:dot(5,ink)}
          : {polyline:{positions, width:4, material:color(ink)}});
        parts.push({fixes:segment, positions, entity, shown:positions.length});
      }
      const marker = source.entities.add({position:points.at(-1), point:dot(9,ink), label:label(callsign,ink,-18)});
      const entries = mapEvents(track);
      const trackRow = document.createElement('div');
      const name = document.createElement('strong'), count = document.createElement('span');
      name.textContent = callsign;
      name.style.color = ink;
      tracks.push({callsign, parts, marker, count});
      trackRow.append(name, count);
      el('tracks').append(trackRow);
      for (const event of entries) events.push({...event, callsign, entities:[]});
    }
    events.sort((a,b) => a.seconds - b.seconds);
    el('total').textContent = events.filter(e => e.reply).length + ' extra replies';
    for (const [i,e] of events.entries()) {
      const name = e.kind === 'forecast' ? '6 s forecast' : e.kind === 'weighted' ? 'Unequal-weight reply' : 'Equal-weight reply';
      // Successive position and velocity broadcasts can fall in the same millisecond.
      const sameMs = other => other?.callsign === e.callsign && other.seconds.toFixed(3) === e.seconds.toFixed(3);
      const time = e.seconds.toFixed(sameMs(events[i-1]) || sameMs(events[i+1]) ? 6 : 3);
      select.add(new Option(e.callsign + ' · ' + time + ' s · ' + name, i));
      const tagged = spec => e.entities.push(source.entities.add({...spec, name:e.callsign + ' · ' + name, properties:{helicopterEvent:i}}));
      if (e.kind === 'forecast') {
        for (const [model, css] of [['constantVelocity','#ffffff'], ['turnAware','#edb9ff']]) {
          const positions = e.trial.map[model].map(position);
          if (!positions.length) continue;
          const turn = model === 'turnAware';
          const material = turn ? new C.PolylineDashMaterialProperty({color:color(css), dashLength:8}) : color(css);
          tagged({polyline:{positions, width:turn ? 3 : 5, material}, position:positions.at(-1), point:dot(turn ? 6 : 10,css)});
        }
      } else if (e.position) {
        const unequal = e.kind === 'weighted';
        tagged({position:position(e.position), ...(unequal ? {label:{text:'◆', font:'bold 21px sans-serif',
          fillColor:color('#ffd557'), outlineColor:C.Color.BLACK, outlineWidth:3,
          style:C.LabelStyle.FILL_AND_OUTLINE, disableDepthTestDistance:Infinity}} : {point:dot(8,'#ffa679')})});
      }
    }
    start = Math.min(...tracks.map(t => t.parts[0].fixes[0][0]));
    end = Math.max(...tracks.map(t => t.parts.at(-1).fixes.at(-1)[0]));
    timeline.min = start;
    timeline.max = end;
    drawTime(null);
  }

  function setUrl(active) {
    const url = new URL(location.href);
    if (active) url.searchParams.set('demo','helicopters');
    else url.searchParams.delete('demo');
    history.replaceState(null,'',url);
  }
  async function open() {
    if (source || launcher.disabled) return;
    launcher.disabled = true;
    try {
      const [report, response] = await Promise.all([
        loadRecording(demoId), fetch(new URL('dec14-geometry.json', import.meta.url))
      ]);
      if (!response.ok) throw Error('Could not load the recovered helicopter replies.');
      const combined = {...report, tracks:demoTracks(report, await response.json())};
      previousShow = viewer.entities.show;
      const camera = viewer.camera;
      previousCamera = {destination:C.Cartesian3.clone(camera.positionWC), orientation:{
        heading:camera.heading, pitch:camera.pitch, roll:camera.roll}};
      source = new C.CustomDataSource(demoId);
      await viewer.dataSources.add(source);
      render(combined);
      previousTracked = viewer.trackedEntity;
      viewer.selectedEntity = undefined;
      viewer.trackedEntity = undefined;
      for (let i = 0; i < viewer.dataSources.length; i++) hideOtherLayer(viewer.dataSources, viewer.dataSources.get(i));
      stopWatchingLayers = viewer.dataSources.dataSourceAdded.addEventListener(hideOtherLayer);
      viewer.entities.show = false;
      panel.hidden = false;
      ui.classList.add('helicopter-mode');
      viewer.resize();
      setUrl(true);
      inspect(null);
    } catch (error) {
      close();
      launcher.textContent = 'Retry helicopter demo';
      launcher.title = error.message;
      detail.textContent = 'Could not open the helicopter pass. ' + error.message;
    } finally {
      launcher.disabled = false;
    }
  }
  function close() {
    pause();
    seconds = null;
    if (source) {
      stopWatchingLayers?.();
      stopWatchingLayers = undefined;
      for (const [layer, show] of otherLayers) {
        if (viewer.dataSources.contains(layer)) layer.show = show;
      }
      otherLayers.clear();
      viewer.selectedEntity = undefined;
      viewer.dataSources.remove(source,true);
      viewer.entities.show = previousShow;
      viewer.camera.flyTo({...previousCamera, duration:.45});
      viewer.trackedEntity = previousTracked;
    }
    source = selection = undefined;
    el('tracks').replaceChildren();
    select.length = 1;
    panel.hidden = true;
    ui.classList.remove('helicopter-mode');
    viewer.resize();
    setUrl(false);
  }
  viewer.selectedEntityChanged.addEventListener(entity => {
    const i = entity?.properties?.helicopterEvent?.getValue();
    if (source && Number.isInteger(i)) {
      pause();
      inspect(i, false);
    }
  });
  function navigate(index) {
    pause();
    viewer.selectedEntity = undefined;
    if (index === null) drawTime(null);
    else if (seconds !== null) drawTime(events[index].seconds);
    inspect(index);
  }
  select.onchange = () => navigate(select.value === '' ? null : Number(select.value));
  el('overview').onclick = () => navigate(null);
  el('next').onclick = () => {
    if (seconds !== null && select.value === '') {
      const next = events.findIndex(e => e.seconds > seconds);
      navigate(next < 0 ? 0 : next);
    } else navigate(select.selectedIndex % events.length);
  };
  el('close').onclick = () => { close(); launcher.focus(); };
  launcher.onclick = open;
  launcher.disabled = false;
  if (new URLSearchParams(location.search).get('demo') === 'helicopters') open();
}
