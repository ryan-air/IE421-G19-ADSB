// Fan-out and flow-control rules driven directly, with stub connections, so
// timing-dependent cases (a socket that stays full, a feed that goes quiet)
// are deterministic. Regression tests for review findings.

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { FrameFlags, decodeFrame } from '../public/gateway_protocol.mjs';
import { Gateway } from '../src/gateway.mjs';
import { trackDelete, trackUpdate } from './helpers.mjs';
import { sleep, waitFor } from './net_fixture.mjs';

function stubClient(overrides = {}) {
  const frames = [];
  const ws = {
    open: true,
    bufferedBytes: 0,
    sendBinary: (parts) => frames.push(decodeFrame(Buffer.concat(parts))),
    sendText: () => {},
    close: () => {},
    terminate() {
      this.open = false;
    },
  };
  const c = { ws, dirty: new Set(), needSnapshot: true, stuckSince: 0, sentFlags: -1, sentSeq: -1, window: 0, sentFrames: 0, ackedFrames: 0, ...overrides };
  return { c, frames };
}

const ack = (n) => {
  const b = Buffer.alloc(5);
  b[0] = 0x41;
  b.writeUInt32LE(n, 1);
  return b;
};

function gateway(opts = {}) {
  // Not started: no sockets. flush() and onClientMessage() work on their own.
  return new Gateway({ clockHelper: null, ...opts });
}

test('a client skipped once is retried even if no more feed input arrives', async () => {
  const g = gateway();
  const { c, frames } = stubClient();
  c.ws.bufferedBytes = 100; // kernel full; no 'drain' will come
  g.clients.add(c);
  g.flush();
  assert.equal(frames.length, 0);
  c.ws.bufferedBytes = 0; // the kernel took it, silently
  // Wait for the outcome, not a fixed time: after an event-loop stall the
  // test's own timer can fire in the same pass as the retry timer, before
  // the flush that timer schedules has run.
  await waitFor(() => frames.length > 0, 2000, 'the retry timer to resend');
  assert.equal(frames.length, 1, 'retried by the timer');
  assert.equal(c.needSnapshot, false);
  clearTimeout(g.retryTimer);
});

test('an ack re-sends a pending flag change (ENDED) even with nothing dirty', async () => {
  const g = gateway();
  const { c, frames } = stubClient({ window: 1 });
  g.clients.add(c);
  g.flush(); // snapshot frame: credit used up
  assert.equal(frames.length, 1);
  g.core.eos = true; // end of session seen, everything applied
  g.core.eosSeq = 1;
  assert.ok(g.core.ended);
  g.flush(); // held: no credit
  assert.equal(frames.length, 1);
  g.onClientMessage(c, ack(1), true);
  assert.equal(g.flushScheduled, true, 'the ack itself schedules the flush (not just the retry timer)');
  await sleep(50);
  assert.equal(frames.length, 2);
  assert.equal(frames[1].flags & FrameFlags.kEnded, FrameFlags.kEnded);
  assert.equal(frames[1].messages.length, 0);
  clearTimeout(g.retryTimer);
});

test('a client out of credit is dropped after stuckMs even on a quiet feed', async () => {
  const g = gateway({ stuckMs: 50 });
  const { c, frames } = stubClient({ window: 1 });
  g.clients.add(c);
  g.flush();
  c.dirty.add(1); // a change it will never get credit for
  g.flush();
  await waitFor(() => !c.ws.open, 2000, 'the stuck client to be dropped'); // see the first test
  assert.equal(frames.length, 1);
  assert.equal(c.ws.open, false, 'terminated as stuck');
  assert.equal(g.counters.clients_dropped_stuck, 1);
  clearTimeout(g.retryTimer);
});

test('a late replay connection warms only from recent same-session books before catching up', async () => {
  const g = gateway({ replayHistory: true });
  const apply = (seq, msg) => {
    g.core.expected = seq + 1;
    g.onFeedMessage(seq, msg, g.book.apply(msg));
  };
  for (let seq = 1; seq <= 25; seq++) {
    apply(seq, trackUpdate({icao: 1, eventTs: seq * 1e9, alt: seq}));
  }
  assert.equal(g.checkpoints.length, 21);
  const {c, frames} = stubClient({catchupEnd: 25, window: 1});
  g.clients.add(c);
  g.flush();
  assert.equal(frames[0].asOfSeq, 5);
  assert.equal(Buffer.from(frames[0].messages[0]).readInt32LE(32), 5);
  apply(26, trackDelete(1, 50e9));
  g.flush();
  assert.equal(frames.length, 1, 'new input cannot bypass pacing');
  await waitFor(() => !c.catchupTimer, 2000, 'historical frame pacing');
  g.flush();
  assert.equal(frames.length, 1, 'no unacknowledged credit');
  g.onClientMessage(c, ack(1), true);
  g.flush();
  assert.equal(frames[1].asOfSeq, 26);
  assert.deepEqual(frames[1].messages, []);
  assert.equal(c.needSnapshot, false);

  apply(27, trackUpdate({icao: 2, eventTs: 51e9}));
  const late = stubClient({catchupEnd: 27});
  g.clients.add(late.c);
  g.flush();
  assert.ok(late.c.catchupTimer);
  g.onBookReplaced(true);
  assert.equal(late.c.catchupTimer, null);
  assert.equal(late.c.catchupEnd, 0);
  assert.deepEqual(g.checkpoints, []);
  g.clients.clear();
  clearTimeout(g.retryTimer);
});

test('map expires at >15 s of event time, holds through other reports and restores on a fix', () => {
  const g = gateway({replayHistory: true});
  const map = stubClient({mapView: true}), raw = stubClient();
  g.clients.add(map.c);
  g.clients.add(raw.c);
  const send = (icao, eventTs, mask, flags = 0) => {
    const u = trackUpdate({icao, eventTs, mask, flags, lat: 42, lon: -88});
    const seq = g.core.expected++;
    g.onFeedMessage(seq, u, g.book.apply(u));
    g.flush();
  };
  send(1, 0n, 1);
  send(2, 0n, 1, 2);
  send(1, 14_000_000_000n, 4);
  send(3, 15_000_000_000n, 2);
  assert.ok(g.mapTracks.has(1), 'exactly 15 s is still eligible');
  send(3, 15_000_000_001n, 2);
  const expired = map.frames.at(-1).messages;
  assert.equal(expired.length, 1);
  assert.equal(expired[0][0], 0x44);
  assert.equal(Buffer.from(expired[0]).readUInt32LE(4), 1);
  assert.ok(g.book.tracks.has(1));
  assert.ok(g.mapTracks.has(2), 'ground exemption');
  assert.equal(raw.frames.at(-1).messages[0][0], 0x55);
  send(1, 16_000_000_000n, 2);
  assert.equal(map.frames.at(-1).messages.length, 0);
  assert.ok(!g.checkpoints.at(-1).mapTracks.some(u => u.readUInt32LE(4) === 1));
  send(1, 17_000_000_000n, 4096); // accepted repeated position at identical coordinates
  assert.equal(map.frames.at(-1).messages[0][0], 0x55);
  send(2, 18_000_000_000n, 256); // takeoff with old coordinates
  assert.ok(!g.mapTracks.has(2));
  g.onBookReplaced(false, 33_000_000_000n);
  assert.equal(g.mapTracks.size, 0, 'snapshot delivery does not refresh coordinates');
  g.onBookReplaced(true);
  assert.equal(g.mapTime, 0n);
  send(1, 1n, 1);
  assert.ok(g.mapTracks.has(1), 'new session may start at a lower timestamp');
});
