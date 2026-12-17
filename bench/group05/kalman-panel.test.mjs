// The staged panel imports the shared gateway models from ./gateway/.
import assert from 'node:assert/strict';
import { cp, mkdtemp, rm, symlink } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

const stage = await mkdtemp(join(tmpdir(), 'kalman-panel-test-'));
after(() => rm(stage, { recursive: true, force: true }));
await cp(new URL('./kalman-panel.mjs', import.meta.url), join(stage, 'kalman-panel.mjs'));
await symlink(new URL('../../gateway/src/', import.meta.url), join(stage, 'gateway'), 'dir');
const { automaticTrack } = await import(pathToFileURL(join(stage, 'kalman-panel.mjs')));

const positions = [1000, 3000].map(timestamp => ({ timestamp, lat: 42, lon: -87, altitude: 5000 }));
const sparse = { aircraft: {}, positions: positions.slice(0, 1), velocities: [] };
const baseline = { aircraft: {}, positions, velocities: [] };
const fromVelocity = { ...sparse, aircraft: { gs: 200, track: 0 } };
const ready = { ...baseline, velocities: [1000, 3000].map(timestamp => ({ timestamp, track: 0, speed: 200 })) };

test('automatic waits for motion, uses positions alone and recovers after expiry', () => {
  const tracks = new Map([['A', sparse]]);
  assert.equal(automaticTrack(tracks, undefined, 3000, true), undefined);
  tracks.set('A', baseline);
  assert.equal(automaticTrack(tracks, undefined, 3000, true), 'A');
  assert.equal(automaticTrack(tracks, 'A', 18001, true), undefined);
  tracks.set('A', { ...fromVelocity, positions: [{ ...positions[0], timestamp: 18002 }] });
  assert.equal(automaticTrack(tracks, undefined, 18002, true), 'A');
});

test('automatic prefers a turn-ready aircraft, holds it, and switches when it leaves', () => {
  const tracks = new Map([['A', fromVelocity], ['B', ready], ['C', ready]]);
  assert.equal(automaticTrack(tracks, 'A', 3000, true), 'B');
  assert.equal(automaticTrack(tracks, 'C', 3000, true), 'C');
  assert.equal(automaticTrack(tracks, 'A', 3000, false), 'A');
  tracks.delete('C');
  assert.equal(automaticTrack(tracks, 'C', 3000, true), 'B');
  tracks.clear();
  assert.equal(automaticTrack(tracks, 'B', 3000, true), undefined);
});
