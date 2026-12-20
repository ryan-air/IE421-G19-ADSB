// Offline position outages on Chicago segments from research_tracks.py.
// Coordinates use a local tangent approximation only for short turn estimates.
import {createReadStream} from 'node:fs';
import {createGunzip} from 'node:zlib';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';
import {ProbabilityCone, latLonAltToECEF} from '../../gateway/src/prediction.mjs';

const rad = Math.PI / 180;
const xyz = p => latLonAltToECEF(p.lat,p.lon,p.altitude);
const dist = (a,b) => Math.hypot(a.x-b.x,a.y-b.y,a.z-b.z);
export const wrap = d => ((d+180)%360+360)%360-180;
const lines = path => createInterface({input:createReadStream(path).pipe(createGunzip())});

export function bracket(points, t) {
  let lo=0, hi=points.length;
  while (lo<hi) {
    const mid=(lo+hi)>>1;
    if (points[mid].timestamp<t) lo=mid+1;
    else hi=mid;
  }
  const a=points[lo-1], b=points[lo];
  if (b?.timestamp===t) return b;
  if (!a || !b || b.timestamp-a.timestamp>3000) return null;
  const w=(t-a.timestamp)/(b.timestamp-a.timestamp);
  const lerp=k=>a[k]+w*(b[k]-a[k]);
  return {lat:lerp('lat'),lon:lerp('lon'),altitude:lerp('altitude'),timestamp:t};
}

function bearing(a,b) {
  if (a.lat===b.lat && a.lon===b.lon) return NaN;
  return Math.atan2((b.lon-a.lon)*Math.cos(a.lat*rad),b.lat-a.lat)/rad;
}

export function latest(records,t,age) {
  let lo=0, hi=records.length;
  while (lo<hi) {
    const mid=(lo+hi)>>1;
    if (records[mid][0]<=t) lo=mid+1;
    else hi=mid;
  }
  const row=records[lo-1];
  return row && t-row[0]<=age ? row : null;
}

// Continue a turn for at most 10 s, then coast along the resulting tangent.
export function project(a,b,rate,h,tangent=false) {
  const seconds=(b.timestamp-a.timestamp)/1000;
  let east=(b.lon-a.lon)/seconds*Math.cos(b.lat*rad);
  let north=(b.lat-a.lat)/seconds;
  const turn=Math.min(h,10), w=rate*rad, angle=w*turn;
  if (tangent && w) {
    // The observed chord averages velocity over the previous interval.
    const half=w*seconds/2;
    const scale=half/Math.sin(half);
    const c=scale*Math.cos(half), s=scale*Math.sin(half);
    [east,north]=[c*east+s*north,c*north-s*east];
  }
  const x=(w ? Math.sin(angle)/w : turn)+(h-turn)*Math.cos(angle);
  const y=(w ? (1-Math.cos(angle))/w : 0)+(h-turn)*Math.sin(angle);
  return xyz({lat:b.lat+north*x-east*y,lon:b.lon+(east*x+north*y)/Math.cos(b.lat*rad),
    altitude:b.altitude+h*(b.altitude-a.altitude)/seconds});
}

