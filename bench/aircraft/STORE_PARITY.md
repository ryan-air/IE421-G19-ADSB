# Real input track-store parity

Complement the synthetic EngineOnFrame workload in core/bench/bench_state.cpp with both existing engine templates, the shared inline replay, receiver metadata, default plausibility and expired-reference settings, no repair, hashing and end-of-stream expiry. This measures full inline processing including hashing. No store or production changes. The program rejects incomplete expiry, capacity losses, malformed recordings and differences in stream hash or selected counters. The Python driver checks the CLI hash too.

Build the release core and tools from the same checkout (measured 16657db, store, track engine and replay headers identical at f16dc42). Use Linux, GCC 14.2, Python 3.12, a CPU permitted by taskset, and export RECEIVER for Beast. Use the same recording order as the table. T is the tools directory inside BUILD. Run from the repository root.

    A=bench/aircraft
    g++ -std=c++20 -O3 -DNDEBUG -Wall -Wextra -Werror -ffp-contract=off -Icore/include "$A/store_parity.cpp" "$BUILD/libadsb_core.a" -pthread -o "$BUILD/store-check"
    taskset -c "$CPU" python3 "$A/store_check.py" "$BUILD/store-check" "$T" "$D8"/ref{1,2}.adsbrec run/0rx{1,2}.beast

One warmup per store then four alternating-order measured pairs per input. Engine construction and file opening excluded. AMD EPYC 9V74 cloud host. Median ns per frame. Same input across repetitions, not independent statistical samples.

|Input|Records|Expired incl flush|Local expired-reference fixes|Flat|Map|
|---|---:|---:|---:|---:|---:|
|Dec 8 RX1|374015|509|51|155.95|163.37|
|Dec 8 RX2|261427|354|46|154.35|157.21|
|Dec 9 development RX1|1806198|1281|329|154.91|160.60|
|Dec 9 development RX2|1179144|1116|336|169.01|174.27|

All 16 pairs favored flat on this host. No differences in output hashes or checked counters. The synthetic 74187-record fixture also matched the CLI. A truncated in-memory copy failed closed. The recordings exercise reuse and expiry, not saturation. Observed timings do not predict another CPU or establish decoder accuracy. Codex assisted with implementation and evaluation.
