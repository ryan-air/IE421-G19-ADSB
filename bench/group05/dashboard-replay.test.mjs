import assert from 'node:assert/strict';
import http from 'node:http';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { createReadStream, readdirSync } from 'node:fs';
import { mkdir, mkdtemp, readdir, rm, stat, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, relative, resolve } from 'node:path';
import { spawn } from 'node:child_process';
import dgram from 'node:dgram';

import { FeedBook, PacketKind, parsePacket } from '../../gateway/src/feed.mjs';
import { acceptUpgrade } from '../../gateway/src/websocket.mjs';
import { RawClient, maskedFrame, waitFor } from '../../gateway/test/net_fixture.mjs';
import { registerReplay, startTimeoutMs } from './dashboard-replay.cjs';

const origin = 'http://127.0.0.1:8001';
const publisher = process.env.ADSB_BUILD && resolve(process.env.ADSB_BUILD, 'tools/adsb-publish');
const clip = fileURLToPath(new URL('../coherent/dec09-later-rx1.adsbrec', import.meta.url));

async function scratchRoot(t) {
  const dir = await mkdtemp(join(tmpdir(), 'replay-test-'));
  t.after(() => rm(dir, {recursive:true, force:true}));
  return join(dir, 'scratch');
}
function deadPid() {
  for (let pid = 999_999; ; --pid) {
    try { process.kill(pid, 0); } catch (error) { if (error.code === 'ESRCH') return pid; }
  }
}
// The dashboard's Express routes, called directly.
function replayRoutes(options) {
  const routes = new Map();
  const app = Object.fromEntries(['get','post','delete'].map(method =>
    [method, (path, handler) => routes.set(method + ' ' + path, handler)]));
  registerReplay(app, {
    dashboardPort:8001, addressFile:fileURLToPath(new URL('./track-adapter.js', import.meta.url)),
    gatewayModule:fileURLToPath(new URL('../../gateway/src/gateway.mjs', import.meta.url)), publisher, ...options
  });
  return async function call(route, req = {}, size = 0) {
    const res = {code:200, status(n) { this.code = n; return this; }, json(body) { this.body = body; },
      sendStatus(n) { this.code = n; }};
    const headers = {Origin:origin, 'X-IQ-Workbench':'1', 'Content-Length':String(size)};
    req.get = name => headers[name];
    await routes.get(route)(req, res);
    if (res.code >= 300) throw new Error(res.body?.error ?? 'status ' + res.code);
    return res.body;
  };
}
async function upload(call, path) {
  const body = createReadStream(path);
  body.is = type => type === 'application/octet-stream';
  return call('post /api/workbench/replay', body, (await stat(path)).size);
}
// Files below ROOT, relative to it.
async function filesBelow(root) {
  return (await readdir(root, {recursive:true, withFileTypes:true}))
    .filter(entry => entry.isFile()).map(entry => relative(root, join(entry.parentPath, entry.name))).sort();
}

test('a replay tab reconnects to the usual gateway after the recording is closed', async (t) => {
  async function listen() {
    const server = http.createServer();
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    t.after(() => new Promise(resolve => server.close(resolve)));
    return server;
  }
  const usual = await listen();
  const dashboard = await listen();
  const dashboardPort = dashboard.address().port;
  const origin = 'http://127.0.0.1:' + dashboardPort;
  let request;
  usual.on('upgrade', (req, socket, head) => {
    request = req;
    const ws = acceptUpgrade(req, socket, head);
    ws.on('message', data => ws.sendText(data.toString()));
  });
  // Exercise the same fallback used when no managed replay is selected.
  const app = {get() {}, post() {}, delete() {}};
  dashboard.on('upgrade', registerReplay(app, {
    dashboardPort, usualGateway: 'ws://127.0.0.1:' + usual.address().port + '/gateway/ws',
    addressFile: fileURLToPath(new URL('./track-adapter.js', import.meta.url)), scratchRoot: await scratchRoot(t)
  }));
  const forbidden = await new RawClient(dashboardPort, '/gateway/ws', {Origin:'http://example.invalid'}).connect();
  forbidden.close();
  assert.match(forbidden.response, /403/);
  assert.equal(request, undefined);
  const client = await new RawClient(dashboardPort, '/gateway/ws', {Origin:origin, Cookie:'dashboard-only=1'}).connect();
  try {
    assert.ok(client.upgraded);
    assert.equal(request.url, '/gateway/ws');
    assert.equal(request.headers.origin, origin);
    assert.equal(request.headers.cookie, undefined);
    client.send(maskedFrame(1, Buffer.from('hello')));
    await waitFor(() => client.texts.includes('hello'));
  } finally {
    client.close();
  }
});

