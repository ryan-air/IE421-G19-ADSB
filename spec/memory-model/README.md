# Memory-model verification of the lock-free rings

Two lock-free structures move data between pipeline stages and subscribers.
The [core workflow](../../.github/workflows/core.yml) tests their C++
implementations and checks bounded C models of the same ordering rules.

| Structure | Code | Model |
|---|---|---|
| SPSC queue between pipeline stages | [`spsc_ring.hpp`](../../core/include/adsb/common/spsc_ring.hpp) | [`spsc_ring.c`](spsc_ring.c) |
| Shared-memory broadcast ring, slot seqlock | [`shm_ring.hpp`](../../core/include/adsb/feed/shm_ring.hpp) (`RingView::write` / `read`) | [`shm_slot.c`](shm_slot.c) |

1. **ThreadSanitizer** checks for races in the C++ executions that run.
   From `core/`, [build and test](../../core/README.md#build-and-test)
   with the `tsan` preset. TSan does not model `atomic_thread_fence`, so
   the instrumented build uses the fence-free shared-memory protocol.
   GenMC checks both forms.
2. **Stress runs on real hardware** use [`adsb-ring-stress`](../../core/tools/adsb_ring_stress.cpp)
   for 60 s each on x86 and ARM in CI. The queue must deliver every message
   exactly once and in order. A broadcast reader may fall behind and report
   a lap. Every message it accepts must be intact and in increasing order.
3. **GenMC model checking** in [`run.sh`](run.sh) explores the executions
   allowed by RC11 for small C models of each protocol.

## GenMC models

`spsc_ring.c` (`-DBATCH`: `try_push_n` / `try_pop_n`): capacity 2, four
messages, so the ring is full, empty, and wraps. Slots are plain memory as in
the C++ ring, so any missing ordering is a **data race** GenMC reports; the
consumer also asserts order and intact contents.

`shm_slot.c` (default: the fence form normal builds compile; `-DTSAN_FORM`: the
fence-free form): one writer laps one reader (1 slot / 3 messages, 2 slots / 4
messages). The reader asserts that every message it accepts is intact (no
word from another lap), that messages come in order, and resumes after a lap
the way `RingView::resume_after_lap` does. More readers add nothing (readers
never write shared memory) and multiply the state space.

**Mutants.** Each ordering, and each step of the slot protocol, is a macro.
`run.sh` checks the six correct models and 20 mutants (every acquire or release
weakened to relaxed, the busy marker removed, the re-check after the copy
removed, each fence removed); every mutant must be caught, or the run fails.
That is what shows the models are strong enough to find a real bug. The stress
test could not catch one of them (the SPSC consumer freeing a slot with a
relaxed store, a load-store reordering Apple's cores rarely perform); GenMC
catches it in the first execution.

**Finding.** The first run of `shm_slot.c` disproved an assumption in the
callers: after `read()` reports a lap, `next_seq()` is not necessarily past the
lapped message. A lap seen through the writer's busy marker (or the re-check
after the copy) does not synchronize with the writer's `next_seq` store, so a
reader can see the lap and still read an old head, even one below the message
it expected. `read()` itself was always correct (it never returned a torn or
wrong message), but `adsb-shm-bench`, two tests, and the stress tool resumed
at `next_seq()` and could step backwards (the stress tool even counted it as a
violation). Fixed with `RingView::resume_after_lap(seq)` (never below
`seq + 1`) and a unit test of that state; `run.sh` keeps the counterexample as
an expected failure (`-DCHECK_HEAD`). `ShmSubscriber` was not affected: after a
lap it resynchronizes from a snapshot, and a stale `oldest()` only causes one
more lap and resync.

**Limits.** GenMC checks the C transcriptions within the bounds above.
Keep their ordering and control flow synchronized with the C++ code.
The production version 2 shared-memory ring holds up to **72 bytes** per
message (nine 64-bit words) in a 128-byte slot. The model uses just two
payload words and a separate length to expose a torn read.

## Running

Run these commands from the repository root. The [build script](build-genmc.sh)
installs Ubuntu packages including LLVM 19 and builds GenMC v0.20.0. On macOS,
use Docker to run the checks in a temporary Ubuntu container.

```bash
docker run --rm -v "$PWD":/src:ro ubuntu:24.04 bash -c \
  "cp -r /src/spec /tmp/spec && G=\$(bash /tmp/spec/memory-model/build-genmc.sh) && GENMC=\$G bash /tmp/spec/memory-model/run.sh"
```

On Ubuntu 24.04 the build script uses `sudo` for package installation when
needed. If GenMC is already installed, set `genmc_path` to its executable
path and run the second line.

```bash
genmc_path="$(bash spec/memory-model/build-genmc.sh)"
GENMC="$genmc_path" bash spec/memory-model/run.sh
```

Expect 27 passing checks. These include six correct configurations, 20
deliberate mutations and the expected `CHECK_HEAD` counterexample.

To run the hardware stress test independently, build the C++ target and
set the duration in seconds. The command below matches CI's duration.

```bash
cmake -S core -B core/build/stress -DCMAKE_BUILD_TYPE=Release -DADSB_BUILD_TESTS=OFF
cmake --build core/build/stress --target adsb-ring-stress --parallel 4
core/build/stress/tools/adsb-ring-stress --seconds 60 --seed 7
```
