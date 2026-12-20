// adsb-publish: replay a recording through decode + track state and publish
// the result as the sequenced UDP feed, with the retransmit and snapshot
// servers running alongside (README_UPDATES.md §9).
//
//   adsb-publish FILE.adsbrec [--feed 239.19.0.1:41900] [--interface ADDR]
//                [--speed max|N] [--batch-us N] [--drop-rate P] [--linger S] ...
//
// Threads: the main thread replays (paced), runs the engine and publishes;
// a second thread runs the recovery servers. When the recording ends the
// session is ended, and the recovery servers keep answering for --linger
// seconds so subscribers can fill the tail.
//
// The last line printed is the digest of the publisher's final book, which a
// subscriber that recovered correctly reproduces exactly (adsb-feed-cli).

#include "adsb/feed/forecast_observations.hpp"
#include <algorithm>
#include <cerrno>
#include <cmath>
#include <csignal>
#include <iterator>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <poll.h>
#include <unistd.h>
#include <string>
#include <thread>

#include "adsb/common/build_config.hpp"
#include "adsb/common/clock.hpp"
#include "adsb/common/thread.hpp"
#include "adsb/feed/net.hpp"
#include "adsb/feed/publisher.hpp"
#include "adsb/feed/conflated_feed.hpp"
#include "adsb/feed/recovery.hpp"
#include "adsb/feed/shm_ring.hpp"
#include "adsb/feed/tx.hpp"
#include "adsb/record/recording.hpp"
#include "adsb/replay/replay.hpp"

namespace {

using namespace adsb;
using namespace adsb::feed;

std::atomic<bool> g_stop{false};
void on_signal(int) { g_stop.store(true); }

// The dashboard restarts a fresh feed session for a seek. Decode its prefix
// without pacing so the gateway has the aircraft book and forecast history.
struct DashboardClock {
  std::uint64_t offset = 0, anchor = 0, last_poll = 0;
  bool enabled = false, paused = false;
  // stdin at end of file (no pipe, /dev/null, the controller went away): no
  // more commands, so playback continues at the current rate. A paused replay
  // that can never be resumed stops instead.
  bool commands_open = true;
  double rate = 1.0;
  static constexpr double rates[] = {0.25, 0.5, 1, 2, 4, 8};

  std::uint64_t position(std::uint64_t now) const {
    if (paused) return offset;
    const auto elapsed_ns = static_cast<double>(now - anchor);
    return offset + static_cast<std::uint64_t>(elapsed_ns * rate);
  }