test('managed recordings can pause, seek both ways, and restart after EOF',
  {skip:!process.env.ADSB_BUILD}, async t => {
    const root = await scratchRoot(t);
    const routes = new Map();
    const app = Object.fromEntries(['get','post','delete'].map(method =>
      [method, (path, handler) => routes.set(method + ' ' + path, handler)]));
    const origin = 'http://127.0.0.1:8001';
    registerReplay(app, {
      dashboardPort:8001, addressFile:fileURLToPath(new URL('./track-adapter.js', import.meta.url)),
      gatewayModule:fileURLToPath(new URL('../../gateway/src/gateway.mjs', import.meta.url)),
      publisher, scratchRoot:root,
    });
    const path = new URL('../coherent/dec09-later-rx1.adsbrec', import.meta.url);
    const headers = {Origin:origin, 'X-IQ-Workbench':'1', 'Content-Length':String((await stat(path)).size)};
    const base = '/api/workbench/replay';
    async function call(route, req = {}) {
      const res = {code:200, status(n) { this.code = n; return this; }, json(body) { this.body = body; },
        sendStatus(n) { this.code = n; }};
      req.get = name => headers[name];
      await routes.get(route)(req, res);
      assert.ok(res.code < 300, JSON.stringify(res.body));
      return res.body;
    }
    const upload = createReadStream(path);
    upload.is = type => type === 'application/octet-stream';
    let state = await call('post ' + base, upload);
    t.after(() => call('delete ' + base));
    // One prepared copy, in this dashboard's own directory.
    const [own] = await readdir(root);
    assert.match(own, new RegExp('^' + process.pid + '-\\w{6}$'));
    const prepared = await filesBelow(root);
    assert.equal(prepared.length, 1);
    const command = (action, query = {}) => call('post ' + base + '/:id/control/:action',
      {params:{id:state.replayId, action}, query});
    const seek = async (ms, paused) => { state = await command('seek', {ms:String(ms), paused:paused ? '1' : '0'}); };
    await seek(1000, true);
    assert.equal(state.paused, true);
    assert.equal(state.positionMs, 1000);
    assert.equal((await command('pause')).positionMs, 1000);
    await command('resume');
    await new Promise(resolve => setTimeout(resolve, 80));
    assert.ok((await command('pause')).positionMs > 1050);
    const frozen = await command('pause');
    for (const rate of [0.25, 0.5, 1, 2, 4, 8]) {
      const changed = await command('speed', {rate:String(rate)});
      assert.equal(changed.rate, rate);
      assert.equal(changed.paused, true);
      assert.equal(changed.positionMs, frozen.positionMs);
    }
    const fast = await command('resume');
    await new Promise(resolve => setTimeout(resolve, 160));
    const slow = await command('speed', {rate:'0.25'});
    assert.equal(slow.replayId, fast.replayId);
    assert.equal(slow.paused, false);
    const fastDelta = slow.positionMs - fast.positionMs;
    assert.ok(Math.abs(fastDelta - 8 * (slow.startedAtMs - fast.startedAtMs)) < 150);
    await new Promise(resolve => setTimeout(resolve, 220));
    const stopped = await command('pause');
    const slowDelta = stopped.positionMs - slow.positionMs;
    assert.ok(slowDelta > 0 && Math.abs(slowDelta - .25 * (stopped.startedAtMs - slow.startedAtMs)) < 40);
    await seek(0, true);
    assert.equal(state.positionMs, 0);
    assert.equal(state.rate, 0.25);
    await seek(state.durationMs, false);
    assert.ok((await command('pause')).ended);
    assert.equal((await command('speed', {rate:'4'})).rate, 4);
    await seek(0, false);
    assert.equal(state.ended, false);
    assert.equal(state.rate, 4);
    assert.equal(state.paused, false);
    // Each seek replaced the copy: still one file, in a new directory.
    const seeked = await filesBelow(root);
    assert.equal(seeked.length, 1);
    assert.notEqual(seeked[0], prepared[0]);
    await call('delete ' + base);
    assert.deepEqual(await filesBelow(root), []);
    assert.deepEqual(await readdir(root), [own]);
  });

