const {createHash, randomUUID} = require('node:crypto');
const {spawn} = require('node:child_process');
const {createWriteStream, readFileSync, rmSync} = require('node:fs');
const {access, copyFile, link, lstat, mkdir, mkdtemp, open, readFile, readdir, rm, stat} = require('node:fs/promises');
const http = require('node:http');
const https = require('node:https');
const {tmpdir} = require('node:os');
const {dirname, join} = require('node:path');
const {createInterface} = require('node:readline');
const {Readable, Transform} = require('node:stream');
const {pipeline} = require('node:stream/promises');
const {pathToFileURL} = require('node:url');

const maxRecording = 32 * 1024 ** 3;
// A seek restarts the publisher, which replays everything before the target
// unpaced. Allow the usual two minutes plus the estimated recording bytes before
// the target at 1 MB/s. Measured on a loaded laptop: 3.6 to 9 MB/s.
const startFloorMs = 120_000;
const fastForwardBytesPerSecond = 1e6;
function startTimeoutMs(bytes, positionMs, durationMs, {floorMs = startFloorMs,
  bytesPerSecond = fastForwardBytesPerSecond} = {}) {
  const share = durationMs > 0 ? Math.min(1, Math.max(0, positionMs / durationMs)) : 0;
  const before = Math.min(bytes, maxRecording) * share;
  return Math.ceil(floorMs + before / bytesPerSecond * 1000);
}

// Prepared recordings and captures (each up to 32 GiB) live in one directory
// per dashboard process, <tmp>/spring-dashboard-<uid>/<pid>-XXXXXX. A dashboard
// that was killed cannot remove its own; the next one removes directories of
// that form whose process is gone. Nothing else in the root is touched.
const scratchEntry = /^(\d+)-[A-Za-z0-9]{6}$/;
const scratchDirs = new Set(); // this process's own, which are in use
function ownDirectory(info) {
  return info.isDirectory() && !info.isSymbolicLink() &&
    (typeof process.getuid !== 'function' || info.uid === process.getuid());
}
function processRunning(pid) {
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code === 'EPERM';
  }
}
async function prepareScratch(root) {
  try {
    await mkdir(root, {mode: 0o700});
  } catch (error) {
    if (error.code !== 'EEXIST') throw error;
  }
  if (!ownDirectory(await lstat(root))) throw new Error('Temporary directory ' + root + ' is not ours.');
  for (const name of await readdir(root)) {
    const match = scratchEntry.exec(name);
    const path = join(root, name);
    if (!match || scratchDirs.has(path) ||
        (Number(match[1]) !== process.pid && processRunning(Number(match[1])))) continue;
    try {
      if (!ownDirectory(await lstat(path)) || scratchDirs.has(path)) continue;
      await rm(path, {recursive: true, force: true});
      console.log('Removed recordings left by an earlier dashboard: ' + path);
    } catch (error) {
      console.error('Could not remove ' + path + ':', error.message);
    }
  }
  const dir = await mkdtemp(join(root, process.pid + '-'));
  scratchDirs.add(dir);
  return dir;
}
const loopback = '127.0.0.1';
const playbackRates = require('./playback-rates.cjs');
const beamPresets = require('./beam-replay-presets.json');
const beamSamples = new Map(beamPresets.map(p => [p.id, p]));
// Full RX1 replays share their matching excerpt's sample zero.
const knownSamples = [...beamPresets, {id: 'dec09-later', bytes: 2735763,
  sha256: 'b1f069689b4a0e41f80bc862fdb67a18df9e07ea5c630af3f004c88af3a0195c'},
  {id: 'dec14-192114', bytes: 4496741,
    sha256: 'f4d85254bf9f19582897a4eb2117c0ed4019aad20ddd34f6b83a32abf18f02bf'}];

