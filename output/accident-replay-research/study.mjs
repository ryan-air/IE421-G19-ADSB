// Offline geometry experiment on CEN21FA215. No network or clock dependencies.
// From this checkout, Node 22+. Optionally pass the repository root as argv[2].
import fs from 'node:fs';
import path from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';
import assert from 'node:assert/strict';
const here = path.dirname(fileURLToPath(import.meta.url));
const repo = process.argv[2] || path.resolve(here, '../..');
globalThis.window = {};
await import(pathToFileURL(path.join(repo, 'bench/group05/track-adapter.js')));
const {closestApproach} = window.group05Tracks;
const reg = ['N280KL','N416DJ'];
const reports = fs.readFileSync(path.join(here,'centennial.csv'),'utf8').trim().split(/\r?\n/).slice(1).map(line=>{
  const [time,position,velocity,id,hex,link,lat,lon,z,e,n,u,src] = line.split(',');
  return {time:+time,position:+position,velocity:+velocity,id,hex,link,lat:+lat,lon:+lon,z:+z,e:+e,n:+n,u:+u,src};
});
for (const r of reports) assert(Math.max(r.position,r.velocity)<=r.time && r.time<0);
const ES = reports.filter(r=>r.link==='1090ES');
const pair = rows => reg.map(id=>rows.filter(r=>r.id===id));
for (const rows of pair(ES)) {
  assert.equal(new Set(rows.map(r=>r.position)).size,rows.length);
  console.log(rows[0].id,rows.length,'1090ES samples, largest PosToa gap (ms)',
    Math.max(...rows.slice(1).map((r,i)=>r.position-rows[i].position)));
}
console.log(reports.length-ES.length,'additional UAT samples');
const norm = r=>Math.hypot(r.x,r.y,r.z);
const minus = (a,b)=>({x:a.x-b.x,y:a.y-b.y,z:a.z-b.z});
const move = (a,b,t)=>({x:a.x+b.x*t,y:a.y+b.y*t,z:a.z+b.z*t});
// WGS84 ECEF. Like the dashboard we use reported pressure altitude as plotting height.
// Velocity components here are east, north (kt), up (ft/min) in the local tangent frame.
function state(r,age=0,flat=false) {
  const lat=r.lat*Math.PI/180, lon=r.lon*Math.PI/180;
  const c=Math.cos(lat),s=Math.sin(lat),C=Math.cos(lon),S=Math.sin(lon);
  const e2=6.6943799901413165e-3, N=6378137/Math.sqrt(1-e2*s*s), h=r.z*0.3048;
  const p={x:(N+h)*c*C,y:(N+h)*c*S,z:(N*(1-e2)+h)*s};
  const east=r.e*1852/3600, north=r.n*1852/3600, up=flat?0:r.u*0.3048/60;
  const v={x:-east*S-north*s*C+up*c*C,y:east*C-north*s*S+up*c*S,z:north*c+up*s};
  return {p:move(p,v,age),v,h:h+up*age};
}
function evaluate(t,{rows=ES,delay=0,horizon=45,align=false,flat=false}={}) {
  const data=pair(rows).map(stream=>stream.filter(r=>r.time+delay<=t).sort((a,b)=>a.position-b.position).at(-1));
  if (data.some(r=>!r || t-delay-Math.min(r.position,r.velocity)>3000)) return {t};
  const [a,b]=data.map(r=>state(r,align?(t-delay-r.position)/1000:0,flat));
  const r=minus(b.p,a.p), v=minus(b.v,a.v);
  const cpa=closestApproach(r,v,horizon);
  return {t,range:norm(r)/1852,vertical:Math.abs(a.h-b.h)/.3048,tcpa:cpa?.t,dcpa:cpa?.d/1852};
}
const ticks=Array.from({length:120},(_,i)=>(i-119)*1000);
const fmt=x=>Number.isFinite(x)?x.toFixed(4):'';
const out=['seconds_from_collision,slant_nm,abs_vertical_ft,cpa_time_s,cpa_slant_nm'];
for(const t of ticks) {
  const s=evaluate(t);
  out.push([t/1000,...[s.range,s.vertical,s.tcpa,s.dcpa].map(fmt)].join(','));
}
fs.writeFileSync(path.join(here,'timing.csv'),out.join('\n')+'\n');
function triggers(opts,threshold) {
  let streak=0, episodes=[];
  for(const t of ticks) {
    const s=evaluate(t,opts);
    streak=s.vertical<=200 && s.dcpa<=threshold ? streak+1 : 0;
    if(streak===2) episodes.push([t/1000,t/1000]);
    if(streak>2) episodes.at(-1)[1]=t/1000;
  }
  return episodes.map(([a,b])=>a+'…'+b).join(', ')||'—';
}
const levels=[.1,.2,.3,.5];
console.log('Flag intervals (s relative to collision), after two consecutive hits. Limits (NM)',levels);
for(const [label,options] of Object.entries({base:{},'with UAT':{rows:reports},'last fix advanced to tick':{align:true},'vertical rates zeroed':{flat:true},'2 s extra latency':{delay:2000},'5 s extra latency':{delay:5000},'15 s horizon':{horizon:15},'30 s horizon':{horizon:30},'60 s horizon':{horizon:60}})) {
  console.log(label,levels.map(x=>triggers(options,x)));
}
// Retrospective geometry only. Interpolate between measured position times in each
// track. This section cannot affect any detector result above. No extrapolation.
const [metro,cirrus]=pair(ES);
function at(stream,t) {
  const j=stream.findIndex(r=>r.position>=t);
  assert(j>0);
  const p=state(stream[j-1]),q=state(stream[j]);
  const step=stream[j].position-stream[j-1].position;
  assert(step<=3000);
  const f=(t-stream[j-1].position)/step;
  return {p:move(p.p,minus(q.p,p.p),f),h:p.h+(q.h-p.h)*f};
}
function horizontal(t,lag) {
  const a=at(metro,t-lag),b=at(cirrus,t);
  return Math.sqrt(Math.max(0,norm(minus(b.p,a.p))**2-(b.h-a.h)**2))/1852;
}
for (const lag of [0,5,10,15,20,30]) {
  const distances=[];
  for(let t=-60000;t<=-1000;t+=100) distances.push(horizontal(t,lag*1000));
  const d=Math.min(...distances);
  console.log('N280KL shifted later',lag,'s, min horizontal NM',fmt(d),'at',(-60+distances.indexOf(d)/10).toFixed(1),'s');
}

