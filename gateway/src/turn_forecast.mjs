// Horizontal interacting multiple-model filter. Each mode tracks east and north
// position and velocity. The original three-mode replay remains reproducible.
const metresPerDegree = 60 * 1852;
const radians = Math.PI / 180;
const rates = [0, -2 * radians, 2 * radians, 0];
const transition = [[.996, .001, .001, .002], [.035, .964, 0, .001],
  [.035, 0, .964, .001], [.06, .001, .001, .938]];
const legacyTransition = [[.998,.001,.001],[.035,.965,0],[.035,0,.965]];
const position95 = [0, 18520, 7408, 3704, 1852, 926, 555.6, 185.2, 92.6, 30, 10, 3];
const legacy95 = [0, 18520, 9260, 1852, 926, 463, 185.2, 92.6, 10, 3];
const velocity95 = [0, 10, 3, 1, 0.3];

export function observationVariance(sample, velocity = false) {
  if (velocity && sample.windDerived) return 25;
  const version = sample.adsb_version;
  const modern = version === 1 || version === 2;
  let bound;
  if (velocity && (modern || version === 0)) bound = velocity95[sample.nacv];
  if (!velocity && modern) bound = position95[sample.nac_p];
  if (!velocity && version === 0) bound = legacy95[sample.nuc_p];
  return bound ? Math.max(velocity ? .25 : 9, (bound / 2.44775) ** 2) : velocity ? 2.25 : 144;
}
const dimensions = [0, 1, 2, 3];
const halfSecondNs = 500_000_000;

const matrix = (fn) => dimensions.map((i) => dimensions.map((j) => fn(i, j)));
const dot = (a, b) => a.reduce((sum, value, i) => sum + value * b[i], 0);

function dotColumn(row, right, j) {
  let entry = 0;
  for (const k of dimensions) entry += row[k] * right[k][j];
  return entry;
}

function mix(modes) {
  return modes.map((_, to) => {
    if (modes.length === 1) return modes[0];
    const probabilities = modes.length === 3 ? legacyTransition : transition;
    const incoming = modes.map(({ weight }, from) => weight * probabilities[from][to]);
    const weight = incoming.reduce((sum, value) => sum + value, 0);
    const shares = incoming.map((value) => value / weight);
    const state = dimensions.map((i) => dot(shares, modes.map((mode) => mode.state[i])));
    const cov = matrix((i, j) => modes.reduce((sum, mode, from) =>
      sum + shares[from] * (mode.cov[i][j] +
        (mode.state[i] - state[i]) * (mode.state[j] - state[j])), 0));
    return { ...modes[to], state, cov, weight };
  });
}

function propagate(mode, rate, dt, accelerating) {
  const angle = rate * dt;
  const c = Math.cos(angle);
  const s = Math.sin(angle);
  const along = rate ? s / rate : dt;
  const across = rate ? (1 - c) / rate : 0;
  const motion = [[1, 0, along, -across], [0, 1, across, along], [0, 0, c, -s], [0, 0, s, c]];
  const moved = matrix((i, j) => dotColumn(motion[i], mode.cov, j));
  const noise = [[dt ** 3 / 3, dt ** 2 / 2], [dt ** 2 / 2, dt]];
  const state = motion.map((row) => dot(row, mode.state));
  if (accelerating) {
    for (let i = 0; i < 2; i++) {
      state[i] += mode.acceleration[i] * dt * dt / 2;
      state[i + 2] += mode.acceleration[i] * dt;
    }
  }
  return {
    ...mode, state,
    cov: matrix((i, j) => dot(moved[i], motion[j]) + (i % 2 === j % 2 ? mode.processNoise * noise[i >> 1][j >> 1] : 0)),
  };
}

function advance(modes, start, end) {
  while (start < end) {
    const boundary = Math.min(end, (Math.floor(start / halfSecondNs) + 1) * halfSecondNs);
    if (start % halfSecondNs === 0) modes = mix(modes);
    modes = modes.map((mode, i) => propagate(mode, rates[i], (boundary - start) / 1e9, i === 3));
    start = boundary;
  }
  return modes;
}

