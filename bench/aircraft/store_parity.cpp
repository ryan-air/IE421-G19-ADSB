// Replay one recording against both existing stores, including expiry and wire hashing.
#include "adsb/replay/replay.hpp"

#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

namespace {
using adsb::replay::ReplayResult;

template <class Engine>
ReplayResult run(adsb::record::RecordingReader& reader, const adsb::state::EngineConfig& cfg) {
  auto engine = std::make_unique<Engine>(cfg);
  adsb::replay::ReplayOptions options;
  options.flush_at_end = true;
  auto r = adsb::replay::replay_inline(reader, *engine, options);
  if (!r.records || r.stats.table_full || r.stats.tracks_created != r.stats.tracks_expired ||
      engine->store().size() != 0) {
    throw std::runtime_error("empty recording, capacity loss or incomplete expiry");
  }
  return r;
}

void compare(const ReplayResult& a, const ReplayResult& b) {
  if (a.hash != b.hash || a.records != b.records || a.updates != b.updates ||
      a.deletes != b.deletes || a.stats.tracks_created != b.stats.tracks_created ||
      a.stats.cpr_local_expired != b.stats.cpr_local_expired) {
    throw std::runtime_error("replay mismatch");
  }
}

void replay(const char* path) {
  adsb::record::RecordingReader reader;
  std::string error;
  if (!reader.open(path, &error, false)) throw std::runtime_error(error);
  adsb::state::EngineConfig cfg;
  cfg.altitude_plausibility = true;
  cfg.keep_expired_position = true;
  cfg.fix_single_bit = false;
  if (reader.info().has_receiver_position) {
    cfg.has_receiver = true;
    cfg.receiver_lat = reader.info().receiver_lat;
    cfg.receiver_lon = reader.info().receiver_lon;
  }
  const auto flat = [&] { return run<adsb::state::TrackEngine>(reader, cfg); };
  const auto naive = [&] { return run<adsb::state::NaiveTrackEngine>(reader, cfg); };
  const auto baseline = flat();
  compare(baseline, naive());
  for (int pair = 0; pair < 4; ++pair) {
    const auto first = pair % 2 == 0 ? flat() : naive();
    const auto second = pair % 2 == 0 ? naive() : flat();
    compare(baseline, first);
    compare(baseline, second);
    const auto& a = pair % 2 == 0 ? first : second;
    const auto& b = pair % 2 == 0 ? second : first;
    std::cout << "{\"pair\":" << pair << ",\"records\":" << a.records
              << ",\"updates\":" << a.updates << ",\"deletes\":" << a.deletes
              << ",\"expired\":" << a.stats.tracks_expired
              << ",\"local_expired\":" << a.stats.cpr_local_expired
              << ",\"hash\":\"" << a.hash << "\",\"flat_seconds\":" << a.wall_seconds
              << ",\"naive_seconds\":" << b.wall_seconds << "}\n";
  }
}
}  // namespace

int main(int argc, char** argv) {
  if (argc != 2) return 2;
  try {
    replay(argv[1]);
  } catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
  }
}
