import assert from 'node:assert/strict';
import http from 'node:http';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { acceptUpgrade } from '../../gateway/src/websocket.mjs';
import { RawClient, maskedFrame, waitFor } from '../../gateway/test/net_fixture.mjs';
import { registerReplay } from './dashboard-replay.cjs';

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
    addressFile: fileURLToPath(new URL('./track-adapter.js', import.meta.url))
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
    const {createReadStream} = await import('node:fs');
    const {stat} = await import('node:fs/promises');
    const {resolve} = await import('node:path');
    const routes = new Map();
    const app = Object.fromEntries(['get','post','delete'].map(method =>
      [method, (path, handler) => routes.set(method + ' ' + path, handler)]));
    const origin = 'http://127.0.0.1:8001';
    registerReplay(app, {
      dashboardPort:8001, addressFile:fileURLToPath(new URL('./track-adapter.js', import.meta.url)),
      gatewayModule:fileURLToPath(new URL('../../gateway/src/gateway.mjs', import.meta.url)),
      publisher:resolve(process.env.ADSB_BUILD, 'tools/adsb-publish'),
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
