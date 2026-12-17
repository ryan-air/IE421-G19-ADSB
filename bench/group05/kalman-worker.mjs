import { sixSecondForecasts } from './gateway/six_second_forecast.mjs';

self.onmessage = ({ data: { tracks, nowMs } }) => {
  const forecasts = tracks.map(entry => sixSecondForecasts(entry, nowMs).map(path =>
    path?.every(({ lat, lon, altitude, radius }) =>
      [lat, lon, altitude, radius].every(Number.isFinite) && radius > 0) ? path : null));
  self.postMessage(forecasts);
};
