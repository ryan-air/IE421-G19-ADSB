#include <algorithm>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <limits>
#include <optional>
#include <random>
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
                  const Result& ordinary, const Result& legacy, const Result& result, const std::vector<bool>& proposed,
                  const std::vector<bool>& degraded) {
  std::size_t opportunities = 0, recovered = 0, previous_lost = 0, legacy_lost = 0, candidate_hits = 0;
  std::size_t degraded_targets = 0, degraded_delivered = 0, degraded_gained = 0;
  for (std::size_t i = 0; i < truth.size(); ++i) {
    if (ordinary.delivered[i] && !result.delivered[i]) ++previous_lost;
    if (legacy.delivered[i] && !result.delivered[i]) ++legacy_lost;
    if (degraded[i]) {
      ++degraded_targets;
      if (result.delivered[i]) ++degraded_delivered;
      if (result.delivered[i] && !ordinary.delivered[i]) ++degraded_gained;
    }
    if (ordinary.delivered[i] || !airborne_position(truth[i].bytes, truth[i].len)) continue;
    ++opportunities;
    if (result.delivered[i]) ++recovered;
    if (proposed[i]) ++candidate_hits;
  }
  std::cout << seed << ',' << method << ',' << limit << ',' << opportunities << ',' << candidate_hits << ','
            << recovered << ',' << previous_lost << ',' << legacy_lost << ',' << result.extended_exact << ',' << result.extended_unmatched
            << ',' << result.unmatched << ',';
  if (result.extended_unmatched == 0 && opportunities != 0)
    std::cout << -std::expm1(std::log(0.05) / static_cast<double>(opportunities));
  std::cout << ',' << degraded_targets << ',' << degraded_delivered << ',' << degraded_gained << '\n';
}

struct Impairment {
  std::uint64_t first;
  std::uint64_t end;
  double gain;
  double added_noise_sigma;
};