// Playback starts at the first published RX1 frame, which can follow silence in the IQ file.
async function firstSampleSeconds(path) {
  const file = await open(path, 'r');
  try {
    const prefix = Buffer.alloc(80); // ADSBREC header and first record's two clocks
    const {bytesRead} = await file.read(prefix, 0, prefix.length, 0);
    const hz = prefix.readUInt32LE(12);
    if (bytesRead < prefix.length || prefix.toString('ascii', 0, 8) !== 'ADSBREC1' ||
        prefix.readUInt16LE(10) !== 64 || !hz || prefix.toString('ascii', 64, 72) === 'ADSBEND1') return null;
    return Number(prefix.readBigUInt64LE(72)) / hz;
  } finally {
    await file.close();
  }
}

async function matchBeamSample(path) {
  const {size} = await stat(path);
  const candidates = knownSamples.filter(sample => sample.bytes === size);
  if (!candidates.length) return null;
  const hash = createHash('sha256').update(await readFile(path)).digest('hex');
  const match = candidates.find(sample => sample.sha256 === hash);
  return match ? {recording: match.id, firstSampleSeconds: await firstSampleSeconds(path)} : null;
}

async function saveRecording(input, length, path) {
  if (!Number.isSafeInteger(length) || length <= 0 || length > maxRecording) {
    throw new Error('Choose a nonempty capture of at most 32 GiB.');
  }
  let received = 0;
  const limit = new Transform({
    transform(chunk, encoding, done) {
      received += chunk.length;
      if (received > length) done(new Error('The recording exceeded its supplied length.'));
      else done(null, chunk);
    }
  });
  await pipeline(input, limit, createWriteStream(path, {flags: 'wx'}));
  if (received !== length) throw new Error('The recording upload was incomplete.');
}

function startPublisher(replay, publisher) {
  const port = replay.gateway.feed.feedPort();
  const child = spawn(publisher, [
    replay.path, '--feed', loopback + ':' + port, '--bind', loopback,
    '--retransmit-port', '0', '--snapshot-port', '0',
    '--speed', String(replay.rate), '--no-flush', '--dashboard-clock', '--start-ns', String(Math.round(replay.positionMs * 1e6)),
    ...(replay.paused ? ['--start-paused'] : [])
  ], {stdio: ['pipe', 'pipe', 'pipe'], env: {...process.env, ADSB_FORECAST_OBSERVATIONS: '1'}});
  replay.child = child;
  child.stdin.on('error', error => replay.onCommand?.(error));
  child.once('close', () => replay.onCommand?.(new Error('The replay publisher closed.')));
  let errorOutput = '';
  child.stderr.setEncoding('utf8').on('data', (chunk) => {
    errorOutput = (errorOutput + chunk).slice(-1000);
  });
  replay.closed = new Promise((resolve) => {
    child.once('close', () => resolve());
  });
  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error('The replay publisher did not start.')),
      replay.startTimeoutMs ?? startFloorMs);
    child.once('error', (error) => {
      clearTimeout(timeout);
      reject(error);
    });
    child.once('close', (code) => {
      clearTimeout(timeout);
      reject(new Error(errorOutput.trim() || 'The recording could not be replayed (exit ' + code + ').'));
    });
    const lines = createInterface({input: child.stdout});
    lines.on('line', (line) => {
      if (line.startsWith('forecast ')) { replay.gateway.forecastObservations.accept(line); return; }
      const duration = /^recording duration_ns (\d+)$/.exec(line);
      if (duration) replay.durationMs = Number(duration[1]) / 1e6;
      const state = /^playback (paused|playing|ended) (\d+) ([\d.]+)$/.exec(line);
      if (state) {
        replay.positionMs = Number(state[2]) / 1e6;
        replay.rate = Number(state[3]);
        replay.paused = state[1] === 'paused';
        replay.ended = state[1] === 'ended';
        replay.startedAtMs = Date.now();
        clearTimeout(timeout);
        resolve();
        replay.onCommand?.();
        return;
      }
      const match = /^session\s+\S+\s+feed\s+\S+\s+retransmit\s+127\.0\.0\.1:(\d+)\s+snapshot\s+127\.0\.0\.1:(\d+)/.exec(line);
      if (!match) return;
      replay.gateway.feed.opts.retransmit.port = Number(match[1]);
      replay.gateway.feed.opts.snapshot.port = Number(match[2]);
    });
  });
}

