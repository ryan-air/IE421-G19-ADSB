// Usage: node bench/group05/check-map-timeout.mjs BUILD/tools CAPTURE.adsbrec
// Replays a real capture through the publisher and two dashboard WebSockets.
// Every received table is checked against accepted fixes from adsb-decode.
import assert from 'node:assert/strict';
import {execFileSync, spawn} from 'node:child_process';
import {createReadStream} from 'node:fs';
import {mkdtemp, readFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {basename, join} from 'node:path';
import {createInterface} from 'node:readline';
import {Gateway} from '../../gateway/src/gateway.mjs';
import {TrackTable} from '../../gateway/public/gateway_protocol.mjs';
import {RawClient, waitFor} from '../../gateway/test/net_fixture.mjs';

const [tools, capture] = process.argv.slice(2);
if (!tools || !capture) throw Error('Supply BUILD/tools and a recording');
const dir = await mkdtemp(join(tmpdir(), 'adsb-map-check-'));
const gateway = new Gateway({listen:{host:'127.0.0.1',port:0}, flushMs:20, replayHistory:true,
  feedOptions:{feed:{host:'127.0.0.1',port:0}, retransmit:{host:'127.0.0.1',port:1}, snapshot:{host:'127.0.0.1',port:1}}});
const clients = [];
let publisher;
try {
  const decoded = join(dir, 'decoded.jsonl'), wire = join(dir, 'wire');
  execFileSync(join(tools,'adsb-decode'), [capture,'-o',decoded]);
  execFileSync(join(tools,'adsb-replay'), [capture,'--no-flush','--out',wire]);
  const fixes = new Map();
  for await (const line of createInterface({input:createReadStream(decoded)})) {
    if (!line.includes('"pos":')) continue;
    const row = JSON.parse(line), key = parseInt(row.icao, 16);
    if (!fixes.has(key)) fixes.set(key, new Set());
    fixes.get(key).add(Math.round(row.t * 1e9));
  }
  const input = await readFile(wire), records = [];
  for (let off = 0; off < input.length;) {
    const length = input.readUInt16LE(off);
    records.push(input.subarray(off+2, off+2+length));
    off += 2+length;
  }
  const time = m => Number(m.readBigUInt64LE(8));
  const midpoint = (time(records[0])+time(records.at(-1)))/2;
  await gateway.start();
  async function connect() {
    const client = await new RawClient(gateway.address().port, '/gateway/map/ws').connect();
    clients.push(client);
    assert.ok(client.upgraded);
    await waitFor(() => client.frames.length > 0);
    return client;
  }
  const first = await connect();
  publisher = spawn(join(tools,'adsb-publish'), [capture,'--feed','127.0.0.1:'+gateway.feed.feedPort(),
    '--bind','127.0.0.1','--retransmit-port','0','--snapshot-port','0','--speed','16','--no-flush','--no-publish-ts']);
  const done = new Promise((resolve,reject) => {
    publisher.once('error',reject);
    publisher.once('close', code => code === 0 ? resolve() : reject(Error('publisher exit '+code)));
  });
  const lines = createInterface({input:publisher.stdout});
  lines.on('line', line => {
    const ports = /retransmit\s+127\.0\.0\.1:(\d+)\s+snapshot\s+127\.0\.0\.1:(\d+)/.exec(line);
    if (ports) {
      gateway.feed.opts.retransmit.port = Number(ports[1]);
      gateway.feed.opts.snapshot.port = Number(ports[2]);
    }
  });
  publisher.stderr.pipe(process.stderr);
  await waitFor(() => Number(gateway.mapTime) >= midpoint,120000,'midpoint');
  const joinSeq = gateway.asOfSeq();
  const late = await connect();
  await done;
  await waitFor(() => clients.every(c => c.frames.at(-1)?.flags & 2),12000,'end of replay');
  assert.equal(gateway.asOfSeq(),records.length);
  assert.ok(late.frames[0].asOfSeq < joinSeq, 'late client received replay history');

  function verify(client, countTransitions) {
    const book = new Map(), lastFix = new Map(), hidden = new Map(), table = new TrackTable();
    let seq = 0, now = 0, removed = 0, returned = 0, groundChecks = 0, example;
    for (const frame of client.frames) {
      assert.ok(frame.asOfSeq >= seq);
      while (seq < frame.asOfSeq) {
        const m = records[seq++], k = m.readUInt32LE(4), t = time(m);
        now = Math.max(now,t);
        if (m[0] === 68) { book.delete(k); lastFix.delete(k); hidden.delete(k); continue; }
        if (fixes.get(k)?.has(t)) lastFix.set(k,t);
        book.set(k,m);
      }
      const before = new Set(table.tracks.keys());
      table.apply(frame);
      let expected = 0;
      for (const [k,m] of book) {
        const valid = m.readInt32LE(24) !== -2147483648 && m.readInt32LE(28) !== -2147483648;
        const ground = Boolean(m[54]&2);
        const visible = valid && (ground || now-(lastFix.get(k) ?? -Infinity) <= 15e9);
        assert.equal(table.tracks.has(k),visible,'visibility at sequence '+seq+' for '+k.toString(16));
        if (visible) {
          expected++;
          assert.ok(m.equals(table.tracks.get(k)), 'display state matches publisher');
          if (ground && m.readInt32LE(32) >= -2000 && m.readInt32LE(32) <= 150000) groundChecks++;
        }
        const altitude = m.readInt32LE(32);
        if (!countTransitions || altitude < -2000 || altitude > 150000) continue;
        if (before.has(k) && !visible && valid && !ground) {
          removed++;
          hidden.set(k,{expiredAt:now, previousFix:lastFix.get(k)});
        }
        if (visible && !before.has(k) && hidden.has(k)) {
          const prior = hidden.get(k);
          if (!ground && lastFix.get(k) > prior.expiredAt) {
            returned++;
            example ??= {aircraft:k.toString(16).toUpperCase(), lastFix:prior.previousFix/1e9,
              removed:prior.expiredAt/1e9, freshFix:lastFix.get(k)/1e9, shown:now/1e9};
          }
          hidden.delete(k);
        }
      }
      assert.equal(table.tracks.size,expected);
    }
    return {frames:client.frames.length, removed, returned, groundChecks, example};
  }
  const result = verify(first,true), afterJoin = verify(late,false);
  assert.ok(result.removed && result.returned && result.groundChecks);
  console.log(JSON.stringify({capture:basename(capture), records:records.length, ...result,
    halfwayFrames:afterJoin.frames, firstHistoricalSeq:late.frames[0].asOfSeq, joinSeq}));
} finally {
  if (publisher && publisher.exitCode === null) publisher.kill();
  for (const c of clients) c.close();
  if (gateway.server) await gateway.stop();
  await rm(dir,{recursive:true,force:true});
}