// Independent gateway model. Rebuild from the available 1090ES history at each tick.
const {detectCollisions, ProbabilityCone} = await import(pathToFileURL(path.join(repo,'gateway/src/prediction.mjs')));
const origin = Date.parse('2021-05-12T16:23:52Z');
for (const horizon of [15,30,45,60,300]) {
  const episodes=[];
  for (const t of ticks) {
    const planes = pair(ES).map(stream=>{
      const r=stream.filter(x=>x.time<=t && x.position>=t-20000);
      if (r.length<2 || t-r.at(-1).position>3000) return null;
      const {lat,lon,z,hex}=r.at(-1);
      return {lat,lon,hex,altitude:z,positionHistory:r.map(x=>({
        lat:x.lat,lon:x.lon,altitude:x.z,timestamp:origin+x.position
      }))};
    });
    if (planes.includes(null)) continue;
    for (const p of planes) {
      const cone = new ProbabilityCone(p,p.positionHistory,horizon,0.95,origin+t);
      assert(cone.predictions.every(f=>Number.isFinite(f.radius+norm(f.position))));
    }
    if (detectCollisions(planes,horizon,.95,origin+t).length) {
      if (episodes.at(-1)?.[1]===t/1000-1) episodes.at(-1)[1]=t/1000;
      else episodes.push([t/1000,t/1000]);
    }
  }
  console.log('Gateway overlap with',horizon,'s horizon:',JSON.stringify(episodes));
}

// Export simultaneous retrospective comparisons for inspection, separately from timing.csv.
const compare=['seconds_from_collision,recorded_horizontal_nm,shift_5s_nm,shift_10s_nm,shift_15s_nm,shift_20s_nm,shift_30s_nm'];
for (let t=-60000;t<=-1000;t+=1000) {
  compare.push([t/1000,...[0,5,10,15,20,30].map(lag=>horizontal(t,lag*1000).toFixed(6))].join(','));
}
fs.writeFileSync(path.join(here,'spacing.csv'),compare.join('\n')+'\n');
