// Locally supplied clean decoder observations. Match both the wire session
// and the exact event-time cutoff, including when serving historical snapshots.
const agesMs = { motion: 6000, air: 6000, intent: 15000, emergency: 15000, advisory: 6000 };

export class ForecastObservations {
  sessions = new Map();

  accept(line) {
    if (!line.startsWith('forecast ') || line.length > 2048) return;
    const match = /^forecast ([a-f0-9]{20}) (\d{1,8}) (\d{1,20}) (\w+) (\{.*\})$/.exec(line);
    if (!match) return;
    const [, sessionHex, address, time, kind, json] = match;
    if (kind !== 'clock' && kind !== 'site' && !Object.hasOwn(agesMs, kind)) return;
    let value;
    try { value = JSON.parse(json); } catch { return; }
    const key = Buffer.from(sessionHex, 'hex').toString('latin1');
    let session = this.sessions.get(key);
    if (!session) {
      if (this.sessions.size >= 4) this.sessions.delete(this.sessions.keys().next().value);
      this.sessions.set(key, session = { tracks: new Map() });
    }
    if (kind === 'clock') {
      if (Number.isSafeInteger(value.utcMs) && value.utcMs > 0)
        session.clock = {utcMs:value.utcMs, ns:BigInt(time)};
      return;
    }
    if (kind === 'site') {
      if ([value.lat, value.lon, value.heightM].every(Number.isFinite) &&
          Math.abs(value.lat) <= 90 && Math.abs(value.lon) <= 180) session.site = value;
      return;
    }
    const hex = Number(address);
    let track = session.tracks.get(hex);
    if (!track) {
      if (session.tracks.size >= 8192) session.tracks.delete(session.tracks.keys().next().value);
      session.tracks.set(hex, track = {});
    }
    const samples = track[kind] ??= [];
    const ns = BigInt(time);
    if (samples.length && ns < samples.at(-1).ns) return;
    samples.push({ ns, value: { ...value, timestamp: Number(ns / 1_000_000n) } });
    while (samples.length > 128 || ns - samples[0].ns > 40_000_000_000n) samples.shift();
  }

  forUpdate(sessionId, u) {
    const session = this.sessions.get(sessionId);
    if (!session || (u[54] & 4)) return u;
    const track = session.tracks.get(u.readUInt32LE(4));
    const time = u.readBigUInt64LE(8);
    const context = {};
    if (session.clock) context.utcMs = session.clock.utcMs + Number((time-session.clock.ns)/1_000_000n);
    else if (this.captureDay) context.captureDay = this.captureDay;
    if (session.site) context.receiver = session.site;
    for (const [kind, samples] of Object.entries(track ?? {})) {
      const sample = samples.findLast(s => s.ns <= time);
      if (sample && time - sample.ns <= BigInt(agesMs[kind]) * 1_000_000n) context[kind] = sample.value;
    }
    return Object.keys(context).length
      ? Buffer.concat([u, Buffer.from('F1' + JSON.stringify(context))]) : u;
  }
}