export function* evaluate(f,compare=false,allOrigins=false,labelsOnly=false) {
  const points=f.points;
  // Validate before binary searches, including their future label endpoints.
  for (const [i,p] of points.entries()) {
    if (![p.timestamp,p.lat,p.lon,p.altitude].every(Number.isFinite) ||
        Math.abs(p.lat)>90 || Math.abs(p.lon)>180) throw Error('invalid point');
    if (i && p.timestamp<=points[i-1].timestamp) throw Error('unordered flight');
  }
  let next=-Infinity, start=0;
  for (let i=1;i<points.length;i++) {
    const b=points[i], now=b.timestamp;
    if (now-points[i-1].timestamp>3000) start=i;
    while (points[start].timestamp<now-60000) start++;
    if (now<next || now-points[start].timestamp<20000) continue;
    if (!allOrigins) next=now+10000;
    const a=bracket(points,now-5000), prev=bracket(points,now-10000);
    const track=latest(f[19],now,3000), old=latest(f[19],now-5000,3000);
    const selected=latest(f[29],now,10000);
    const geometric=wrap(bearing(a,b)-bearing(prev,a))/5;
    const posRate=Number.isFinite(geometric) ? geometric : null;
    const direct=track && old ? wrap(track[1]-old[1])*1000/(track[0]-old[0]) : null;
    const rate=direct ?? posRate;
    const alert=Math.abs(rate)>=1;
    // Compare selected-heading changes only, never magnetic heading to true track.
    const past=latest(f[29],now-10000,10000);
    const intent=selected && past && selected[0]>past[0] ?
      Math.abs(wrap(selected[1]-past[1]))>=15 : null;
    const hist=points.slice(start,i+1);
    const row={id:f.id,icao:f.icao,group:f.group,now,posRate,direct,intent,
      quality:track?.[2]??null,gaps:{}};
    if (compare) row.tangent={};
    const p5=bracket(points,now+5000), p10=bracket(points,now+10000), p15=bracket(points,now+15000);
    if (p5 && p10 && p15) {
      const delta=wrap(bearing(p10,p15)-bearing(b,p5));
      if (Number.isFinite(delta)) row.turn=Math.abs(delta)>=15;
      else row.undefinedBearing=true;
    }
    if (labelsOnly) { yield row; continue; }
    for (const length of [20,60]) {
      const cone=new ProbabilityCone(b,hist,length,.95,now);
      for (const h of length===20 ? [1,2,5,10,20] : [30,60]) {
        const end=bracket(points,now+h*1000);
        if (!end) continue;
        const pred=cone.predictions.find(p=>p.time===h);
        if (!pred) throw Error('missing gateway horizon');
        const truth=xyz(end);
        const velocity=project(a,b,0,h);
        const coast=alert && Math.abs(rate)<=6 ? project(a,b,rate,h) : velocity;
        if (compare) {
          const endpoint=alert && Math.abs(rate)<=6 ? project(a,b,rate,h,true) : velocity;
          row.tangent[h]=dist(endpoint,truth);
        }
        row.gaps[h]=[dist(xyz(b),truth),dist(velocity,truth),dist(pred.position,truth),
          dist(coast,truth),pred.radius*Math.sqrt(cone.chiSquared)];
      }
    }
    yield row;
  }
}

export function evidenceRow(line,last) {
  const fields=line.trim().split(/\s+/);
  const [k,t,tc,angle,q]=fields.map(Number);
  if (fields.length!==5 || !Number.isInteger(k) || k<0 || k>0xffffff ||
      !Number.isFinite(t) || t<last || ![19,29].includes(tc) ||
      !(angle>=0 && angle<360) || !Number.isInteger(q) || q<0 ||
      q>(tc===19 ? 7 : 0)) throw Error('invalid sidecar');
  return [k,t,tc,angle,q];
}

async function main(tracks,sidecar,cut) {
  if (!Number.isFinite(cut)) throw Error('expected cutoff in ms');
  const byId=new Map(), ids=new Set();
  for await (const line of lines(tracks)) {
    const f=JSON.parse(line);
    if (![f.start,f.end].every(Number.isFinite) || f.end<f.start) throw Error('bad times');
    if (f.start<cut || f.end>cut+86400000) continue;
    if (typeof f.id!=='string' || !f.id || typeof f.icao!=='string' ||
        !/^[0-9A-F]{6}$/i.test(f.icao) || ids.has(f.id) || !f.points.length ||
        f.points.some(p=>!(p.timestamp>=f.start && p.timestamp<=f.end &&
          [p.lat,p.lon,p.altitude].every(Number.isFinite)))) throw Error('bad segment');
    ids.add(f.id);
    const k=parseInt(f.icao,16);
    if (!byId.has(k)) byId.set(k,[]);
    byId.get(k).push({...f,19:[],29:[]});
  }
  let last=-Infinity, joined=0;
  for await (const line of lines(sidecar)) {
    const [k,t,tc,angle,q]=evidenceRow(line,last);
    last=t;
    for (const f of byId.get(k)??[]) if (t>=f.start && t<=f.end) {
      f[tc].push([t,angle,q]);
      joined++;
    }
  }
  if (!joined) throw Error('empty evidence join');
  for (const flights of byId.values()) for (const f of flights)
    for (const row of evaluate(f,process.argv[5]==="--tangent",["--dense","--labels"].includes(process.argv[5]),process.argv[5]==="--labels")) console.log(JSON.stringify(row));
}
if (process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href)
  await main(process.argv[2],process.argv[3],Number(process.argv[4]));