test('a dashboard-clock publisher without a command pipe plays to the end, and stops if paused',
  {skip:!process.env.ADSB_BUILD}, async () => {
    const {spawn} = await import('node:child_process');
    const {resolve} = await import('node:path');
    const publisher = resolve(process.env.ADSB_BUILD, 'tools/adsb-publish');
    const recording = fileURLToPath(new URL('../coherent/dec14-helicopters-rx1.adsbrec', import.meta.url));
    // stdin 'ignore' is /dev/null: end of file at once, as when run by hand or from a script.
    function run(extra) {
      return new Promise((done, fail) => {
        const child = spawn(publisher, [recording, '--dashboard-clock', '--feed', '127.0.0.1:29987',
          '--retransmit-port', '0', '--snapshot-port', '0', '--linger', '0', ...extra],
          {stdio:['ignore', 'pipe', 'pipe']});
        let out = '';
        child.stdout.on('data', chunk => { out += chunk; });
        const timer = setTimeout(() => { child.kill('SIGKILL'); fail(new Error('timed out:\n' + out)); }, 30000);
        child.on('error', fail);
        child.on('close', () => { clearTimeout(timer); done(out); });
      });
    }
    const duration = /^recording duration_ns (\d+)$/m;
    // Start 3 s before the end so the paced tail takes a few seconds.
    const played = await run(['--start-ns', '284642518333']);
    const total = duration.exec(played)[1];
    assert.match(played, new RegExp('^playback ended ' + total + ' ', 'm'));
    assert.match(played, /^replayed\s+437 records/m);
    // Paused with no command pipe: nothing can resume it, so it stops where it is.
    const paused = await run(['--start-paused', '--start-ns', '1000000000']);
    assert.match(paused, /^playback stopped 1000000000 /m);
    assert.doesNotMatch(paused, /^playback ended/m);
  });

// Runs a dashboard-clock publisher (stdin at end of file, forecast lines on)
// into a local UDP socket. Returns its output, when each output line arrived
// (ms before the publisher exited), and the data datagrams as {seq, messages}.
async function publishInto(recording, extra) {
  const sock = dgram.createSocket('udp4');
  const datagrams = [];
  let ended = false;
  sock.on('message', buf => {
    const p = parsePacket(buf);
    assert.ok(p, 'malformed datagram');
    if (p.kind === PacketKind.kEndOfSession) ended = true;
    if (p.kind !== PacketKind.kData) return;
    datagrams.push({seq:p.seq, messages:p.blocks.map(([off, len]) => buf.subarray(off, off + len))});
  });
  await new Promise(done => sock.bind(0, '127.0.0.1', done));
  try {
    const {out, lines} = await new Promise((done, fail) => {
      const child = spawn(publisher, [recording, '--dashboard-clock', '--feed', '127.0.0.1:' + sock.address().port,
        '--bind', '127.0.0.1', '--retransmit-port', '0', '--snapshot-port', '0', '--linger', '0',
        '--no-publish-ts', ...extra], {stdio:['ignore', 'pipe', 'pipe'], env:{...process.env, ADSB_FORECAST_OBSERVATIONS:'1'}});
      let text = '';
      const arrivals = [];
      child.stdout.setEncoding('utf8').on('data', chunk => {
        text += chunk;
        for (const line of chunk.split('\n')) if (line) arrivals.push({line, at:performance.now()});
      });
      const timer = setTimeout(() => { child.kill('SIGKILL'); fail(new Error('timed out:\n' + text)); }, 60000);
      child.on('error', fail);
      child.on('close', () => {
        clearTimeout(timer);
        const exit = performance.now();
        done({out:text, lines:arrivals.map(({line, at}) => ({line, before:exit - at}))});
      });
    });
    await waitFor(() => ended);
    return {out, lines, datagrams};
  } finally {
    sock.close();
  }
}
function published(out) {
  const m = /^published\s+(\d+) messages in (\d+) datagrams/m.exec(out);
  return {messages:Number(m[1]), datagrams:Number(m[2])};
}
// Applies every message in sequence order; checks none is missing.
function bookOf(datagrams) {
  const book = new FeedBook();
  let next = 1;
  for (const d of [...datagrams].sort((a, b) => a.seq - b.seq)) {
    assert.equal(d.seq, next, 'gap in the feed');
    for (const m of d.messages) book.apply(m);
    next += d.messages.length;
  }
  return {digest:book.hexDigest(), messages:next - 1};
}
function replayDigest(recording, extra) {
  return new Promise((done, fail) => {
    const child = spawn(resolve(process.env.ADSB_BUILD, 'tools/adsb-replay'), [recording, '--book-digest', ...extra],
      {stdio:['ignore', 'pipe', 'inherit']});
    let text = '';
    child.stdout.on('data', chunk => { text += chunk; });
    child.on('error', fail);
    child.on('close', () => done(/^book digest ([0-9a-f]{64})$/m.exec(text)[1]));
  });
}

