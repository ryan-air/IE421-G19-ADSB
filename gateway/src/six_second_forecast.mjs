// Six-second horizontal map forecasts, with observed containment on RX1 replays.
import { ProbabilityCone } from './prediction.mjs';
import { fitTurnTrack, turnPoints } from './turn_forecast.mjs';

import { projectedHeight, verticalState } from './flight_models.mjs';

export const radiusM = 100;
const horizonS = 6;
const confidence = 0.95;

// Counts of endpoints within 100 m / eligible endpoints, by filter and recent
// course change. Regenerate with core/bench/score_endpoint_probability.mjs.
const counts = {
  lower: [[1223, 1231], [1219, 1222]],
  higher: [[35, 63], [55, 63]],
};

export function courseCohort(positions, velocities, nowMs) {
  if (positions.length < 2 || positions[0].timestamp < nowMs - 20_000 ||
      nowMs - positions.at(-1).timestamp > 4000) return null;
  const recent = velocities.filter(v => v.timestamp >= nowMs - 6000 && v.timestamp <= nowMs);
  const first = recent[0];
  const last = recent.at(-1);
  if (!first || last.timestamp - first.timestamp < 3000 ||
      Math.min(first.speed, last.speed) * 1852 / 3600 < 35) return null;
  const change = Math.abs(((last.track - first.track + 540) % 360) - 180);
  return change * 1000 / (last.timestamp - first.timestamp) >= 0.8 ? 'higher' : 'lower';
}

export function sixSecondForecasts(entry, nowMs, vertical = verticalState(entry, nowMs)) {
  const { aircraft, positions, velocities } = entry;
  const fixes = positions.filter(p => p.timestamp >= nowMs - 20_000 && p.timestamp <= nowMs);
  const comparable = fixes.map(p => {
    if (!p.altitudeReference || p.altitudeReference === vertical?.reference) return p;
    const delta = vertical?.diffFt;
    return { ...p, altitude: Number.isFinite(delta)
      ? p.altitude + (vertical.reference === 'gnss' ? delta : -delta) : aircraft.altitude };
  });
  const baseline = new ProbabilityCone(aircraft, comparable, horizonS, confidence, nowMs).getPredictionPoints();
  const fit = fitTurnTrack(fixes, velocities, nowMs, aircraft);
  const paths = [baseline, fit ? turnPoints(fit, baseline, nowMs, confidence) : null];
  const cohort = courseCohort(fixes, velocities, nowMs);
  for (const [index, path] of paths.entries()) {
    if (!path) continue;
    if (vertical?.reference) for (const point of path) point.altitude = projectedHeight(aircraft, vertical, nowMs, point.time).altitude;
    const [hits, trials] = counts[cohort]?.[index] ?? [0, 0];
    path.at(-1).horizontalContainment = trials >= 30 && !velocities.some(v => v.windDerived)
      ? { radiusM, horizonS, probability: hits / trials, hits, trials, cohort }
      : null;
  }
  return paths;
}