function observe(modes, offset, value, noise, gate) {
  const next = modes.map(mode => {
    const { state, cov, weight } = mode;
    const a = cov[offset][offset] + noise;
    const b = cov[offset][offset + 1];
    const c = cov[offset + 1][offset];
    const d = cov[offset + 1][offset + 1] + noise;
    const det = a * d - b * c;
    const innovation = [value[0] - state[offset], value[1] - state[offset + 1]];
    const solved = [(d * innovation[0] - b * innovation[1]) / det,
      (a * innovation[1] - c * innovation[0]) / det];
    const gain = cov.map((row) => [(d * row[offset] - c * row[offset + 1]) / det,
      (a * row[offset + 1] - b * row[offset]) / det]);
    return {
      ...mode, nis: dot(innovation, solved),
      state: state.map((x, i) => x + dot(gain[i], innovation)),
      cov: matrix((i, j) => cov[i][j] - gain[i][0] * cov[offset][j] - gain[i][1] * cov[offset + 1][j]),
      logWeight: Math.log(weight) - .5 * (dot(innovation, solved) + Math.log(det)),
    };
  });
  if (gate && next.every(mode => mode.nis > gate)) return modes;
  const max = Math.max(...next.map((mode) => mode.logWeight));
  const weights = next.map((mode) => Math.exp(mode.logWeight - max));
  const sum = weights.reduce((total, weight) => total + weight, 0);
  return next.map((mode, i) => ({ ...mode, weight: weights[i] / sum }));
}

export function fitTurnFilter(start, observations, options) {
  const { processNoise = 9, surface = false, initialVariance = 144 } = options ?? {};
  // Direct two-argument research replays use the original three-mode experiment.
  const priors = surface ? [1] : options ? [.97,.01,.01,.01] : [.98,.01,.01];
  let modes = priors.map((_, i) => ({
    state: [0, 0, 0, 0], acceleration: [0, 0], processNoise,
    cov: matrix((row, col) => row === col ? [initialVariance, initialVariance, 10000, 10000][row] : 0),
    weight: priors[i],
  }));
  let previousMotion;
  for (const [time, offset, value, variance, gate] of observations) {
    const prior = advance(modes, start, time);
    modes = observe(prior, offset, value, variance ?? (offset === 0 ? 144 : 2.25), gate);
    if (offset === 2 && modes !== prior && modes.length === 4) {
      if (previousMotion) {
        const dt = (time - previousMotion.time) / 1e9;
        if (dt >= 0.5 && dt <= 6) {
          const acceleration = value.map((v, i) => Math.max(-4, Math.min(4, (v - previousMotion.value[i]) / dt)));
          modes[3].acceleration = acceleration;
        }
      }
      if (!previousMotion || time - previousMotion.time >= 500_000_000) previousMotion = { time, value };
    }
    start = time;
  }
  return { modes, time: start };
}

export function forecastTurnFilter(filter, time) {
  const modes = advance(filter.modes, filter.time, time);
  return horizontalPrediction(modes);
}

function horizontalPrediction(modes) {
  const center = [0, 1].map((axis) =>
    modes.reduce((sum, mode) => sum + mode.weight * mode.state[axis], 0));
  const covariance = center.map((x, i) => center.map((y, j) =>
    modes.reduce((sum, mode) => sum + mode.weight *
      (mode.cov[i][j] + (mode.state[i] - x) * (mode.state[j] - y)), 0)));
  return { center, covariance };
}

function turnTrackWindow(positions, velocities, nowMs) {
  const fixes = positions.filter((p) => p.timestamp >= nowMs - 20_000 && p.timestamp <= nowMs)
    .sort((a, b) => a.timestamp - b.timestamp);
  const motions = velocities.filter((v) => v.timestamp >= nowMs - 20_000 && v.timestamp <= nowMs)
    .sort((a, b) => a.timestamp - b.timestamp);
  if (fixes.length < 2 || nowMs - fixes.at(-1).timestamp > 4_000 ||
      motions.length < 2 || nowMs - motions.at(-1).timestamp > 6_000) return null;
  let first = 0;
  for (let i = 1; i < fixes.length; i++) {
    if (fixes[i].timestamp - fixes[i - 1].timestamp > 10_000) first = i;
  }
  const origin = fixes[first];
  const course = motions.filter((v) => v.timestamp >= origin.timestamp);
  if (fixes.length - first < 2 || course.length < 2) return null;
  const eastScale = metresPerDegree * Math.cos(origin.lat * radians);
  if (eastScale < 1) return null;
  return { origin, fixes: fixes.slice(first + 1), course, eastScale };
}

