import { readFileSync } from 'node:fs';
import { ProbabilityCone } from '../../gateway/src/prediction.mjs';

const cases = JSON.parse(readFileSync(0, 'utf8'));
const points = cases.map(({ trails, cutoffMs, targetMs }) =>
  trails.map((history) => {
    const aircraft = history.at(-1);
    const cone = new ProbabilityCone(
      aircraft, history, (targetMs - cutoffMs) / 1000, 0.95, cutoffMs,
    );
    const { lat, lon } = cone.getPredictionPoints().at(-1);
    return [lat, lon];
  }),
);
process.stdout.write(JSON.stringify(points));