void run(std::uint64_t seed, bool print_candidates, bool degrade, bool compare_cutoff) {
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

  std::vector<Impairment> impairments;
  std::vector<bool> degraded(truth.size());
  std::mt19937_64 noise(seed);
  std::normal_distribution<double> gaussian;
  if (degrade) {
    for (std::size_t i = 0; i < truth.size(); ++i) {
      const auto& msg = truth[i];
      if (msg.arrival_s < 4.0 || msg.collided || msg.snr_db < 16.0 ||
          !airborne_position(msg.bytes, msg.len) || i % 3 == 0) continue;
      const double target_db = 6.0 + static_cast<double>(i % 11);
      const double gain = std::pow(10.0, (target_db - msg.snr_db) / 20.0);
      const auto start = static_cast<std::uint64_t>(std::max<std::int64_t>(0, msg.first_sample));
      const auto end = static_cast<std::uint64_t>(msg.last_sample + 1);
      if (!impairments.empty() && start < impairments.back().end) continue;
      impairments.push_back({start, end, gain, plan.noise_sigma * std::sqrt(1.0 - gain * gain)});
      degraded[i] = true;
    }
  }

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
  cfg.kalman_repair_nis_max = 0.0;
  cfg.kalman_repair_rank = true;
  Replay rank(cfg);
  cfg.kalman_repair_nis_max = 10.0;
  cfg.kalman_repair_pool = 24;
  Replay wide(cfg);
  cfg.kalman_repair_rank = false;
  cfg.kalman_repair_fallback = true;
  Replay fallback(cfg);
  std::optional<Replay> open_fallback;
  std::vector<Replay*> receivers{&ordinary, &legacy, &strict, &medium, &loose, &rank, &wide, &fallback};
  if (compare_cutoff) {
    cfg.kalman_repair_nis_max = std::numeric_limits<double>::max();
    open_fallback.emplace(cfg);
    receivers = {&ordinary, &legacy, &fallback, &*open_fallback};
  }

  std::vector<float> samples(2 * adsb::sim::kIqChunkSamples);
  std::vector<std::uint8_t> quantized(samples.size());
  std::size_t next_impairment = 0;
  for (std::uint64_t chunk = 0; chunk * adsb::sim::kIqChunkSamples < plan.total_samples; ++chunk) {
    const auto size = adsb::sim::render_iq_chunk(plan, iq, chunk, samples.data());
    const auto first = chunk * adsb::sim::kIqChunkSamples;
    const auto end = first + size;
    for (; next_impairment < impairments.size(); ++next_impairment) {
      const auto& impairment = impairments[next_impairment];
      if (impairment.first >= end) break;
      for (auto sample = std::max(first, impairment.first); sample < std::min(end, impairment.end); ++sample) {
        const auto offset = 2 * (sample - first);
        for (auto component : {offset, offset + 1}) {
          samples[component] = static_cast<float>(static_cast<double>(samples[component]) * impairment.gain +
                                                  gaussian(noise) * impairment.added_noise_sigma);
        }
      }
      if (impairment.end > end) break;
    }
    adsb::sim::quantize_iq(samples.data(), size, iq.format, quantized.data());
    for (auto* replay : receivers) {
      replay->append(replay->demod.feed(quantized.data(), size, adsb::demod::SampleFormat::kCu8));
    }
  }
  for (auto* replay : receivers) {
    replay->append(replay->demod.flush());
  }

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
  const auto legacy_result = evaluate(truth, legacy);
  if (compare_cutoff) {
    const auto finite = evaluate(truth, fallback);
    const auto open = evaluate(truth, *open_fallback);
    std::size_t misses = 0, legacy_gains = 0, open_gains = 0, finite_gains = 0;
    std::size_t open_only = 0, finite_only = 0, legacy_lost = 0;
    for (std::size_t i = 0; i < truth.size(); ++i) {
      if (!base.delivered[i] && airborne_position(truth[i].bytes, truth[i].len)) {
        ++misses;
        legacy_gains += legacy_result.delivered[i];
        open_gains += open.delivered[i];
        finite_gains += finite.delivered[i];
      }
      open_only += open.delivered[i] && !finite.delivered[i];
      finite_only += finite.delivered[i] && !open.delivered[i];
      legacy_lost += legacy_result.delivered[i] && !finite.delivered[i];
    }
    const auto same_frame = [](const DemodFrame& a, const DemodFrame& b) {
      return a.sample_pos == b.sample_pos && a.len == b.len && std::memcmp(a.bytes, b.bytes, a.len) == 0;
    };
    const bool identical = std::equal(fallback.frames.begin(), fallback.frames.end(),
                                      open_fallback->frames.begin(), open_fallback->frames.end(), same_frame);
    std::cout << "seed,misses,legacy_gains,open_gains,finite_gains,open_only_exact,finite_only_exact,"
                 "finite_lost_legacy,open_extended_unmatched,finite_extended_unmatched,open_all_unmatched,"
                 "finite_all_unmatched,identical_outputs\n"
              << seed << ',' << misses << ',' << legacy_gains << ',' << open_gains << ',' << finite_gains << ','
              << open_only << ',' << finite_only << ',' << legacy_lost << ',' << open.extended_unmatched << ','
              << finite.extended_unmatched << ',' << open.unmatched << ',' << finite.unmatched << ',' << identical << '\n';
    return;
  }

  std::cout << "seed,method,nis_limit,position_misses_in_ordinary,exact_candidates_observed,position_misses_recovered,"
               "ordinary_exact_lost,legacy_exact_lost,extended_exact,extended_unmatched,all_unmatched,zero_unmatched_iid_upper95,"
               "degraded_targets,degraded_delivered,degraded_gained\n";
  print_result("ordinary", 0.0, seed, truth, base, legacy_result, base, proposed, degraded);
  print_result("legacy", 0.0, seed, truth, base, legacy_result, legacy_result, proposed, degraded);
  print_result("kalman", 2.0, seed, truth, base, legacy_result, evaluate(truth, strict), proposed, degraded);
  print_result("kalman", 10.0, seed, truth, base, legacy_result, evaluate(truth, medium), proposed, degraded);
  print_result("kalman", 50.0, seed, truth, base, legacy_result, evaluate(truth, loose), proposed, degraded);
  print_result("kalman-rank", 0.0, seed, truth, base, legacy_result, evaluate(truth, rank), proposed, degraded);
  print_result("kalman-wide", 10.0, seed, truth, base, legacy_result, evaluate(truth, wide), proposed, degraded);
  print_result("kalman-fallback", 10.0, seed, truth, base, legacy_result, evaluate(truth, fallback), proposed, degraded);
}

}  // namespace

int main(int argc, char** argv) {
  std::uint64_t seed = 911;
  bool candidates = false;
  bool degrade = false;
  bool compare_cutoff = false;
  if (argc >= 2) {
    const std::string_view value(argv[1]);
    const auto [end, error] = std::from_chars(value.data(), value.data() + value.size(), seed);
    if (error != std::errc{} || end != value.data() + value.size()) {
      std::cerr << "Usage: adsb-kalman-repair-study [SEED [--candidates | --compare-cutoff] [--degrade]]\n";
      return 2;
    }
  }
  for (int i = 2; i < argc; ++i) {
    const std::string_view option(argv[i]);
    if (option == "--candidates" && !candidates && !compare_cutoff) candidates = true;
    else if (option == "--compare-cutoff" && !compare_cutoff && !candidates) compare_cutoff = true;
    else if (option == "--degrade" && !degrade) degrade = true;
    else {
      std::cerr << "Usage: adsb-kalman-repair-study [SEED [--candidates | --compare-cutoff] [--degrade]]\n";
      return 2;
    }
  }
  run(seed, candidates, degrade, compare_cutoff);
}
