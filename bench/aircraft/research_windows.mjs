// Output aggregate geometry and numerical features. Endpoint labels never enter features.
import { readFileSync, writeFileSync } from 'node:fs';
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { once } from 'node:events';
import { windows, matches, cell } from './forecast_geometry.mjs';
import { ProbabilityCone, latLonAltToECEF } from '../../gateway/src/prediction.mjs';

const xyz = p => latLonAltToECEF(p.lat,p.lon,p.altitude);
const axes = ['x','y','z'];
const subtract = (a,b) => axes.map(k=>a[k]-b[k]);
const day = 86400000;

export function runway(points, ends, arriving) {
  const p = arriving ? points.at(-1) : points[0];
  if (!p) return 'unknown';
  const q = (arriving ? [...points].reverse() : points).find(
    v=>Math.abs(v.timestamp-p.timestamp)>=20000);
  if (!q || Math.abs(q.timestamp-p.timestamp)>35000) return 'unknown';
  const scale = 111195*Math.cos(p.lat*Math.PI/180);
  const sign = arriving ? -1 : 1;
  const x = sign*(q.lon-p.lon)*scale, y = sign*(q.lat-p.lat)*111195;
  if (Math.hypot(x,y)<400) return 'unknown';
  const aligned = ends.filter(([,lat,lon,degrees])=>{
    const angle = degrees*Math.PI/180;
    const dx = (p.lon-lon)*scale, dy = (p.lat-lat)*111195;
    return Math.hypot(dx,dy)<=6000 && Math.abs(dx*Math.cos(angle)-dy*Math.sin(angle))<=300
      && (x*Math.sin(angle)+y*Math.cos(angle))/Math.hypot(x,y)>=Math.cos(Math.PI/12);
  });
  const directions = new Set(aligned.map(r=>r[0].slice(0,2)));
  if (aligned.length===1) return aligned[0][0];
  if (directions.size===1) return [...directions][0]+'-parallel';
  return aligned.length ? 'ambiguous' : 'unknown';
}

export function sequence(history) {
  const out = [];
  for (let i=0;i<4;i++) {
    const a = history[Math.floor(i*(history.length-1)/4)];
    const b = history[Math.floor((i+1)*(history.length-1)/4)];
    const dt = (b.timestamp-a.timestamp)/1000;
    out.push(...subtract(xyz(b),xyz(a)).map(x=>dt ? x/dt : 0));
  }
  return out;
}

export function forecastAt(cone, horizon) {
  const prediction = cone.predictions.find(p => p.time === horizon);
  if (!prediction) throw Error('missing forecast at ' + horizon + ' seconds');
  return prediction;
}

async function run(origin,geometry,summary) {
  const routes = JSON.parse(readFileSync(geometry));
  const cutoff=Number(BigInt(origin)/1000000n)+4*day;
  const groups = ['ORD-climb','ORD-descent','MDW-climb','MDW-descent'];
  const labels = Object.values(routes).flatMap(r=>Object.keys(r.arrivals));
  const stats = {groups,labels,segments:{},excluded:0,used:0,geometry:{},bounds:[90,-90,180,-180]};
  const addresses = new Set(), ids = new Set();
  const cells = new Map();
  let id=0;
  for await (const line of createInterface({input:process.stdin})) {
    const f = JSON.parse(line);
    const group = groups.indexOf(f.group);
    if (group<0 || ids.has(f.id) || !/^[a-f0-9]{6}$/i.test(f.icao)) throw Error('bad segment');
    ids.add(f.id);
    const address = parseInt(f.icao,16);
    addresses.add(address);
    for (const p of f.points) {
      if (!Number.isInteger(p.nac) || p.nac<0 || p.nac>11) throw Error('invalid NACp');
      const b=stats.bounds;
      b[0]=Math.min(b[0],p.lat); b[1]=Math.max(b[1],p.lat);
      b[2]=Math.min(b[2],p.lon); b[3]=Math.max(b[3],p.lon);
    }
    const split = f.end<=cutoff-day ? 0 : f.start>=cutoff-day && f.end<=cutoff ? 1 :
      f.start>=cutoff && f.end<=cutoff+day ? 2 : -1;
    if (split<0) {stats.excluded++; continue;}
    const airport = routes[f.group.slice(0,3)];
    const arriving = group%2===1;
    const names = arriving ? matches(f.points,airport.arrivals) : [];
    const star = names.length===1 ? labels.indexOf(names[0])+1 : names.length ? -1 : 0;
    const direction = runway(f.points,airport.ends,arriving);
    const key = [split,f.group,direction,star].join('/');
    stats.geometry[key]=(stats.geometry[key]??0)+1;
    const counts = stats.segments[split] ??= {total:0,usable:0};
    counts.total++;
    id++;
    let previous,cone,features,used=false;
    const output = [];
    for (const w of windows(f.points)) {
      const {history,now,horizon,truth,base,delta} = w;
      const p = history.at(-1);
      if (previous!==now) {
        cone = new ProbabilityCone(p,history,120,.95,now);
        features=sequence(history);
        previous=now;
      }
      const pred=forecastAt(cone, horizon);
      const bin=cell(history,horizon);
      if (!cells.has(bin)) cells.set(bin,cells.size);
      output.push(split,id,address,group,star,horizon,p.nac,p.lat,p.lon,p.altitude,
        ...features,...axes.map(k=>delta[k]),...subtract(pred.position,base),
        ...subtract(truth,base),pred.radius*Math.sqrt(cone.chiSquared),cells.get(bin));
      used=true;
    }
    if (used) {counts.usable++;stats.used++;}
    if (!process.stdout.write(Buffer.from(new Float32Array(output).buffer))) await once(process.stdout,'drain');
  }
  if (!stats.used) throw Error('no eligible windows');
  writeFileSync(summary,JSON.stringify({...stats,addresses:addresses.size},null,2));
}

if (import.meta.url===pathToFileURL(process.argv[1]).href) await run(...process.argv.slice(2));