test('a seek sends the messages before its target in full datagrams, then paces one per datagram, to the same book',
  {skip:!process.env.ADSB_BUILD}, async () => {
    const recording = fileURLToPath(new URL('../coherent/dec14-helicopters-rx1.adsbrec', import.meta.url));
    const total = 287642518333, target = total - 15_000_000_000;
    const bookLine = /^book digest ([0-9a-f]{64})$/m;
    // A seek to the end: everything is fast-forwarded, to the book adsb-replay builds.
    const end = await publishInto(recording, ['--no-flush', '--start-ns', String(total), '--start-paused']);
    const all = bookOf(end.datagrams);
    assert.equal(all.messages, published(end.out).messages);
    assert.equal(all.digest, bookLine.exec(end.out)[1]);
    assert.equal(all.digest, await replayDigest(recording, ['--no-flush']));
    // One message per datagram was 354 datagrams here; full ones hold about 19 updates.
    assert.ok(end.datagrams.length * 10 <= all.messages, end.datagrams.length + ' datagrams for ' + all.messages);
    // Paused at the target with no command pipe: exactly the messages before it.
    const prefix = bookOf((await publishInto(recording, ['--no-flush', '--start-ns', String(target), '--start-paused'])).datagrams);
    // Played from the target (and the remaining tracks expired at the end):
    // the prefix in few datagrams, then the paced tail as before
    // (--batch-us 0: one message per datagram, the final deletes included).
    const played = await publishInto(recording, ['--start-ns', String(target), '--speed', '8']);
    assert.match(played.out, new RegExp('^playback playing ' + target + ' 8.00$', 'm'));
    const book = bookOf(played.datagrams);
    assert.equal(book.digest, await replayDigest(recording, []));
    assert.match(played.out, /^engine\s+\d+ updates, [1-9]\d* deletes/m);
    const tail = played.datagrams.filter(d => d.seq > prefix.messages);
    const head = played.datagrams.filter(d => d.seq <= prefix.messages);
    assert.ok(tail.length > 0 && tail.every(d => d.messages.length === 1), 'paced messages one per datagram');
    assert.equal(tail.length, book.messages - prefix.messages);
    assert.ok(head.length * 10 <= prefix.messages, head.length + ' datagrams for ' + prefix.messages);
    assert.equal(head.at(-1).seq + head.at(-1).messages.length, prefix.messages + 1, 'prefix ends on a datagram boundary');
    // Forecast lines are written as they happen again once playback starts
    // (the tail spans 1.9 s; its forecast lines are 0.2-1.4 s into it).
    const playing = played.lines.findIndex(({line}) => line.startsWith('playback playing'));
    assert.ok(played.lines.slice(playing + 1).some(({line, before}) => line.startsWith('forecast ') && before > 300),
      'a paced forecast line arrived well before the end');
  });

