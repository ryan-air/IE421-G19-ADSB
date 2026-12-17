import { sixSecondForecasts } from './gateway/six_second_forecast.mjs';
import { airborneOutlook, surfacePath, verticalState } from './gateway/flight_models.mjs';

self.onmessage = ({ data: { tracks, nowMs } }) => {
  self.postMessage(tracks.map(entry => {
    const vertical = entry.aircraft.on_ground ? null : verticalState(entry, nowMs);
    const paths = entry.aircraft.on_ground ? [null, null, surfacePath(entry, nowMs)] : sixSecondForecasts(entry, nowMs, vertical);
    const forecasts = paths.map(path => path?.every(({ lat, lon, altitude, radius }) =>
      [lat, lon, altitude, radius].every(Number.isFinite) && radius > 0) ? path : null);
    const outlook = forecasts[0] ? airborneOutlook(entry, nowMs, vertical, forecasts) : null;
    return { forecasts, outlook };
  }));
};
