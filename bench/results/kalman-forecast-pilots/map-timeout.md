# Airborne map timeout replay verification

All six WebSocket clients matched the expected aircraft table on every checked frame. Each recording ran at 16× speed with one client connected from the start and another joining halfway through. The verifier reconstructed the expected table at each frame's sequence number from the publisher state and the position fixes accepted by the decoder. It also checked that visible on-ground entries persisted during position gaps. [Replay verifier](../../group05/check-map-timeout.mjs)

| RX1 recording | Publisher messages | Frames checked from start | Frames checked after halfway join | Airborne timeout removals | Returns on fresh fix |
|---|---:|---:|---:|---:|---:|
| Nov 30, 2026 | 48,113 | 2,328 | 1,137 | 508 | 392 |
| Dec 8, 2026 | 64,867 | 3,341 | 1,620 | 481 | 355 |
| Dec 14, 2026 | 15,233 | 842 | 371 | 64 | 36 |

Removal and return counts are transitions observed by the first client for tracks with a map-renderable altitude. One aircraft can contribute multiple transitions. WebSocket batching can change the sampled counts slightly on a rerun. The pass criterion is agreement on every delivered frame.

In the Dec 8 capture, one aircraft had its last fix at 8.196 s. The client observed the removal at 23.381 s, then received the aircraft again at 33.544 s after a fix at 33.405 s. A separate 1× replay of the first 90 seconds confirmed the same disappearance and return in the dashboard's aircraft selector.

## Reproduce with the saved RX1 inputs

Build the tools from this branch and run the commands below once for each input. Use a temporary path for the imported capture. The verifier needs Node 22 and local loopback sockets.

~~~sh
cmake -S core -B core/build/map-timeout -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
cmake --build core/build/map-timeout --target adsb-beast-import adsb-decode adsb-replay adsb-publish
tools=core/build/map-timeout/tools
"$tools/adsb-beast-import" "$RX1_BEAST" -o "$CAPTURE"
node bench/group05/check-map-timeout.mjs "$tools" "$CAPTURE"
~~~

| Beast input | SHA-256 |
|---|---|
| 20261130_rx1-clean.beast | `00ed23eff18003d20e7c608a355800647432ebf11a8aff47a50ebce0dffa1817` |
| 20261208_rx1-clean.beast | `955e3fbf985b6c7a1acf75381ad3b05c8d8ac3dd8ba738d2014cc6302f1127c2` |
| 20261214T192114.916818175_rx1.beast | `fab7a66fdae2e6baa82d4592967fef18fe5620b00bbfefabc03ec003af3c8d5b` |
