#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <numbers>
#include <optional>
#include <string_view>
#include <unordered_map>
#include <vector>

#include "adsb/common/rng.hpp"
#include "adsb/demod/kalman_position_prior.hpp"
#include "adsb/demod/position_prior.hpp"
#include "adsb/ingest/beast.hpp"
#include "adsb/sim/synth.hpp"

namespace {

constexpr std::uint64_t kNsPerSecond = 1'000'000'000;
constexpr double kTicksPerSecond = static_cast<double>(kNsPerSecond);
constexpr std::uint64_t kTrainingNs = 20 * kNsPerSecond;
constexpr double kRadians = std::numbers::pi / 180.0;
constexpr std::array<std::uint64_t, 5> kHorizonSeconds{1, 3, 6, 10, 12};
constexpr std::uint64_t kWindowNs = kTrainingNs + kHorizonSeconds.back() * kNsPerSecond;
constexpr std::array<double, 3> kChiSquare2D{1.386294361, 4.605170186, 5.991464547};  // 50%, 90%, 95%

struct Score {
  std::vector<double> errors_m;
  std::vector<double> radii_95_m;
  std::array<std::size_t, kChiSquare2D.size()> inside{};
  double sum_nees = 0.0;
  double sum_nll = 0.0;
};

struct HorizonScores {
  std::size_t queries = 0;
  Score baseline;
  Score kalman_position;
  Score kalman_velocity;
  Score kalman_maneuver;
};

struct Track {
  adsb::demod::PositionPrior baseline;
  adsb::demod::KalmanPositionPrior kalman_position;
  adsb::demod::KalmanPositionPrior kalman_velocity;
};

struct PositionReference {
  std::uint32_t icao;
  std::uint64_t time_ns;
  adsb::modes::LatLon position;
};

using Scores = std::array<HorizonScores, kHorizonSeconds.size()>;
using Tracks = std::unordered_map<std::uint32_t, Track>;

double horizontal_error_m(adsb::modes::LatLon estimate, adsb::modes::LatLon reference) {
  constexpr double kMetersPerDegree = 60.0 * 1852.0;
  const double north = reference.lat - estimate.lat;
  const double east = std::remainder(reference.lon - estimate.lon, 360.0) *
                      std::cos((reference.lat + estimate.lat) * 0.5 * kRadians);
  return kMetersPerDegree * std::hypot(north, east);
}

double percentile(const std::vector<double>& sorted, double fraction) {
  const auto rank = static_cast<std::size_t>(std::ceil(fraction * static_cast<double>(sorted.size())));
  return sorted[rank - 1];
}

void observe(Track& track, const std::uint8_t* bytes, std::uint64_t now) {
  if (bytes[4] >> 3 != 19) {
    const auto position = track.baseline.observe(bytes, now, kTicksPerSecond);
    if (position) {
      track.kalman_position.observe_position(*position, now, kTicksPerSecond);
      track.kalman_velocity.observe_position(*position, now, kTicksPerSecond);
    }
    return;
  }

  track.kalman_velocity.observe_ground_velocity(bytes, now, kTicksPerSecond);
}

using ForecastUncertainty = adsb::demod::KalmanPositionPrior::ForecastUncertainty;

void score_forecast(Score& score, const adsb::demod::KalmanPositionPrior& prior, const PositionReference& reference,
                    ForecastUncertainty uncertainty = ForecastUncertainty::kWhiteAcceleration) {
  const auto predicted = prior.forecast(reference.time_ns, kTicksPerSecond, uncertainty);
  if (!predicted) return;
  const double error = horizontal_error_m(predicted->position, reference.position);
  const double variance = predicted->position_variance_m2;
  const double nees = error * error / variance;
  score.errors_m.push_back(error);
  score.radii_95_m.push_back(std::sqrt(kChiSquare2D.back() * variance));
  score.sum_nees += nees;
  score.sum_nll += std::log(2.0 * std::numbers::pi * variance) + nees / 2.0;
  for (std::size_t i = 0; i < score.inside.size(); ++i) {
    if (nees <= kChiSquare2D[i]) ++score.inside[i];
  }
}

void score_reference(Scores& scores, const Tracks& tracks, const PositionReference& reference,
                     std::uint64_t elapsed_ns) {
  const auto bin = std::find_if(kHorizonSeconds.begin(), kHorizonSeconds.end(), [&](std::uint64_t end_s) {
    return elapsed_ns < end_s * kNsPerSecond;
  });
  if (bin == kHorizonSeconds.end()) return;
  auto& score = scores[static_cast<std::size_t>(bin - kHorizonSeconds.begin())];
  ++score.queries;
  const auto entry = tracks.find(reference.icao);
  if (entry == tracks.end()) return;
  const auto& track = entry->second;
  if (const auto predicted = track.baseline.forecast(reference.time_ns, kTicksPerSecond))
    score.baseline.errors_m.push_back(horizontal_error_m(*predicted, reference.position));
  score_forecast(score.kalman_position, track.kalman_position, reference);
  score_forecast(score.kalman_velocity, track.kalman_velocity, reference);
  score_forecast(score.kalman_maneuver, track.kalman_velocity, reference, ForecastUncertainty::kManeuver);
}

void print_score(const char* motion, std::uint64_t seed, const char* predictor,
                 std::uint64_t begin_s, std::uint64_t end_s, std::size_t queries,
                 Score& score, bool has_covariance) {
  std::sort(score.errors_m.begin(), score.errors_m.end());
  std::cout << motion << ',' << seed << ',' << predictor << ',' << begin_s << ',' << end_s << ','
            << queries << ',' << score.errors_m.size() << ',';
  if (!score.errors_m.empty()) std::cout << percentile(score.errors_m, 0.5);
  std::cout << ',';
  if (!score.errors_m.empty()) std::cout << percentile(score.errors_m, 0.95);
  if (has_covariance && !score.errors_m.empty()) {
    const double count = static_cast<double>(score.errors_m.size());
    for (const auto inside : score.inside) std::cout << ',' << 100.0 * static_cast<double>(inside) / count;
    std::sort(score.radii_95_m.begin(), score.radii_95_m.end());
    std::cout << ',' << score.sum_nees / count << ',' << percentile(score.radii_95_m, 0.5) << ','
              << score.sum_nll / count;
  } else {
    std::cout << ",,,,,,";
  }
  std::cout << '\n';
}

void print_results(const char* motion, std::uint64_t seed, Scores& scores) {
  std::uint64_t begin_s = 0;
  for (std::size_t i = 0; i < scores.size(); ++i) {
    auto& score = scores[i];
    const auto end_s = kHorizonSeconds[i];
    print_score(motion, seed, "baseline", begin_s, end_s, score.queries, score.baseline, false);
    print_score(motion, seed, "kalman-position", begin_s, end_s, score.queries, score.kalman_position, true);
    print_score(motion, seed, "kalman-position-tc19", begin_s, end_s, score.queries, score.kalman_velocity, true);
    print_score(motion, seed, "kalman-tc19-maneuver", begin_s, end_s, score.queries, score.kalman_maneuver, true);
    begin_s = end_s;
  }
}

void run(const char* motion, double turn_fraction, std::uint64_t seed, double training_loss = 0.0) {
  adsb::sim::SynthConfig cfg;
  cfg.seed = seed;
  cfg.aircraft = 48;
  cfg.ground_fraction = 0.0;
  cfg.turn_fraction = turn_fraction;
  cfg.duration_s = static_cast<double>(kWindowNs) / kTicksPerSecond;
  cfg.keep_transmissions = true;
  const std::uint64_t cutoff_ns = cfg.start_rx_ns + kTrainingNs;
  const auto traffic = adsb::sim::generate(cfg);
  Tracks tracks;
  adsb::Rng loss_rng(seed);
  // Isolate forecasting from RF detection. Observations are encoded
  // transmissions, and the prior must still resolve CPR itself.
  for (const auto& frame : traffic.transmissions) {
    if (frame.tx_ns >= cutoff_ns) break;
    if (frame.len != 14 || frame.bytes[0] >> 3 != 17) continue;
    if (loss_rng.chance(training_loss)) continue;
    observe(tracks[frame.icao], frame.bytes, frame.tx_ns);
  }

  // A complete receiver outage starts at the cutoff. Truth after the
  // cutoff is used only by the scorer and never updates a track.
  Scores scores;
  for (const auto& point : traffic.truth) {
    if (point.tx_ns < cutoff_ns || point.on_ground) continue;
    score_reference(scores, tracks, {point.icao, point.tx_ns, {point.lat, point.lon}}, point.tx_ns - cutoff_ns);
  }
  print_results(motion, seed, scores);
}

struct TimedCpr {
  adsb::modes::CprFrame cpr;
  std::uint64_t ns;
};

int run_beast(const char* filename, bool innovations) {
  std::ifstream input(filename, std::ios::binary);
  if (!input) {
    std::cerr << "Cannot open Beast input " << filename << '\n';
    return 1;
  }
  adsb::ingest::BeastParser parser;
  std::vector<adsb::ingest::BeastFrame> frames;
  std::array<std::uint8_t, 32768> buffer;
  while (input.read(reinterpret_cast<char*>(buffer.data()), buffer.size()) || input.gcount() != 0) {
    parser.feed(buffer.data(), static_cast<std::size_t>(input.gcount()), [&](const auto& frame) {
      if (frame.type == adsb::ingest::BeastType::kModeSLong && frame.payload[0] >> 3 == 17)
        frames.push_back(frame);
    });
  }
  if (input.bad() || frames.empty()) {
    std::cerr << "Cannot read a DF17 timeline from " << filename << '\n';
    return 1;
  }
  std::stable_sort(frames.begin(), frames.end(), [](const auto& a, const auto& b) { return a.timestamp < b.timestamp; });
  const std::uint64_t start = frames.front().timestamp;
  // Beast timestamps count 12 MHz ticks. The 48-bit difference times 1000 fits in uint64_t.
  const std::uint64_t windows = ((frames.back().timestamp - start) * 1000 / 12) / kWindowNs;
  if (windows == 0) {
    std::cerr << "Beast input needs at least one complete 32-second window\n";
    return 1;
  }

  Scores scores;
  Tracks tracks;
  std::unordered_map<std::uint32_t, std::array<std::optional<TimedCpr>, 2>> references;
  std::uint64_t current_window = 0;
  for (const auto& frame : frames) {
    const std::uint64_t now = (frame.timestamp - start) * 1000 / 12;
    const std::uint64_t window = now / kWindowNs;
    if (window >= windows) break;
    if (window != current_window) {
      tracks.clear();
      references.clear();
      current_window = window;
    }
    const std::uint64_t elapsed = now % kWindowNs;
    adsb::modes::DecodedMsg msg;
    if (adsb::modes::decode(frame.payload, frame.len, msg) != adsb::modes::DecodeStatus::kOk) continue;
    if (elapsed < kTrainingNs) observe(tracks[msg.icao], frame.payload, now);
    if (!msg.has(adsb::modes::kFieldCpr) || msg.cpr_surface) continue;

    // A separate reference history may see withheld frames. It only labels a
    // position using the current message and an earlier opposite parity.
    auto& pair = references[msg.icao];
    auto& same = pair[msg.cpr.odd ? 1 : 0];
    if (same && same->ns == now) continue;
    same = TimedCpr{msg.cpr, now};
    const auto& other = pair[msg.cpr.odd ? 0 : 1];
    if (elapsed < kTrainingNs || !other || other->ns >= now || now - other->ns > 3 * kNsPerSecond / 2) continue;
    const auto fix = msg.cpr.odd ? adsb::modes::cpr_global_airborne(other->cpr, msg.cpr, true)
                                 : adsb::modes::cpr_global_airborne(msg.cpr, other->cpr, false);
    if (!fix) continue;
    if (!innovations) {
      score_reference(scores, tracks, {msg.icao, now, *fix}, elapsed - kTrainingNs);
      continue;
    }

    const auto track = tracks.find(msg.icao);
    if (track == tracks.end()) continue;
    const auto anchor = track->second.baseline.reference(now, kTicksPerSecond);
    const auto local = anchor ? adsb::demod::PositionPrior::local_candidate(frame.payload, anchor->position)
                              : std::nullopt;
    if (!local) continue;
    const auto score = track->second.kalman_velocity.innovation(*local, now, kTicksPerSecond);
    if (!score) continue;
    std::cout << window << ',' << msg.icao << ',' << static_cast<double>(elapsed - kTrainingNs) / kTicksPerSecond
              << ',' << anchor->age_s << ',' << score->east_m << ',' << score->north_m
              << ',' << score->forecast_variance_m2 << ',' << score->measurement_variance_m2
              << ',' << score->squared << ',' << horizontal_error_m(*local, *fix) << '\n';
  }
  std::cerr << "Beast replay used " << windows << " complete windows from " << frames.size() << " DF17 frames\n";
  if (!innovations) print_results("beast-replay", 0, scores);
  return 0;
}

}  // namespace

int main(int argc, char** argv) {
  const bool innovations = argc == 4 && std::string_view(argv[3]) == "--innovations";
  const bool beast = (argc == 3 || innovations) && std::string_view(argv[1]) == "--beast";
  if (argc != 1 && !beast) {
    std::cerr << "Usage: adsb-position-prior-study [--beast CLEAN_CAPTURE.beast [--innovations]]\n";
    return 2;
  }
  if (innovations) {
    std::cout << "window,icao,outage_s,reference_age_s,east_m,north_m,forecast_variance_m2,"
                 "measurement_variance_m2,innovation_squared,local_global_distance_m\n"
              << std::setprecision(12);
    return run_beast(argv[2], true);
  }
  std::cout << "motion,seed,predictor,outage_start_s,outage_end_s,queries,predictions,p50_m,p95_m,"
               "inside_50_pct,inside_90_pct,inside_95_pct,mean_position_nees,median_radius_95_m,mean_position_nll\n"
            << std::fixed << std::setprecision(2);
  if (beast) return run_beast(argv[2], false);
  run("straight", 0.0, 721);
  run("turning", 1.0, 722);
  run("mixed-sparse", 0.5, 723, 0.65);
  return 0;
}