test('a seek may take the usual two minutes plus 1 s per MB before its target', () => {
  assert.equal(startTimeoutMs(10e9, 0, 0), 120_000);
  assert.equal(startTimeoutMs(10e9, 0, 60_000), 120_000);
  assert.equal(startTimeoutMs(100e6, 30_000, 60_000), 170_000);
  assert.equal(startTimeoutMs(100e6, 60_000, 60_000), 220_000);
  assert.equal(startTimeoutMs(100e6, 90_000, 60_000), 220_000);
  // The upload limit bounds the wait: 32 GiB at 1 MB/s.
  assert.equal(startTimeoutMs(64 * 1024 ** 3, 1, 1), Math.ceil(120_000 + 32 * 1024 ** 3 / 1000));
  assert.equal(startTimeoutMs(100e6, 60_000, 60_000, {floorMs:300, bytesPerSecond:1e7}), 10_300);
});

test('a new dashboard removes only prepared copies whose dashboard is gone', async t => {
  const root = await scratchRoot(t);
  await mkdir(root);
  const outside = join(root, '..', 'outside');
  await mkdir(outside);
  await writeFile(join(outside, 'keep'), 'x');
  const dead = deadPid();
  const entries = {
    gone: dead + '-abcDEF', ownPidEarlier: process.pid + '-AAAAAA', running: process.ppid + '-abcdef',
    other: 'notes', otherDigits: dead + '-abc', file: dead + '-filefi', link: dead + '-linkli'
  };
  for (const key of ['gone', 'ownPidEarlier', 'running', 'other', 'otherDigits']) {
    await mkdir(join(root, entries[key], 'feed-x'), {recursive:true});
    await writeFile(join(root, entries[key], 'feed-x', 'recording.adsbrec'), 'x');
  }
  await writeFile(join(root, entries.file), 'x');
  await symlink(outside, join(root, entries.link));
  const ownDirs = () => readdirSync(root).filter(name =>
    name !== entries.ownPidEarlier && name.startsWith(process.pid + '-'));
  replayRoutes({scratchRoot:root});
  await waitFor(() => ownDirs().length === 1);
  const left = await readdir(root);
  assert.deepEqual(left.sort(), [...ownDirs(), ...['running', 'other', 'otherDigits', 'file', 'link']
    .map(key => entries[key])].sort());
  assert.deepEqual(await readdir(outside), ['keep']);
  // A second dashboard in this process leaves the first one's directory alone.
  replayRoutes({scratchRoot:root});
  await waitFor(() => ownDirs().length === 2);
  assert.equal((await readdir(root)).length, 7);
});

test('a dashboard refuses a temporary root it does not own', async t => {
  const root = await scratchRoot(t);
  const target = await mkdtemp(join(tmpdir(), 'replay-target-'));
  t.after(() => rm(target, {recursive:true, force:true}));
  await symlink(target, root);
  const call = replayRoutes({scratchRoot:root, publisher:process.execPath});
  const body = createReadStream(clip);
  body.is = () => true;
  await assert.rejects(call('post /api/workbench/replay', body, 1), /is not ours/);
  assert.deepEqual(await readdir(target), []);
});

