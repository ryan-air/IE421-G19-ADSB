import assert from 'node:assert/strict';
import test from 'node:test';
import { forecastAt, runway, sequence } from './research_windows.mjs';
import { windows, matches } from './forecast_geometry.mjs';

const points = Array.from({length:32},(_,i)=>({
  timestamp:i*10000, lat:41, lon:-87+i*.01, altitude:3000,
}));

test('direction ambiguity cannot identify a parallel runway',()=>{
  const ends = [['09L',41,-87,90],['09R',41.001,-87,90]];
  assert.equal(runway(points,ends,false),'09-parallel');
  assert.equal(runway(points,ends.slice(0,1),false),'09L');
  assert.equal(runway(points.slice(0,2),ends,false),'unknown');
});

test('history features never use the future observation',()=>{
  const first = [...windows(points)][0];
  const changed = points.map(p=>p.timestamp>first.now ? {...p,lat:42}:p);
  const next = [...windows(changed)][0];
  assert.deepEqual(sequence(first.history),sequence(next.history));
  assert.deepEqual(first.base,next.base);
  assert.notDeepEqual(first.truth,next.truth);
  assert.equal([...windows(points.filter((_,i)=>i%2===0))].length,0);
});

test('only consecutive ordered observed fixes count and multiple matches remain visible',()=>{
  const path = [['a',41,-87],['b',41,-86.9],['c',41,-86.8]];
  assert.deepEqual(matches(points,{one:[path],two:[path]}),['one','two']);
  assert.deepEqual(matches(points,{one:[[...path].reverse()]}),[]);
  assert.deepEqual(matches(points.slice(0,12),{one:[path]}),[]);
});

test('select the reported forecast time even if the cadence changes', () => {
  const cone = {predictions: [{time: 15}, {time: 30}, {time: 45}]};
  assert.equal(forecastAt(cone, 30), cone.predictions[1]);
  assert.throws(() => forecastAt(cone, 60), /missing forecast/);
});
