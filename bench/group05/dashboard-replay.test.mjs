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
