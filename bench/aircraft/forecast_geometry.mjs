import { latLonAltToECEF } from '../../gateway/src/prediction.mjs';
const xyz = p => latLonAltToECEF(p.lat, p.lon, p.altitude);
const axes = ['x','y','z'];
const vector = fn => Object.fromEntries(axes.map(a => [a, fn(a)]));

// Use actual timestamps for the history. Only the future truth is interpolated.
export function* windows(points) {
  let start = 0, next = -Infinity;
  for (let i = 1; i < points.length; i++) {
    const now = points[i].timestamp;
    if (now <= points[i-1].timestamp) throw Error('unordered flight');
    if (now - points[i-1].timestamp > 15000) start = i;
    while (points[start].timestamp < now-60000) start++;
    if (now < next || now-points[start].timestamp < 45000) continue;
    const history = points.slice(start, i+1);
    const middle = history.find(p => p.timestamp >= now-30000);
    const a = xyz(history[0]), b = xyz(middle), c = xyz(points[i]);
    const recent = vector(k => 1000*(c[k]-b[k])/(now-middle.timestamp));
    const change = vector(k => recent[k]-1000*(b[k]-a[k])/(middle.timestamp-history[0].timestamp));
    next = now+30000;
    let j = i+1;
    for (const horizon of [30, 60, 120]) {
      const target = now+horizon*1000;
      while (j < points.length && points[j].timestamp < target) {
        if (points[j].timestamp-points[j-1].timestamp > 15000) break;
        j++;
      }
      if (j === points.length || points[j].timestamp-points[j-1].timestamp > 15000) break;
      const left = xyz(points[j-1]), right = xyz(points[j]);
      const w = (target-points[j-1].timestamp)/(points[j].timestamp-points[j-1].timestamp);
      const truth = vector(k => left[k]+w*(right[k]-left[k]));
      const base = vector(k => c[k]+horizon*recent[k]);
      yield {history, now, horizon, truth, base, delta: vector(k => horizon*change[k])};
    }
  }
}

// Learn displacement residuals from nearby training windows. Cell membership
// uses only observed location and direction, independent of endpoint or route.
export function cell(history, horizon) {
  const end = history.at(-1);
  const prev = history.find(p => p.timestamp >= end.timestamp-30000);
  const bearing = Math.atan2((end.lon-prev.lon)*Math.cos(end.lat*Math.PI/180), end.lat-prev.lat);
  return [horizon, Math.floor(end.lat*20), Math.floor(end.lon*15),
    (Math.round(bearing*4/Math.PI)+8)%8].join('/');
}

export function matches(points, arrivals, radius = 1852) {
  const hits = new Map();
  function visits([name, lat, lon]) {
    const key = [name,lat,lon].join();
    if (!hits.has(key)) {
      const times = [];
      const scale = Math.cos(lat*Math.PI/180);
      for (const p of points) {
        const north = (p.lat-lat)*111195;
        if (Math.abs(north) > radius) continue;
        const east = (p.lon-lon)*111195*scale;
        if (east*east+north*north <= radius*radius) times.push(p.timestamp);
      }
      hits.set(key,times);
    }
    return hits.get(key);
  }
  const found = [];
  for (const [name,paths] of Object.entries(arrivals)) {
    let best = 0;
    for (const path of paths) {
      for (let i=0; i<path.length; i++) {
        let reachable = visits(path[i]);
        for (let j=i+1; j<path.length; j++) {
          // A later visit may connect even if the first visit timed out.
          reachable = visits(path[j]).filter(t =>
            reachable.some(last => t > last && t-last <= 600000));
          if (!reachable.length) break;
          best = Math.max(best,j-i+1);
        }
      }
    }
    if (best >= 3) found.push(name);
  }
  return found;
}