  void report(const char* state, std::uint64_t ns) const {
    std::printf("playback %s %llu %.2f\n", state, static_cast<unsigned long long>(ns), rate);
    std::fflush(stdout);
  }
  void ready() {
    if (anchor) return;
    anchor = mono_ns();
    report(paused ? "paused" : "playing", offset);
  }
  template <class PollFeed>
  void wait_until(std::uint64_t target, PollFeed poll_feed) {
    if (target <= offset && !anchor) return;
    ready();
    while (!g_stop.load(std::memory_order_relaxed)) {
      const auto now = mono_ns();
      const auto cursor = position(now);
      // Even a busy recording running behind real time must accept controls.
      const bool due = !paused && cursor >= target;
      if (due && now - last_poll < 5'000'000) return;
      last_poll = now;
      poll_feed();
      pollfd input{commands_open ? STDIN_FILENO : -1, POLLIN, 0};  // fd -1: poll only waits
      int wait_ms = 10;
      if (due) wait_ms = 0;
      else if (!paused) {
        const auto remaining_ns = static_cast<double>(target - cursor);
        wait_ms = static_cast<int>(std::min(10.0, std::ceil(remaining_ns / (rate * 1e6))));
      }
      if (::poll(&input, 1, wait_ms) <= 0) {
        if (due) return;
        continue;
      }
      char command;
      const ssize_t got = ::read(STDIN_FILENO, &command, 1);
      if (got < 0 && errno == EINTR) continue;
      if (got != 1) {
        commands_open = false;
        if (paused) { g_stop.store(true); return; }
        continue;
      }
      const bool change_rate = command >= '0' && command <= '5';
      if (!change_rate && command != 'P' && command != 'R') continue;
      const auto instant = mono_ns();
      offset = std::min(target, position(instant));
      anchor = instant;
      if (change_rate) rate = rates[command - '0'];
      else paused = command == 'P';
      report(paused ? "paused" : "playing", offset);
    }
  }
};

[[noreturn]] void usage(int code) {
  std::fprintf(code ? stderr : stdout,
               "usage: adsb-publish FILE.adsbrec [options]\n"
               "feed:\n"
               "  --feed HOST:PORT        destination: multicast group or unicast address (default 239.19.0.1:41900)\n"
               "  --interface ADDR        multicast egress interface address (default: kernel's choice)\n"
               "  --ttl N                 multicast TTL (default 1: stays on the LAN)\n"
               "  --session ID            session id, up to 10 characters; must differ on every start (default: generated)\n"
               "  --batch-us N            batch up to N microseconds per datagram (default 0: one message per datagram)\n"
               "  --heartbeat-ms N        heartbeat after N ms without traffic (default 1000)\n"
               "  --no-publish-ts         leave TrackUpdate.publish_ts_ns at 0 (byte-deterministic feed)\n"
               "recovery:\n"
               "  --bind ADDR             address for the recovery servers (default 0.0.0.0)\n"
               "  --retransmit-port P     UDP retransmit server (default 41901)\n"
               "  --snapshot-port P       TCP snapshot server (default 41902)\n"
               "  --ring N                messages held for retransmission (default 65536)\n"
               "  --linger S              keep serving recovery for S seconds after the end (default 2)\n"
               "replay:\n"
               "  --speed max|N           max, or N x original speed (default 1 = real time)\n"
               "  --dashboard-clock       stdin: P/R pause/resume, 0..5 select 0.25x/0.5x/1x/2x/4x/8x;\n"
               "                          at end of stdin playback continues (a paused replay stops)\n"
               "  --start-ns N            fast-forward dashboard replay N ns from first frame\n"
               "  --start-paused          pause dashboard replay at its start offset\n"
               "  --busy-wait             pace by spinning (precise timing, uses a core)\n"
               "  --no-flush              do not expire the remaining tracks at the end\n"
               "  --cpus P,R              pin publisher and recovery threads (Linux only)\n"
               ADSB_TX_OPTIONS_HELP
               "fault injection:\n"
               "  --drop-rate P           probability a feed drop burst starts at a datagram\n"
               "  --drop-burst N          datagrams per drop burst (default 1)\n"
               "  --reply-drop-rate P     probability a retransmit reply datagram is dropped\n"
               "  --seed N                fault injection seed (default 1)\n"
               "  --drop-only-first N     inject only into the first N feed datagrams\n"
               "  --shm NAME              also publish on a shared-memory ring (e.g. /adsb-feed) for\n"
               "                          subscribers on this host (adsb-shm-cli); loss injection is UDP only\n"
               "  --shm-slots N           ring size in messages, a power of two (default 65536)\n"
               "conflated feed (README_UPDATES.md §10.2; latest state per aircraft at a fixed rate):\n"
               "  --conflate GROUP:PORT   also publish the conflated feed on this group (e.g. 239.19.0.3:41910)\n"
               "  --conflate-hz N         ticks per second, on recording time (default 10)\n"
               "  --conflate-retransmit-port P   (default 41911)    --conflate-snapshot-port P   (default 41912)\n"
               "  --conflate-session ID   (default: unique, from the clock)\n");
  std::exit(code);
}

std::uint64_t parse_u64(const std::string& v) {
  char* end = nullptr;
  const unsigned long long x = std::strtoull(v.c_str(), &end, 10);
  if (v.empty() || *end != '\0') usage(1);
  return x;
}
double parse_prob(const std::string& v) {
  char* end = nullptr;
  const double x = std::strtod(v.c_str(), &end);
  if (v.empty() || *end != '\0' || x < 0.0 || x > 1.0) usage(1);
  return x;
}
std::uint16_t parse_port(const std::string& v) {
  const std::uint64_t p = parse_u64(v);
  if (p > 65535) usage(1);
  return static_cast<std::uint16_t>(p);
}

// Fans the engine's output into the publisher (and the conflated feed) and counts it.
template <typename Pub>
struct PublishSink {
  Pub* pub;
  ConflatedFeed* conf = nullptr;
  std::uint64_t updates = 0, deletes = 0;
  adsb::feed::ForecastObservations forecast{};
  void on_update(const protocol::TrackUpdate& u) {
    ++updates;
    pub->on_update(u);
    if (conf) conf->on_update(u);
  }
  void on_delete(const protocol::TrackDelete& d) {
    ++deletes;
    pub->on_delete(d);
    if (conf) conf->on_delete(d);
  }
};

}  // namespace