function captureTool(args, request) {
  return new Promise((resolve, reject) => {
    const processGroup = process.platform !== 'win32';
    const child = spawn(process.env.PYTHON || 'python3', args, {
      detached: processGroup, stdio: ['pipe', 'pipe', 'pipe']
    });
    const stopTools = () => {
      if (!child.pid) return;
      try {
        if (processGroup) process.kill(-child.pid, 'SIGTERM');
        else child.kill();
      } catch (error) {
        if (error.code !== 'ESRCH') console.error(error.message);
      }
    };
    process.once('exit', stopTools);
    let result = '';
    let detail = '';
    child.stdout.setEncoding('utf8').on('data', chunk => { result += chunk; });
    child.stderr.setEncoding('utf8').on('data', chunk => { detail = (detail + chunk).slice(-2000); });
    child.stdin.on('error', error => { if (error.code !== 'EPIPE') reject(error); });
    child.on('error', reject);
    child.on('close', code => {
      process.off('exit', stopTools);
      if (code === 0) resolve(result);
      else reject(new Error(detail.trim() || 'Could not read this capture.'));
    });
    child.stdin.end(JSON.stringify(request));
  });
}

// Relay only the configured gateway's WebSocket handshake. Cookies and other
// dashboard request headers belong to the dashboard and stay there.
function connectUsualGateway(target, req, socket, head) {
  const url = new URL(target);
  url.protocol = url.protocol === 'wss:' ? 'https:' : 'http:';
  const transport = url.protocol === 'https:' ? https : http;
  const upstream = transport.request(url, {headers: {
    Connection: 'Upgrade', Upgrade: 'websocket', Origin: req.headers.origin,
    'Sec-WebSocket-Version': '13', 'Sec-WebSocket-Key': req.headers['sec-websocket-key']
  }});
  const abort = () => upstream.destroy();
  socket.once('close', abort);
  socket.on('error', () => socket.destroy());
  upstream.on('error', () => socket.destroy());
  upstream.on('response', res => { res.destroy(); socket.destroy(); });
  upstream.on('upgrade', (res, peer, initial) => {
    socket.off('close', abort);
    if (socket.destroyed) { peer.destroy(); return; }
    peer.on('error', () => socket.destroy());
    peer.once('close', () => socket.destroy());
    socket.once('close', () => peer.destroy());
    socket.write('HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n' +
      'Sec-WebSocket-Accept: ' + res.headers['sec-websocket-accept'] + '\r\n\r\n');
    if (initial.length) socket.write(initial);
    if (head.length) peer.write(head);
    socket.pipe(peer).pipe(socket);
  });
  upstream.end();
}

