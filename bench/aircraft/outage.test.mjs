import test from 'node:test';
import assert from 'node:assert/strict';
import {wrap, bracket, latest, evaluate} from './outage.mjs';

function flight(turn=0) {
  const f={id:'unit',group:'MDW-climb',icao:'ABCDEF',points:[],19:[],29:[]};
  let lat=42,lon=-88;
  for (let t=0;t<=120;t++) {
    const angle=Math.max(t-30,0)*turn;
    f[19].push([t*1000,angle%360,2]);
    lat+=0.001*Math.cos(angle*Math.PI/180);
    lon+=0.001*Math.sin(angle*Math.PI/180)/Math.cos(lat*Math.PI/180);
    f.points.push({timestamp:t*1000,lat,lon,altitude:3000});
  }
  return f;
}

test('wrap and no future samples',()=>{
  assert.equal(wrap(1-359),2);
  assert.equal(wrap(359-1),-2);
  assert.equal(latest([[1,90]],0,10),null);
  assert.deepEqual(latest([[0,20],[4,30]],3,3),[0,20]);
  assert.equal(latest([[0,20]],4,3),null);
});
test('brackets require local observations',()=>{
  const p=flight().points;
  assert.equal(bracket(p,-1),null);
  assert.equal(bracket([p[0],p[4]],500),null);
  assert.equal(bracket(p,500).timestamp,500);
});
test('straight segment, all horizons and no turn',()=>{
  const r=[...evaluate(flight())][0];
  assert.equal(r.turn,false);
  assert.equal(r.direct,0);
  assert.equal(Object.keys(r.gaps).length,7);
  for (const [,cv,,coast] of Object.values(r.gaps)) {
    assert.ok(cv<1e-5);
    assert.equal(coast,cv);
  }
});
test('known turn starts after t=30 and first alert is ten seconds later',()=>{
  const rows=[...evaluate(flight(3))];
  assert.equal(rows.find(r=>Math.abs(r.direct)>=1).now,40000);
  assert.equal(rows.find(r=>r.now===30000).turn,true);
  assert.ok(rows[2].gaps[10][3]<rows[2].gaps[10][1]);
});
test('future changes do not change earlier evidence',()=>{
  const f=flight();
  const a=[...evaluate(f)][0];
  f[29].push([20001,120]);
  f[19][21][1]=70;
  f.points[24].lon+=0.2;
  const b=[...evaluate(f)][0];
  for (const k of ['posRate','direct','quality','intent']) assert.equal(a[k],b[k]);
  assert.deepEqual(a.gaps[1],b.gaps[1]);
});
test('missing and out-of-order inputs',()=>{
  const f=flight();
  f[19]=[];
  assert.equal([...evaluate(f)][0].direct,null);
  f.points[2].timestamp=0;
  assert.throws(()=>[...evaluate(f)],/unordered/);
});

import {evidenceRow} from './outage.mjs';

test('validate late data before emitting any affected labels',()=>{
  for (const changes of [{lat:91},{lon:-181},{timestamp:0},{altitude:null}]) {
    const f=flight();
    Object.assign(f.points.at(-1),changes);
    assert.throws(()=>evaluate(f).next(),/invalid point|unordered/);
  }
});
test('zero horizontal chords have no bearing, retain forecast origin',()=>{
  const f=flight();
  for (const i of [15,25]) {
    f.points[i]={...f.points[20],timestamp:i*1000};
  }
  const row=evaluate(f).next().value;
  assert.equal(row.posRate,null);
  assert.equal(row.turn,undefined);
  assert.equal(row.undefinedBearing,true);
  assert.equal(row.direct,0);
  assert.equal(Object.keys(row.gaps).length,7);
});
test('strict sidecar shape, order and raw bit widths',()=>{
  assert.deepEqual(evidenceRow('16777215 1 19 0 7',1),[16777215,1,19,0,7]);
  for (const line of ['1 1 19 1 ','1 1 19 1 2 3','1 0 19 1 1','1 1 29 360 0',
    '16777216 1 29 0 0','1 1 19 4 8','1 1 29 2 2','1 1 19 NaN 1']) {
    assert.throws(()=>evidenceRow(line,1),/invalid sidecar/);
  }
});

import {project} from './outage.mjs';
import {latLonAltToECEF} from '../../gateway/src/prediction.mjs';

test('recover tangent on signed circular arcs in the pilot local plane',()=>{
  for (const rate of [-6,-1,1,6]) {
    const w=rate*Math.PI/180;
    const point=t=>({timestamp:t*1000,altitude:5000,
      lat:42+.001*Math.sin(w*t)/w,
      lon:-88+.001*(1-Math.cos(w*t))/(w*Math.cos(42*Math.PI/180))});
    const p=point(10);
    const expected=latLonAltToECEF(p.lat,p.lon,p.altitude);
    const error=q=>Math.hypot(q.x-expected.x,q.y-expected.y,q.z-expected.z);
    assert.ok(error(project(point(-5),point(0),rate,10,true))<1e-5);
    assert.ok(error(project(point(-5),point(0),rate,10))>30);
  }
});
test('opt-in contrast preserves baselines and identical straight predictions',()=>{
  const f=flight();
  for (const {tangent,...r} of evaluate(f,true)) {
    for (const [h,v] of Object.entries(tangent)) assert.equal(v,r.gaps[h][3]);
  }
  const curved=flight(3);
  assert.deepEqual([...evaluate(curved,true)].map(({tangent,...r})=>r),[...evaluate(curved)]);
});

test('dense sampling preserves original predictions at every scheduled origin',()=>{
  const f=flight(2);
  const dense=[...evaluate(f,false,true)];
  assert.equal(dense.length,101);
  assert.deepEqual(dense.filter((_,i)=>i%10===0),[...evaluate(f)]);
});

test('label-only path preserves dense features and targets',()=>{
  const f=flight(3);
  const reference=[...evaluate(f,false,true)].map(r=>({...r,gaps:{}}));
  assert.deepEqual([...evaluate(f,false,true,true)],reference);
});
