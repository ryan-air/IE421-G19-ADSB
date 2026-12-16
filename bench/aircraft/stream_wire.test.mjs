import test from 'node:test';
import assert from 'node:assert/strict';
import { gzipSync, createGunzip } from 'node:zlib';
import { pipeline } from 'node:stream/promises';
import { verify } from './stream_wire.mjs';

test('v1 streaming validates every split and rejects partial tails', async () => {
  const data = Buffer.alloc(92);
  data.set([72,0,85,1]);
  data.set([16,0,68,1],74);
  for (let i=0;i<=data.length;i++)
    assert.deepEqual(await verify([data.subarray(0,i),data.subarray(i)]),{updates:1,deletes:1});
  await assert.rejects(verify([data.subarray(0,91)]));
  data[76]=85;
  await assert.rejects(verify([data]));
});

test('counts ICAO namespaces separately, preserves timestamps and checks gzip end', async () => {
  const frame = Buffer.alloc(74);
  frame.set([72,0,85,1,1,0,17]);
  frame.writeBigUInt64LE(2n ** 61n + 37n,10);
  const alternate = Buffer.from(frame);
  alternate[56] = 4;
  const gzip = gzipSync(Buffer.concat([frame,alternate,frame]));
  const check = bytes => pipeline([bytes],createGunzip(),chunks=>verify(chunks,true));
  assert.deepEqual(await check(gzip),{updates:3,deletes:0,positions:3,icao:1,nonIcao:1});
  await assert.rejects(check(gzip.subarray(0,-2)));
});

test('rejects empty, unsupported version, invalid length and dangling byte', async () => {
  const frame = Buffer.alloc(74);
  frame.set([72,0,85,1]);
  await assert.rejects(verify([]));
  await assert.rejects(verify([frame,Buffer.from([16])]));
  for (const prefix of [[72,0,85,2],[73,0,85,1],[16,0,85,1]]) {
    frame.set(prefix);
    await assert.rejects(verify([frame]));
  }
});