function registerReplay(app, {dashboardPort, usualGateway, addressFile, workbenchOrigin, gatewayModule, publisher, captureScript,
  scratchRoot = join(tmpdir(), 'spring-dashboard-' + (process.getuid?.() ?? 'user')), startTimeout}) {
  const allowedOrigins = ['http://127.0.0.1:' + dashboardPort, 'http://localhost:' + dashboardPort];
  let scratchDir;
  const scratch = prepareScratch(scratchRoot).then(dir => { scratchDir = dir; return dir; });
  scratch.catch(error => console.error('Replay temporary directory:', error.message));
  let capture;
  let expiry;
  async function clearCapture() {
    clearTimeout(expiry);
    const old = capture;
    capture = undefined;
    if (old) await rm(old.dir, {recursive: true, force: true});
  }
  function expireCapture() {
    clearTimeout(expiry);
    expiry = setTimeout(() => {
      if (busy) expireCapture();
      else clearCapture().catch(console.error);
    }, 30 * 60_000);
    expiry.unref();
  }
  let active;
  // Serve the existing bootstrap configuration directly for the usual feed.
  // A tab opened on a replay uses a stable local endpoint for reconnects.
  const replayAddress = readFileSync(addressFile, 'utf8') +
    "\nwindow.group05Gateway = 'ws://' + location.host + '/gateway/ws';\n";
  app.get('/gateway-address.js', (req, res, next) => {
    res.set('Cache-Control', 'no-store');
    if (active) res.type('js').send(replayAddress);
    else next();
  });
  let pending;
  let busy = false;
  process.once('exit', () => {
    for (const replay of [active, pending, capture]) replay?.child?.kill('SIGKILL');
    if (!scratchDir) return;
    try { rmSync(scratchDir, {recursive: true, force: true}); }
    catch (error) { console.error('Could not clean up recordings:', error.message); }
  });
  // Without a handler, these signals end Node without running 'exit' handlers.
  for (const [signal, code] of [['SIGINT', 130], ['SIGTERM', 143], ['SIGHUP', 129]]) {
    process.once(signal, () => process.exit(code));
  }

  async function dispose(replay) {
    if (!replay) return;
    if (replay.child) {
      if (replay.child.exitCode === null && !replay.child.signalCode) replay.child.kill('SIGKILL');
      await replay.closed;
    }
    if (replay.gateway?.server) await replay.gateway.stop();
    else replay.gateway?.feed.close();
    await rm(replay.dir, {recursive: true, force: true});
  }

  function authorized(req, res) {
    if (allowedOrigins.includes(req.get('Origin')) && req.get('X-IQ-Workbench') === '1') return true;
    res.status(403).json({error: 'Start replay from the local Spring dashboard.'});
    return false;
  }

  function playbackState(replay) {
    return {replayId:replay.id, positionMs:replay.positionMs, startedAtMs:replay.startedAtMs,
      rate:replay.rate, paused:replay.paused, ended:Boolean(replay.ended), durationMs:replay.durationMs};
  }
  async function start(req, res, getRecording, importedIQ = false, positionMs = 0, paused = false, rate = 1, durationMs = 0) {
    if (!authorized(req, res)) return;
    if (busy) return res.status(409).json({error: 'A replay request is already in progress.'});
    busy = true;
    try {
      await access(publisher).catch(() => {
        throw new Error('Build adsb-publish in the dashboard’s configured IQ build directory.');
      });
      const dir = await mkdtemp(join(await scratch, 'feed-'));
      pending = {id:randomUUID(), dir, path:join(dir, 'recording.adsbrec'), positionMs, paused, importedIQ, rate};
      const captureDay = await getRecording(pending.path);
      pending.captureDay = captureDay;
      pending.startTimeoutMs = startTimeoutMs((await stat(pending.path)).size, positionMs, durationMs, startTimeout);
      const beamPass = await matchBeamSample(pending.path);
      const iqStartSeconds = importedIQ ? await firstSampleSeconds(pending.path) : null;
      const {Gateway} = await import(pathToFileURL(gatewayModule).href);
      // Give every replay its own book, sockets and feed session.
      pending.gateway = new Gateway({
        aircraftTypesPath: null, replayHistory: true,
        listen: {host: loopback, port: 0},
        feedOptions: {
          feed: {host: loopback, port: 0},
          retransmit: {host: loopback, port: 1},
          snapshot: {host: loopback, port: 1}
        }
      });
      const upgrade = pending.gateway.onUpgrade.bind(pending.gateway);
      pending.gateway.onUpgrade = (request, socket, head) => {
        if (allowedOrigins.includes(request.headers.origin)) upgrade(request, socket, head);
        else socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      };
      await pending.gateway.start();
      await startPublisher(pending, publisher);
      if (/^\d{4}-\d{2}-\d{2}$/.test(captureDay) && pending.durationMs <= 86400000)
        pending.gateway.forecastObservations.captureDay = captureDay;
      const previous = active;
      active = pending;
      pending = undefined;
      await dispose(previous);
      // Keep the prepared file until replacement or Stop so even an ended replay can seek.
      res.status(201).json({
        websocketUrl: 'ws://127.0.0.1:' + active.gateway.address().port + '/gateway/map/ws',
        ...playbackState(active), beamPass, iqStartSeconds
      });
    } catch (error) {
      await dispose(pending).catch(console.error);
      pending = undefined;
      if (!res.destroyed) res.status(400).json({error: error.message});
    } finally {
      busy = false;
    }
  }

  app.post('/api/workbench/capture', async (req, res) => {
    if (!authorized(req, res)) return;
    if (busy) return res.status(409).json({error: 'Another replay request is in progress.'});
    busy = true;
    try {
      const name = decodeURIComponent(req.get('X-Capture-Name') || '');
      const offset = Number(req.get('X-SigMF-Meta-Bytes') || 0);
      if (!name || name.length > 1024 || !Number.isSafeInteger(offset) || offset < 0 ||
          offset > 32 * 1024 ** 2 || !req.is('application/octet-stream')) {
        throw new Error('Invalid capture upload.');
      }
      await clearCapture();
      const dir = await mkdtemp(join(await scratch, 'capture-'));
      capture = {dir, path: join(dir, 'input'), id: randomUUID()};
      await saveRecording(req, Number(req.get('Content-Length')), capture.path);
      capture.choices = JSON.parse(await captureTool([captureScript, 'inspect', capture.path], {name, offset}));
      expireCapture();
      res.json({id: capture.id, choices: capture.choices.map(({name, kind, format, rate}) =>
        ({name, kind, format, rate}))});
    } catch (error) {
      await clearCapture().catch(console.error);
      if (!res.destroyed) res.status(400).json({error: error.message});
    } finally {
      busy = false;
    }
  });
  app.post('/api/workbench/capture/:id/:index/analysis', async (req, res) => {
    if (!authorized(req, res)) return;
    if (busy) return res.status(409).json({error: 'Another replay request is in progress.'});
    const index = Number(req.params.index);
    const plan = capture?.id === req.params.id && Number.isSafeInteger(index) && capture.choices[index];
    if (!plan) return res.status(400).json({error: 'Choose a listed recording.'});
    busy = true;
    try {
      expireCapture();
      // Only pair explicit RX1/RX2 siblings in the same archive and capture interval.
      const mate = plan.name.replace(/_rx1\.dat$/i, '_rx2.dat');
      const companion = plan.kind === 'iq' && plan.container !== 'file' && mate !== plan.name &&
        capture.choices.find(c => c.name === mate && c.kind === 'iq' && c.size <= 1024 ** 3);
      const options = {format: req.get('X-IQ-Format'), rate: Number(req.get('X-IQ-Rate'))};
      const json = await captureTool([captureScript, 'import', capture.path],
        {plan, options, origin: workbenchOrigin, companion: companion || null});
      res.json(JSON.parse(json));
    } catch (error) {
      res.status(400).json({error:error.message});
    } finally {
      busy = false;
    }
  });
  app.post('/api/workbench/replay/capture/:id/:index', (req, res) => start(req, res, async path => {
    if (!capture || capture.id !== req.params.id) throw new Error('The capture expired. Choose the file again.');
    const index = Number(req.params.index);
    if (!Number.isSafeInteger(index) || !capture.choices[index]) throw new Error('Choose a listed capture.');
    expireCapture();
    const options = {format: req.get('X-IQ-Format'), rate: Number(req.get('X-IQ-Rate'))};
    const day = await captureTool([captureScript, 'convert', capture.path, dirname(publisher), path],
      {plan: capture.choices[index], options});
    return day.trim();
  }));
  app.post('/api/workbench/replay', (req, res) => start(req, res, async (path) => {
    if (!req.is('application/octet-stream')) throw new Error('Choose an .adsbrec file.');
    await saveRecording(req, Number(req.get('Content-Length')), path);
  }));
  app.post('/api/workbench/replay/beamforming', (req, res) => {
    const preset = beamSamples.get(req.query.recording ?? 'dec09-later');
    if (!preset) return res.status(400).json({error: 'Unknown beamforming recording.'});
    return start(req, res, path => copyFile(join(__dirname, preset.file), path));
  });
  app.post('/api/workbench/replay/run/:id', (req, res) => start(req, res, async (path) => {
    if (!/^[a-f0-9]{16}$/.test(req.params.id)) throw new Error('Choose a completed Workbench run.');
    const runUrl = workbenchOrigin + '/api/runs/' + req.params.id;
    let captureDay;
    // Replay becomes available independently of carrier fitting and phase calibration.
    for (;;) {
      const info = await fetch(runUrl, {redirect:'error', signal:AbortSignal.timeout(10_000)});
      if (!info.ok) throw new Error('The workbench run is unavailable.');
      const state = await info.json();
      if (state.mapStatus !== 'running') {
        if (state.mapStatus === 'error') throw new Error(state.mapError);
        captureDay = state.captureDay;
        break;
      }
      if (res.destroyed) throw new Error('Replay request closed.');
      await new Promise(resolve => setTimeout(resolve, 350));
    }
    const response = await fetch(runUrl + '/scenario.adsbrec', {
      redirect: 'error', signal: AbortSignal.timeout(60_000)
    });
    if (!response.ok) {
      await response.body?.cancel();
      throw new Error('This Workbench run has no exported recording.');
    }
    await saveRecording(Readable.fromWeb(response.body), Number(response.headers.get('content-length')), path);
    return captureDay;
  }, true));
  app.post('/api/workbench/replay/:id/control/:action', async (req, res) => {
    if (!authorized(req, res)) return;
    if (busy) return res.status(409).json({error:'A replay request is in progress.'});
    const replay = active;
    if (!replay || replay.id !== req.params.id) return res.status(409).json({error:'This recording has been replaced.'});
    const action = req.params.action;
    if (action === 'seek') {
      const offset = Number(req.query.ms);
      if (!Number.isFinite(offset) || offset < 0 || offset > replay.durationMs || !['0','1'].includes(req.query.paused))
        return res.status(400).json({error:'Invalid replay position.'});
      return start(req, res, async path => {
        await link(replay.path, path);
        return replay.captureDay;
      }, replay.importedIQ, offset, req.query.paused === '1', replay.rate, replay.durationMs);
    }
    let command;
    const rate = Number(req.query.rate);
    if (action === 'speed') {
      const index = playbackRates.indexOf(rate);
      if (index < 0) return res.status(400).json({error:'Unsupported playback speed.'});
      if (replay.ended) replay.rate = rate;
      if (replay.rate === rate) return res.json(playbackState(replay));
      command = String(index);
    } else {
      if (action !== 'pause' && action !== 'resume') return res.status(400).json({error:'Unknown playback control.'});
      if (replay.ended || replay.paused === (action === 'pause')) return res.json(playbackState(replay));
      command = action === 'pause' ? 'P' : 'R';
    }
    busy = true;
    try {
      await new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error('Publisher did not acknowledge playback control.')), 5000);
        replay.onCommand = error => { clearTimeout(timeout); error ? reject(error) : resolve(); };
        replay.child.stdin.write(command);
      });
      // EOF can arrive while a speed command is in flight. Retain the choice for Replay.
      if (replay.ended && action === 'speed') replay.rate = rate;
      res.json(playbackState(replay));
    } catch (error) {
      res.status(409).json({error:error.message});
    } finally {
      replay.onCommand = null;
      busy = false;
    }
  });

  app.delete('/api/workbench/replay', async (req, res) => {
    if (!authorized(req, res)) return;
    if (busy) return res.status(409).json({error: 'A replay request is already in progress.'});
    busy = true;
    try {
      const previous = active;
      active = undefined;
      await dispose(previous);
      res.sendStatus(204);
    } finally {
      busy = false;
    }
  });

  // Existing connections keep their feed. New tabs and reconnects join the
  // selected recording until the Workbench returns to the configured feed.
  return (req, socket, head) => {
    if (req.url !== '/gateway/ws' || !allowedOrigins.includes(req.headers.origin) ||
        !req.headers['sec-websocket-key']) {
      socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      return;
    }
    if (active) {
      req.url = '/gateway/map/ws';
      active.gateway.onUpgrade(req, socket, head);
    }
    else connectUsualGateway(usualGateway, req, socket, head);
  };
}

module.exports = {registerReplay, maxRecording, matchBeamSample, firstSampleSeconds, startTimeoutMs};