int main(int argc, char** argv) {
  std::string path;
  Endpoint feed{"239.19.0.1", 41900};
  UdpSender::Options send_opt;
  Transport transport = Transport::kKernel;
  TxOptions tx_opt;
  std::string session_id, shm_name;
  std::uint64_t shm_slots = kShmDefaultSlots;
  std::string conflate_to, conflate_session;
  ConflatedFeedConfig ccfg;
  PublisherConfig pcfg;
  RecoveryServerConfig rcfg;
  rcfg.retransmit_port = 41901;
  rcfg.snapshot_port = 41902;
  LossConfig feed_loss;
  double speed = 1.0, linger_s = 2.0;
  DashboardClock dashboard;
  bool busy_wait = false, flush_at_end = true;
  int pub_cpu = -1, rec_cpu = -1;

  for (int i = 1; i < argc; ++i) {
    const std::string a = argv[i];
    auto val = [&]() -> std::string {
      if (i + 1 >= argc) usage(1);
      return argv[++i];
    };
    if (a == "-h" || a == "--help") usage(0);
    else if (a == "--feed") { if (!parse_endpoint(val(), feed)) usage(1); }
    else if (a == "--interface") send_opt.interface_host = val();
    else if (a == "--ttl") send_opt.ttl = static_cast<int>(parse_u64(val()) & 0xFF);
    else if (a == "--session") { session_id = val(); if (session_id.empty() || session_id.size() > 10) usage(1); }
    else if (a == "--batch-us") pcfg.max_batch_delay_ns = parse_u64(val()) * 1000;
    else if (a == "--heartbeat-ms") { pcfg.heartbeat_interval_ns = parse_u64(val()) * 1'000'000; if (!pcfg.heartbeat_interval_ns) usage(1); }
    else if (a == "--no-publish-ts") pcfg.stamp_publish_ts = false;
    else if (a == "--bind") rcfg.bind_host = val();
    else if (a == "--shm") shm_name = val();
    else if (a == "--shm-slots") shm_slots = parse_u64(val());
    else if (a == "--conflate") conflate_to = val();
    else if (a == "--conflate-hz") ccfg.hz = std::strtod(val().c_str(), nullptr);
    else if (a == "--conflate-retransmit-port") ccfg.retransmit_port = parse_port(val());
    else if (a == "--conflate-snapshot-port") ccfg.snapshot_port = parse_port(val());
    else if (a == "--conflate-session") { conflate_session = val(); if (conflate_session.empty() || conflate_session.size() > 10) usage(1); }
    else if (a == "--retransmit-port") rcfg.retransmit_port = parse_port(val());
    else if (a == "--snapshot-port") rcfg.snapshot_port = parse_port(val());
    else if (a == "--ring") {
      rcfg.recovery.ring_capacity = parse_u64(val());
      if (!rcfg.recovery.ring_capacity || rcfg.recovery.ring_capacity > RetransmitStore::kMaxCapacity) usage(1);
    }
    else if (a == "--dashboard-clock") dashboard.enabled = true;
    else if (a == "--start-ns") dashboard.offset = parse_u64(val());
    else if (a == "--start-paused") dashboard.paused = true;
    else if (a == "--linger") linger_s = std::strtod(val().c_str(), nullptr);
    else if (a == "--speed") {
      const std::string v = val();
      speed = v == "max" ? 0.0 : std::strtod(v.c_str(), nullptr);
      if (v != "max" && speed <= 0.0) usage(1);
    } else if (a == "--busy-wait") busy_wait = true;
    else if (a == "--no-flush") flush_at_end = false;
    else if (is_tx_flag(a)) { if (!apply_tx_flag(a, val(), transport, tx_opt)) usage(1); }
    else if (a == "--cpus") { if (std::sscanf(val().c_str(), "%d,%d", &pub_cpu, &rec_cpu) != 2) usage(1); }
    else if (a == "--drop-rate") feed_loss.drop_rate = parse_prob(val());
    else if (a == "--drop-burst") feed_loss.drop_burst = static_cast<std::uint32_t>(parse_u64(val()));
    else if (a == "--reply-drop-rate") rcfg.reply_loss.drop_rate = parse_prob(val());
    else if (a == "--drop-only-first") feed_loss.only_first = parse_u64(val());
    else if (a == "--seed") { feed_loss.seed = parse_u64(val()); rcfg.reply_loss.seed = feed_loss.seed + 1; }
    else if (!a.empty() && a[0] == '-') { std::fprintf(stderr, "adsb-publish: unknown option %s\n", a.c_str()); usage(1); }
    else if (path.empty()) path = a;
    else usage(1);
  }
  if (path.empty() || (!dashboard.enabled && (dashboard.offset || dashboard.paused)) ||
      (dashboard.enabled && std::find(std::begin(DashboardClock::rates), std::end(DashboardClock::rates), speed)
                             == std::end(DashboardClock::rates))) usage(1);
  dashboard.rate = speed;
  if (session_id.empty()) {
    const protocol::Session s = unique_session('P');
    session_id.assign(s.begin(), s.end());
  }
  const protocol::Session session = protocol::make_session(session_id.c_str());
  pcfg.session = session;
  rcfg.recovery.session = session;

  record::RecordingReader rd;
  std::string err;
  if (!rd.open(path, &err)) {
    std::fprintf(stderr, "adsb-publish: %s\n", err.c_str());
    return 1;
  }
  if (dashboard.offset > rd.duration_ns()) {
    std::fprintf(stderr, "Start offset exceeds recording duration.\n");
    return 1;
  }
  state::EngineConfig ecfg;
  if (rd.info().has_receiver_position) {
    ecfg.has_receiver = true;
    ecfg.receiver_lat = rd.info().receiver_lat;
    ecfg.receiver_lon = rd.info().receiver_lon;
  }
  auto engine = std::make_unique<DefaultTrackEngine>(ecfg);

  // The shm ring is created before the snapshot server starts answering, so a
  // shm subscriber never pairs this publisher's snapshot with a previous run's
  // ring (it checks that the ring behind the name is still the one it reads).
  ShmRegion shm_region;
  std::unique_ptr<ShmOut> shm_out;
  if (!shm_name.empty()) {
    if (!shm_region.create(shm_name, shm_slots, pcfg.session, pcfg.first_seq, &err)) {
      std::fprintf(stderr, "adsb-publish: shm %s: %s\n", shm_name.c_str(), err.c_str());
      return 1;
    }
    shm_out = std::make_unique<ShmOut>(shm_region.view());
  }
  FeedTx udp;
  if (!udp.open(feed, transport, send_opt, tx_opt, &err)) {
    std::fprintf(stderr, "adsb-publish: feed %s: %s\n", to_string(feed).c_str(), err.c_str());
    return 1;
  }
  auto log = make_message_log();
  RecoveryServer recovery(rcfg, *log);
  if (!recovery.open(&err)) {
    std::fprintf(stderr, "adsb-publish: recovery servers: %s\n", err.c_str());
    return 1;
  }
  std::signal(SIGINT, on_signal);
  std::signal(SIGTERM, on_signal);

  std::atomic<bool> rec_stop{false};
  std::thread rec_thread([&] {
    if (rec_cpu >= 0) pin_current_thread(rec_cpu);
    recovery.run(rec_stop);
  });
  if (pub_cpu >= 0) pin_current_thread(pub_cpu);

  LossyOut<FeedTx> out(udp, feed_loss);
  // The ring first: a ring write costs tens of ns, a UDP sendto() microseconds.
  using Out = DualOut<ShmOut, LossyOut<FeedTx>>;
  Out dual(shm_out.get(), &out);
  Publisher<Out> pub(pcfg, dual, log.get());
  PublishSink<Publisher<Out>> sink{&pub};
  sink.forecast.configure(session_id, ecfg.has_receiver, ecfg.receiver_lat, ecfg.receiver_lon, rd.info().receiver_alt_m);
  ConflatedFeed conflated;
  if (!conflate_to.empty()) {
    if (!parse_endpoint(conflate_to, ccfg.group)) usage(1);
    ccfg.send = send_opt;
    ccfg.bind_host = rcfg.bind_host;
    ccfg.heartbeat_interval_ns = pcfg.heartbeat_interval_ns;
    ccfg.stamp_publish_ts = pcfg.stamp_publish_ts;
    if (!conflate_session.empty()) ccfg.session = protocol::make_session(conflate_session.c_str());
    if (!conflated.open(ccfg, &err)) {
      std::fprintf(stderr, "adsb-publish: conflated feed %s: %s\n", conflate_to.c_str(), err.c_str());
      rec_stop = true;
      rec_thread.join();
      return 1;
    }
    sink.conf = &conflated;
    std::printf("conflated   session %s  feed %s at %.3g Hz  retransmit %s:%u  snapshot %s:%u\n",
                conflated.session_text().c_str(), to_string(ccfg.group).c_str(), ccfg.hz, rcfg.bind_host.c_str(),
                conflated.recovery().retransmit_port(), rcfg.bind_host.c_str(), conflated.recovery().snapshot_port());
  }

  std::printf("transport   %s\n", transport_name(transport));
  std::printf("recording duration_ns %llu\n", static_cast<unsigned long long>(rd.duration_ns()));
  std::printf("session     %s  feed %s  retransmit %s:%u  snapshot %s:%u\n", session_id.c_str(),
              to_string(feed).c_str(), rcfg.bind_host.c_str(), recovery.retransmit_port(),
              rcfg.bind_host.c_str(), recovery.snapshot_port());
  std::fflush(stdout);

  // Replay, publishing as we go; poll the publisher while waiting so batches
  // flush on time and heartbeats go out during quiet periods.
  record::Record r;
  std::uint64_t first_rx = 0, last_rx = 0, records = 0;
  // A dashboard seek (--start-ns) replays every record before its target
  // unpaced. Those messages go out in full datagrams (or after 1 ms): the same
  // messages and sequence numbers in about 1/19 of the datagrams, so a
  // subscriber ends at the same book with far fewer sends. From the target on
  // (the first "playback" line), --batch-us applies as before. Forecast
  // observation lines are likewise written in blocks until then.
  constexpr std::uint64_t kCatchUpBatchNs = 1'000'000;
  bool catching_up = dashboard.enabled && dashboard.offset > 0;
  if (catching_up) {
    pub.set_max_batch_delay_ns(std::max(pcfg.max_batch_delay_ns, kCatchUpBatchNs));
    sink.forecast.flush_each = false;  // forecast lines in blocks, not one write each
  }
  auto end_catch_up = [&] {
    if (!catching_up) return;
    pub.set_max_batch_delay_ns(pcfg.max_batch_delay_ns);  // sends what is pending
    sink.forecast.flush_each = true;  // the "playback" line that follows flushes stdout
    catching_up = false;
  };
  const std::uint64_t wall0 = mono_ns();
  while (!g_stop.load(std::memory_order_relaxed) && rd.next(r)) {
    if (records == 0) {
      first_rx = r.rx_ns;
      sink.forecast.clock_anchor(first_rx, rd.info().start_wall_ns);
    }
    if (dashboard.enabled) {
      // wait_until starts the clock at the first record past the target.
      if (catching_up && r.rx_ns - first_rx > dashboard.offset) end_catch_up();
      dashboard.wait_until(r.rx_ns - first_rx, [&] {
        pub.poll();
        if (sink.conf) conflated.poll_publisher();
      });
      if (g_stop.load()) break;
    } else if (speed > 0.0) {
      const std::uint64_t target =
          wall0 + static_cast<std::uint64_t>(static_cast<double>(r.rx_ns - first_rx) / speed);
      for (;;) {
        const std::uint64_t now = mono_ns();
        if (now >= target) break;
        pub.poll();
        if (sink.conf) conflated.poll_publisher();  // heartbeats during gaps; ticks stay on recording time
        if (!busy_wait && target - now > 2'000'000) {
          timespec ts{0, 500'000};
          nanosleep(&ts, nullptr);
        } else {
          cpu_relax();
        }
      }
    }
    engine->on_frame(r.payload, r.len, replay::detail::meta_of(r), sink);
    pub.poll();
    if (sink.conf) conflated.poll(r.rx_ns);  // ticks on recording time: deterministic
    last_rx = r.rx_ns;
    ++records;
  }
  if (flush_at_end && last_rx != 0 && !g_stop.load()) {
    engine->advance(last_rx + engine->config().track_timeout_ns + 2'000'000'000ULL, sink);
  }
  if (dashboard.enabled) {
    end_catch_up();  // a seek to the end: the book is complete before "playback"
    dashboard.ready();
    // "ended" only when the whole recording was replayed; a stop (signal, or
    // end of commands while paused) reports where playback stopped.
    if (g_stop.load()) dashboard.report("stopped", std::min(dashboard.position(mono_ns()), rd.duration_ns()));
    else dashboard.report("ended", rd.duration_ns());
  }
  pub.end_session();
  if (sink.conf) conflated.end_session();  // sends what is pending, then ends
  const double wall = static_cast<double>(mono_ns() - wall0) * 1e-9;

  // Linger: keep repeating the end-of-session marker and serving recovery.
  const std::uint64_t linger_end = mono_ns() + static_cast<std::uint64_t>(linger_s * 1e9);
  while (!g_stop.load() && mono_ns() < linger_end) {
    pub.poll();
    if (sink.conf) conflated.poll_ended();
    timespec ts{0, 1'000'000};
    nanosleep(&ts, nullptr);
  }
  rec_stop = true;
  rec_thread.join();
  if (sink.conf) conflated.stop();
  (void)udp.drain();

  auto u = [](std::uint64_t v) { return static_cast<unsigned long long>(v); };
  const auto& ps = pub.stats();
  const auto& rc = recovery.counters();
  const auto& rs = recovery.state().stats();
  std::printf("build       %s\n", build_variant());
  std::printf("replayed    %llu records in %.3f s\n", u(records), wall);
  std::printf("engine      %llu updates, %llu deletes\n", u(sink.updates), u(sink.deletes));
  std::printf("published   %llu messages in %llu datagrams (%llu bytes), %llu heartbeats, last seq %llu\n",
              u(ps.messages), u(ps.packets), u(ps.bytes), u(ps.heartbeats), u(pub.next_seq() - 1));
  if (const std::string rep = udp.report(); !rep.empty()) std::printf("%s\n", rep.c_str());
  std::printf("faults      %llu feed datagrams dropped, %llu replies dropped, %llu send failures\n",
              u(out.dropped()), u(rc.replies_dropped.load()), u(ps.send_failures));
  std::printf("recovery    %llu requests, %llu messages retransmitted, %llu NAKs, %llu snapshots, ring %zu\n",
              u(rc.requests.load()), u(rc.served_messages.load()), u(rc.naks.load()), u(rc.snapshots.load()),
              recovery.state().store().capacity());
  if (rs.log_errors || ps.log_full_waits) {
    std::printf("warning     %llu log errors, %llu log-full waits\n", u(rs.log_errors), u(ps.log_full_waits));
  }
  std::printf("book        %zu tracks as of seq %llu\n", recovery.state().book().size(),
              u(recovery.state().last_seq()));
  std::printf("state digest %s\n", recovery.state().book().hex_state_digest().c_str());
  if (sink.conf) {
    const auto& cs = conflated.conflator_stats();
    const auto& cp = conflated.publisher_stats();
    std::printf("conflated   %llu updates in -> %llu out (%.1f%%), %llu deletes out, %llu suppressed, %llu passed through, "
                "%llu ticks; %llu datagrams; recovery %llu requests, %llu snapshots\n",
                u(cs.updates_in), u(cs.updates_out),
                cs.updates_in ? 100.0 * static_cast<double>(cs.updates_out) / static_cast<double>(cs.updates_in) : 0.0,
                u(cs.deletes_out), u(cs.suppressed), u(cs.passthrough), u(cs.ticks), u(cp.packets),
                u(conflated.recovery().counters().requests.load()), u(conflated.recovery().counters().snapshots.load()));
    std::printf("conflated state digest %s\n", conflated.recovery().state().book().hex_state_digest().c_str());
  }
  std::printf("book digest %s\n", recovery.state().book().hex_digest().c_str());
  return 0;
}
