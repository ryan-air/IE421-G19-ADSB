#include <algorithm>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <optional>
#include <string_view>
#include <vector>

#include "adsb/demod/demod.hpp"
#include "adsb/sim/iq.hpp"

namespace {

using adsb::demod::DemodConfig;
using adsb::demod::DemodFrame;
using adsb::demod::PositionRepairCandidate;
using adsb::sim::IqMessage;

constexpr double kMatchSamples = 4.0;

bool airborne_position(const std::uint8_t* bytes, std::size_t len) {
  if (len != 14 || bytes[0] >> 3 != 17) return false;
  const auto tc = bytes[4] >> 3;
  return (tc >= 9 && tc <= 18) || (tc >= 20 && tc <= 22);
}

std::optional<std::size_t> match(const std::vector<IqMessage>& truth, const std::uint8_t* bytes,
                                 std::size_t len, double sample, const std::vector<bool>* used = nullptr) {
  const auto first = std::lower_bound(truth.begin(), truth.end(), sample - kMatchSamples,
      [](const IqMessage& msg, double lower) { return msg.sample_pos < lower; });
  std::optional<std::size_t> nearest;
  double distance = kMatchSamples;
  for (auto it = first; it != truth.end() && it->sample_pos <= sample + kMatchSamples; ++it) {
    const auto index = static_cast<std::size_t>(it - truth.begin());
    const double offset = std::abs(it->sample_pos - sample);
    if ((!used || !(*used)[index]) && offset <= distance && it->len == len &&
        std::memcmp(it->bytes, bytes, len) == 0) {
      nearest = index;
      distance = offset;
    }
  }
  return nearest;
}

struct Replay {
  explicit Replay(const DemodConfig& cfg) : demod(cfg) {}

  void append(std::span<const DemodFrame> batch) {
    frames.insert(frames.end(), batch.begin(), batch.end());
  }

