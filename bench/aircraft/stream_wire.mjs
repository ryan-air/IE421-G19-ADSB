// Bounded-memory v1 round trip including deletions and chunk boundaries.
import { createGunzip } from 'node:zlib';
import { pipeline } from 'node:stream/promises';
import { createReadStream } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { decodeTrackUpdate, encodeTrackUpdate, decodeTrackDelete, encodeTrackDelete }
  from '../../protocol/generated/feed_messages.mjs';

export async function verify(chunks, profile = false) {
  const addresses = profile ? [new Set(),new Set()] : null;
  let positions = 0;
  const scratch = Buffer.alloc(72);
  const out = new DataView(scratch.buffer,scratch.byteOffset,scratch.length);
  let carry = Buffer.alloc(0), updates = 0, deletes = 0;
  for await (const chunk of chunks) {
    const data = carry.length ? Buffer.concat([carry,chunk]) : chunk;
    let pos = 0;
    while (pos+2 <= data.length) {
      const n = data.readUInt16LE(pos);
      if (n!==72 && n!==16) throw Error('size');
      if (pos+2+n > data.length) break;
      const raw = data.subarray(pos+2,pos+2+n);
      if (raw[1]!==1 || raw[0] !== (n===72 ? 85 : 68)) throw Error('header');
      const view = new DataView(raw.buffer,raw.byteOffset,n);
      if (n===72) {
        const message = decodeTrackUpdate(view);
        encodeTrackUpdate(message,out);
        if (profile) {
          addresses[(message.flags >> 2) & 1].add(message.icao);
          if (message.update_mask & 1) positions++;
        }
        updates++;
      } else {
        encodeTrackDelete(decodeTrackDelete(view),out);
        deletes++;
      }
      if (!raw.equals(scratch.subarray(0,n))) throw Error('round trip');
      pos+=2+n;
    }
    carry = Buffer.from(data.subarray(pos));
  }
  if (carry.length || !updates) throw Error('incomplete stream');
  if (!profile) return {updates,deletes};
  return {updates,deletes,positions,icao:addresses[0].size,nonIcao:addresses[1].size};
}

if (import.meta.url===pathToFileURL(process.argv[1]).href) {
  const start = performance.now();
  const file = process.argv[2];
  if (!file) throw Error('Supply a v1 replay stream (.bin or .bin.gz)');
  const stages = file.endsWith('.gz') ? [createGunzip()] : [];
  const result = await pipeline(createReadStream(file), ...stages, chunks => verify(chunks,true));
  console.log(JSON.stringify({...result,ms:performance.now()-start,peakKiB:process.resourceUsage().maxRSS}));
}
