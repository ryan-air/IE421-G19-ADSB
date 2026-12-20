// One display tick per second, using only reports available by that tick.
// Times are relative to the reported collision.
export const firstSecond = -60;

export function observation(track, second) {
  const now = second * 1000;
  const sample = track.samples.findLast(([time]) => time <= now);
  if (!sample) return null;
  const [report,position,velocity,lat,lon,alt_baro,east,north,baro_rate] = sample;
  if (Math.min(position,velocity) < now - 3000 || Math.max(position,velocity) > now) return null;
  return {
    hex:track.hex, label:track.reg, report, lat, lon, alt_baro, baro_rate,
    gs:Math.hypot(east,north), track:(Math.atan2(east,north) * 180 / Math.PI + 360) % 360,
  };
}

// Compute the complete, seekable history at open. Each assessment is isolated
// from later measurements, the NTSB annotations and the other scenario.
export function replayFrames(data, evaluate) {
  const [metro,cirrus] = data.tracks;
  return Array.from({length:1-firstSecond}, (_,index) => {
    const second = firstSecond + index;
    const A = observation(metro,second);
    const B = observation(cirrus,second);
    if (!A || !B || !A.gs || !B.gs) throw Error('Incomplete flight data at T' + second);
    return {second,A,B,alert:evaluate(A,B)};
  });
}

// Illustrative N280KL response. Approximate airspeed by horizontal groundspeed
// in still air. Roll into a coordinated left turn, roll out, then hold course.
// All state here comes from the first alert, never the later Swearingen fixes.
function startTurn(initial) {
  const rad = Math.PI / 180;
  const speed = initial.gs * 1852 / 3600;
  const bank = 25 * rad, turn = 45 * rad;
  const roll = 4, level = 6;
  const maxRate = 9.80665 * Math.tan(bank) / speed;
  // Integral of g tan(bank(t)) / speed over one linear bank ramp.
  const rampAngle = -9.80665 * roll * Math.log(Math.cos(bank)) / (speed * bank);
  const duration = 2 * roll + (turn - 2 * rampAngle) / maxRate;
  const bankAt = t => bank * Math.max(0,Math.min(t / roll,1,(duration - t) / roll));
  const start = initial.track * rad;
  let course = start, lat = initial.lat * rad, lon = initial.lon * rad;
  let elapsed = 0;
  return () => {
    // Integrate along the arc at 20 Hz, publishing one state per replay tick.
    const steps = 20, distance = speed / steps / 6371008.8;
    for (let i = 0; i < steps; i++) {
      const t = elapsed + (i + .5) / steps;
      const rate = 9.80665 * Math.tan(bankAt(t)) / speed;
      const next = t + .5 / steps >= duration ? start - turn : course - rate / steps;
      const middle = (course + next) / 2;
      const dLat = distance * Math.cos(middle);
      lon += distance * Math.sin(middle) / Math.cos(lat + dLat / 2);
      lat += dLat;
      course = next;
    }
    elapsed++;
    const t = Math.min(elapsed,level);
    const baro_rate = initial.baro_rate * (1 - t / level);
    const alt_baro = initial.alt_baro + (initial.baro_rate + baro_rate) * t / 120;
    return {
      hex:initial.hex, label:initial.label, simulated:true,
      lat:lat/rad, lon:lon/rad, gs:initial.gs, track:(course/rad + 360) % 360,
      baro_rate, alt_baro, bankDeg:bankAt(elapsed)/rad
    };
  };
}

export function avoidanceFrames(recorded, evaluate) {
  let advance;
  return recorded.map(frame => {
    if (!advance) {
      if (frame.alert) advance = startTurn(frame.A);
      return frame;
    }
    const {second,B} = frame;
    const A = advance();
    return {second,A,B,alert:evaluate(A,B)};
  });
}

export function transitions(frames) {
  return frames.filter(({alert},i) => alert?.level !== frames[i-1]?.alert?.level);
}