  adsb::demod::Demodulator demod;
  std::vector<DemodFrame> frames;
};

struct Result {
  std::vector<bool> delivered;
  std::size_t unmatched = 0;
  std::size_t extended_exact = 0;
  std::size_t extended_unmatched = 0;
};

Result evaluate(const std::vector<IqMessage>& truth, const Replay& replay) {
  Result result;
  result.delivered.resize(truth.size());
  for (const auto& frame : replay.frames) {
    const auto exact = match(truth, frame.bytes, frame.len, frame.sample_pos, &result.delivered);
    if (exact) {
      result.delivered[*exact] = true;
      if (frame.position_repaired) ++result.extended_exact;
    } else {
      ++result.unmatched;
      if (frame.position_repaired) ++result.extended_unmatched;
    }
  }
  return result;
}

void print_result(std::string_view method, double limit, std::uint64_t seed, const std::vector<IqMessage>& truth,
                  const Result& ordinary, const Result& result, const std::vector<bool>& proposed) {
  std::size_t opportunities = 0, recovered = 0, previous_lost = 0, candidate_hits = 0;
  for (std::size_t i = 0; i < truth.size(); ++i) {
    if (ordinary.delivered[i] && !result.delivered[i]) ++previous_lost;
    if (ordinary.delivered[i] || !airborne_position(truth[i].bytes, truth[i].len)) continue;
    ++opportunities;
    if (result.delivered[i]) ++recovered;
    if (proposed[i]) ++candidate_hits;
  }
  std::cout << seed << ',' << method << ',' << limit << ',' << opportunities << ',' << candidate_hits << ','
            << recovered << ',' << previous_lost << ',' << result.extended_exact << ',' << result.extended_unmatched
            << ',' << result.unmatched << ',';
  if (result.extended_unmatched == 0 && opportunities != 0)
    std::cout << -std::expm1(std::log(0.05) / static_cast<double>(opportunities));
  std::cout << '\n';
}

void run(std::uint64_t seed, bool print_candidates) {
  adsb::sim::SynthConfig traffic;
  traffic.seed = seed;
  traffic.duration_s = 12.0;
  traffic.aircraft = 100;
  traffic.ground_fraction = 0.0;
  traffic.turn_fraction = 0.5;
  traffic.keep_transmissions = true;
  adsb::sim::IqConfig iq;
  iq.seed = seed;
  iq.noise_figure_db = 13.0;
  const auto plan = adsb::sim::plan_iq(traffic, adsb::sim::generate(traffic), iq);
  auto truth = plan.messages;
  std::stable_sort(truth.begin(), truth.end(), [](const auto& a, const auto& b) { return a.sample_pos < b.sample_pos; });

  std::vector<PositionRepairCandidate> candidates;
  DemodConfig cfg;
  cfg.track_position_prior = false;
  Replay ordinary(cfg);
  cfg.track_position_prior = true;
  cfg.position_repair_context = &candidates;
  cfg.position_repair_observer = [](void* context, const PositionRepairCandidate& candidate) {
    static_cast<std::vector<PositionRepairCandidate>*>(context)->push_back(candidate);
  };
  Replay legacy(cfg);
  cfg.position_repair_observer = nullptr;
  cfg.position_repair_context = nullptr;
  cfg.kalman_repair_nis_max = 2.0;
  Replay strict(cfg);
  cfg.kalman_repair_nis_max = 10.0;
  Replay medium(cfg);
  cfg.kalman_repair_nis_max = 50.0;
  Replay loose(cfg);

  std::vector<float> samples(2 * adsb::sim::kIqChunkSamples);
  std::vector<std::uint8_t> quantized(samples.size());
  for (std::uint64_t chunk = 0; chunk * adsb::sim::kIqChunkSamples < plan.total_samples; ++chunk) {
    const auto size = adsb::sim::render_iq_chunk(plan, iq, chunk, samples.data());
    adsb::sim::quantize_iq(samples.data(), size, iq.format, quantized.data());
    for (auto* replay : {&ordinary, &legacy, &strict, &medium, &loose}) {
      replay->append(replay->demod.feed(quantized.data(), size, adsb::demod::SampleFormat::kCu8));
    }
  }
  for (auto* replay : {&ordinary, &legacy, &strict, &medium, &loose}) replay->append(replay->demod.flush());

  std::vector<bool> proposed(truth.size());
  if (print_candidates) {
    std::cout << "seed,sample,payload,flipped_bit1,flipped_bit2,reference_age_s,east_m,north_m,forecast_variance_m2,"
                 "measurement_variance_m2,innovation_squared,rf_cost,exact\n";
  }
  for (const auto& c : candidates) {
    const auto exact = match(truth, c.bytes, sizeof c.bytes, static_cast<double>(c.sample));
    if (exact) proposed[*exact] = true;
    if (!print_candidates) continue;
    std::cout << seed << ',' << c.sample << ',' << std::hex << std::setfill('0');
    for (const auto byte : c.bytes) std::cout << std::setw(2) << static_cast<unsigned>(byte);
    std::cout << std::dec << ',' << c.flipped_bits[0] << ',' << c.flipped_bits[1] << ',' << c.reference_age_s
              << ',' << c.east_residual_m << ',' << c.north_residual_m << ',' << c.forecast_variance_m2
              << ',' << c.measurement_variance_m2 << ',' << c.innovation_squared << ',' << c.rf_cost
              << ',' << (exact ? 1 : 0) << '\n';
  }
  if (print_candidates) return;

  const auto base = evaluate(truth, ordinary);
  std::cout << "seed,method,nis_limit,position_misses_in_ordinary,exact_candidates_observed,position_misses_recovered,"
               "ordinary_exact_lost,extended_exact,extended_unmatched,all_unmatched,zero_unmatched_iid_upper95\n";
  print_result("ordinary", 0.0, seed, truth, base, base, proposed);
  print_result("legacy", 0.0, seed, truth, base, evaluate(truth, legacy), proposed);
  print_result("kalman", 2.0, seed, truth, base, evaluate(truth, strict), proposed);
  print_result("kalman", 10.0, seed, truth, base, evaluate(truth, medium), proposed);
  print_result("kalman", 50.0, seed, truth, base, evaluate(truth, loose), proposed);
}

}  // namespace

int main(int argc, char** argv) {
  std::uint64_t seed = 911;
  bool candidates = false;
  if (argc >= 2) {
    const std::string_view value(argv[1]);
    const auto [end, error] = std::from_chars(value.data(), value.data() + value.size(), seed);
    if (error != std::errc{} || end != value.data() + value.size()) {
      std::cerr << "Usage: adsb-kalman-repair-study [SEED [--candidates]]\n";
      return 2;
    }
  }
  if (argc == 3 && std::string_view(argv[2]) == "--candidates") candidates = true;
  else if (argc > 2) {
    std::cerr << "Usage: adsb-kalman-repair-study [SEED [--candidates]]\n";
    return 2;
  }
  run(seed, candidates);
}