export function canFitTurnTrack(positions, velocities, nowMs) {
  return turnTrackWindow(positions, velocities, nowMs) !== null;
}

export function fitTurnTrack(positions, velocities, nowMs, aircraft = {}) {
  return fitTrack(positions, velocities, nowMs, aircraft);
}

// Fixed-noise three-mode model evaluated in the original gateway replay.
export function fitThreeModeTrack(positions, velocities, nowMs) {
  return fitTrack(positions, velocities, nowMs, null);
}

function fitTrack(positions, velocities, nowMs, aircraft) {
  const window = turnTrackWindow(positions, velocities, nowMs);
  if (!window) return null;
  const { origin, fixes, course, eastScale } = window;
  // Keep relative times exact on an epoch-aligned half-second grid.
  const baseMs = Math.floor(origin.timestamp / 500) * 500;
  const relativeNs = (timestamp) => Math.round((timestamp - baseMs) * 1e6);
  const observations = fixes.map(p =>
    [relativeNs(p.timestamp), 0, [(((p.lon - origin.lon + 540) % 360) - 180) * eastScale,
      (p.lat - origin.lat) * metresPerDegree], aircraft ? observationVariance(p) : 144,
      aircraft && (p.nic > 0 && p.sil > 0 ? 25 : 13.82)]);
  for (const v of course) {
    const { timestamp, speed, track } = v;
    const speedMS = speed * (1852 / 3600);
    observations.push([relativeNs(timestamp), 2, [speedMS * Math.sin(track * radians),
      speedMS * Math.cos(track * radians)], aircraft ? observationVariance(v, true) : 2.25]);
  }
  observations.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  if (!aircraft) return { ...fitTurnFilter(relativeNs(origin.timestamp), observations), origin, eastScale, baseMs };
  const categoryNoise = ({ 0xA1: 12, 0xA5: 6, 0xA6: 25, 0xA7: 20 })[aircraft.emitterCategory];
  const registryNoise = ({ 'Rotary Wing': 20, 'Light Aircraft': 12 })[aircraft.dynamicsClass];
  const processNoise = categoryNoise ?? (aircraft.emitterCategory ? 9 : registryNoise ?? 9);
  return { ...fitTurnFilter(relativeNs(origin.timestamp), observations, {
    processNoise, initialVariance: observationVariance(origin),
  }), origin, eastScale, baseMs };
}

export function turnPoint(fit, timestampMs, confidence) {
  const { center, covariance } = forecastTurnFilter(fit, Math.round((timestampMs - fit.baseMs) * 1e6));
  return mapPoint(fit, center, covariance, confidence);
}

export function turnPoints(fit, baseline, nowMs, confidence) {
  let { modes, time } = fit;
  return baseline.map((point) => {
    const end = Math.round((nowMs + point.time * 1000 - fit.baseMs) * 1e6);
    modes = advance(modes, time, end);
    time = end;
    const { center, covariance } = horizontalPrediction(modes);
    return { ...point, ...mapPoint(fit, center, covariance, confidence) };
  });
}

function mapPoint(fit, center, covariance, confidence) {
  const [[a, b], [, d]] = covariance;
  const majorVariance = (a + d + Math.hypot(a - d, 2 * b)) / 2;
  return {
    lat: fit.origin.lat + center[1] / metresPerDegree,
    lon: ((fit.origin.lon + center[0] / fit.eastScale + 540) % 360) - 180,
    radius: Math.sqrt((confidence >= .99 ? 9.210340 : 5.991465) * majorVariance),
  };
}