// A dashboard with a replay selected, in its own process. It prints its prepared file.
const dashboardScript = `
const {registerReplay} = require(process.argv[1]);
const {createReadStream, statSync} = require('node:fs');
const routes = new Map();
const app = Object.fromEntries(['get','post','delete'].map(m => [m, (p, h) => routes.set(m + ' ' + p, h)]));
const [, , root, publisher, gatewayModule, addressFile, clip] = process.argv;
registerReplay(app, {dashboardPort: 8001, scratchRoot: root, publisher, gatewayModule, addressFile});
const headers = {Origin: 'http://127.0.0.1:8001', 'X-IQ-Workbench': '1', 'Content-Length': String(statSync(clip).size)};
const req = createReadStream(clip);
req.is = () => true;
req.get = name => headers[name];
const res = {status(code) { this.code = code; return this; }, json(body) {
  if (this.code >= 300) { console.error(body.error); process.exit(3); }
  console.log('ready');
}};
routes.get('post /api/workbench/replay')(req, res);
process.stdin.on('data', () => process.exit(0));
`;
function startDashboard(root) {
  const child = spawn(process.execPath, ['-e', dashboardScript,
    fileURLToPath(new URL('./dashboard-replay.cjs', import.meta.url)), root, publisher,
    fileURLToPath(new URL('../../gateway/src/gateway.mjs', import.meta.url)),
    fileURLToPath(new URL('./track-adapter.js', import.meta.url)), clip], {stdio:['pipe', 'pipe', 'inherit']});
  const exited = new Promise(done => child.once('exit', (code, signal) => done(signal ?? code)));
  const ready = new Promise((done, fail) => {
    child.stdout.setEncoding('utf8').on('data', text => { if (text.includes('ready')) done(); });
    exited.then(code => fail(new Error('dashboard exited ' + code)));
  });
  return {child, exited, ready};
}

test('a dashboard removes its prepared copy when it exits or is stopped by a signal',
  {skip:!process.env.ADSB_BUILD}, async t => {
    const root = await scratchRoot(t);
    for (const [stop, expected] of [['SIGINT', 130], ['SIGTERM', 143], ['SIGHUP', 129], ['exit', 0]]) {
      const dashboard = startDashboard(root);
      await dashboard.ready;
      const [own] = await readdir(root);
      assert.match(own, new RegExp('^' + dashboard.child.pid + '-'));
      assert.equal((await filesBelow(root)).length, 1, stop);
      if (stop === 'exit') dashboard.child.stdin.write('\n');
      else dashboard.child.kill(stop);
      assert.equal(await dashboard.exited, expected, stop);
      assert.deepEqual(await readdir(root), [], stop);
    }
    // A killed dashboard cannot clean up; the next one removes its copy.
    const killed = startDashboard(root);
    await killed.ready;
    const [stale] = await readdir(root);
    killed.child.kill('SIGKILL');
    await killed.exited;
    assert.deepEqual(await readdir(root), [stale]);
    replayRoutes({scratchRoot:root});
    await waitFor(() => {
      const names = readdirSync(root);
      return names.length === 1 && names[0] !== stale;
    });
  });

test('a late seek in a long recording gets time in proportion to the recording before it',
  {skip:!process.env.ADSB_BUILD}, async t => {
    const root = await scratchRoot(t);
    const long = join(root, '..', 'long.adsbrec');
    // 300 aircraft for 10 min: about 675k records, 22 MB.
    await new Promise((done, fail) => {
      const synth = spawn(resolve(process.env.ADSB_BUILD, 'tools/adsb-synth'),
        ['-o', long, '--aircraft', '300', '--duration', '600', '--seed', '3'], {stdio:'ignore'});
      synth.on('error', fail);
      synth.on('exit', code => code === 0 ? done() : fail(new Error('adsb-synth exited ' + code)));
    });
    const seekEnd = async options => {
      const call = replayRoutes({scratchRoot:root, ...options});
      const state = await upload(call, long);
      try {
        return await call('post /api/workbench/replay/:id/control/:action',
          {params:{id:state.replayId, action:'seek'}, query:{ms:String(state.durationMs), paused:'1'}});
      } finally {
        await call('delete /api/workbench/replay');
      }
    };
    // Measured: 1–6 s to replay it all unpaced. A 0.3 s floor alone is too short...
    await assert.rejects(seekEnd({startTimeout:{floorMs:300, bytesPerSecond:1e12}}), /did not start/);
    // ...and 22 MB at 1 MB/s on top is enough.
    const state = await seekEnd({startTimeout:{floorMs:300, bytesPerSecond:1e6}});
    assert.equal(state.positionMs, state.durationMs);
    assert.deepEqual(await filesBelow(root), []);
  });
