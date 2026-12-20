// Tests for the Mode S demodulator (demod/demod.hpp).
//
// Most tests render their own IQ with an ideal PPM model written here
// (rectangular pulses, exact sample overlap, a carrier, Gaussian noise), so
// they do not depend on the scenario generator; the scenario tests at the end
// run the demodulator on generator output and score it against its truth.

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>
#include <string>
#include <set>
#include <vector>

#include "adsb/common/hash.hpp"
#include "adsb/common/portable_math.hpp"
#include "adsb/common/rng.hpp"
#include "adsb/demod/demod.hpp"
#include "adsb/demod/bit_posterior.hpp"
#include "adsb/demod/kalman_position_prior.hpp"
#include "adsb/demod/position_prior.hpp"
#include "adsb/ingest/beast.hpp"
#include "adsb/modes/crc24.hpp"
#include "adsb/modes/encoder.hpp"
#include "adsb/sim/iq.hpp"
#include "adsb/sim/synth.hpp"

namespace {

using namespace adsb::demod;
using adsb::modes::Frame;

// ---------------------------------------------------------------------------
// An independent PPM renderer
// ---------------------------------------------------------------------------

struct Burst {
  Frame frame;
  double start_us = 0.0;   // preamble start
  double amp = 0.3;        // relative to full scale
  double phase = 0.0;
  double freq_hz = 0.0;    // carrier offset
};

// Interleaved I/Q floats: sample k covers [(k - 0.5) / fs, (k + 0.5) / fs).
std::vector<float> render(const std::vector<Burst>& bursts, double fs, std::size_t n, double noise_sigma,
                          std::uint64_t seed = 1) {
  std::vector<double> iq(2 * n, 0.0);
  const double us = fs / 1e6;  // samples per microsecond
  for (const Burst& b : bursts) {
    std::vector<std::pair<double, double>> pulses = {{0, 0.5}, {1, 1.5}, {3.5, 4}, {4.5, 5}};
    for (int i = 0; i < b.frame.len * 8; ++i) {
      const bool one = (b.frame.bytes[i / 8] >> (7 - i % 8)) & 1;
      const double a = 8.0 + i + (one ? 0.0 : 0.5);
      pulses.emplace_back(a, a + 0.5);
    }
    for (auto [pa, pb] : pulses) {
      const double xa = (b.start_us + pa) * us;  // sample units
      const double xb = (b.start_us + pb) * us;
      const auto k0 = static_cast<std::ptrdiff_t>(std::floor(xa + 0.5));
      const auto k1 = static_cast<std::ptrdiff_t>(std::floor(xb + 0.5));
      for (std::ptrdiff_t k = std::max<std::ptrdiff_t>(k0, 0); k <= k1 && k < static_cast<std::ptrdiff_t>(n); ++k) {
        const double lo = std::max(xa, static_cast<double>(k) - 0.5);
        const double hi = std::min(xb, static_cast<double>(k) + 0.5);
        if (hi <= lo) continue;
        const double ph = b.phase + 2 * M_PI * b.freq_hz * static_cast<double>(k) / fs;
        iq[2 * static_cast<std::size_t>(k)] += b.amp * (hi - lo) * std::cos(ph);
        iq[2 * static_cast<std::size_t>(k) + 1] += b.amp * (hi - lo) * std::sin(ph);
      }
    }
  }
  adsb::Rng rng(seed);
  std::vector<float> out(2 * n);
  for (std::size_t i = 0; i < 2 * n; i += 2) {
    double g0 = 0, g1 = 0;
    if (noise_sigma > 0) {  // Box-Muller
      const double u1 = 1.0 - rng.uniform();
      const double u2 = rng.uniform();
      const double r = std::sqrt(-2.0 * adsb::pm::log(u1)) * noise_sigma;
      double s, c;
      adsb::pm::sincos(2 * M_PI * u2, s, c);
      g0 = r * c;
      g1 = r * s;
    }
    out[i] = static_cast<float>(iq[i] + g0);
    out[i + 1] = static_cast<float>(iq[i + 1] + g1);
  }
  return out;
}

std::vector<std::uint8_t> as_bytes(const std::vector<float>& iq, SampleFormat f) {
  const std::size_t n = iq.size() / 2;
  std::vector<std::uint8_t> out(n * bytes_per_sample(f));
  for (std::size_t i = 0; i < iq.size(); ++i) {
    const double v = std::clamp(static_cast<double>(iq[i]), -1.0, 1.0);
    switch (f) {
      case SampleFormat::kCu8: out[i] = static_cast<std::uint8_t>(std::lround(v * 127.5 + 127.5)); break;
      case SampleFormat::kCs8: out[i] = static_cast<std::uint8_t>(static_cast<std::int8_t>(std::lround(v * 127.0))); break;
      case SampleFormat::kCs16:
      case SampleFormat::kSc16q11: {
        const double fs = f == SampleFormat::kSc16q11 ? 2047.0 : 32767.0;
        const auto s = static_cast<std::uint16_t>(static_cast<std::int16_t>(std::lround(v * fs)));
        out[2 * i] = static_cast<std::uint8_t>(s & 0xFF);
        out[2 * i + 1] = static_cast<std::uint8_t>(s >> 8);
        break;
      }
      case SampleFormat::kCf32: std::memcpy(out.data() + 4 * i, &iq[i], 4); break;
    }
  }
  return out;
}

// Runs a whole buffer through a demodulator in `chunk`-sample calls.
std::vector<DemodFrame> demod_all(const std::vector<std::uint8_t>& data, SampleFormat f, const DemodConfig& cfg,
                                  std::size_t chunk = 0, DemodStats* stats = nullptr) {
  Demodulator d(cfg);
  const std::size_t bps = bytes_per_sample(f);
  const std::size_t n = data.size() / bps;
  if (chunk == 0) chunk = cfg.block_samples;
  std::vector<DemodFrame> out;
  for (std::size_t off = 0; off < n; off += chunk) {
    const auto got = d.feed(data.data() + off * bps, std::min(chunk, n - off), f);
    out.insert(out.end(), got.begin(), got.end());
  }
  const auto rest = d.flush();
  out.insert(out.end(), rest.begin(), rest.end());
  if (stats) *stats = d.stats();
  return out;
}

std::vector<DemodFrame> demod_floats(const std::vector<float>& iq, const DemodConfig& cfg, DemodStats* stats = nullptr) {
  return demod_all(as_bytes(iq, SampleFormat::kCf32), SampleFormat::kCf32, cfg, 0, stats);
}

std::string hex(const std::uint8_t* b, int len) {
  std::string s;
  char buf[3];
  for (int i = 0; i < len; ++i) {
    std::snprintf(buf, sizeof buf, "%02X", b[i]);
    s += buf;
  }
  return s;
}

std::string hex(const Frame& f) { return hex(f.bytes, f.len); }
std::string hex(const DemodFrame& f) { return hex(f.bytes, f.len); }

Frame position_frame(std::uint32_t icao, int k = 0) {
  return adsb::modes::encode_airborne_position(icao, 30000 + 25 * k,
                                               adsb::modes::CprFrame{static_cast<std::uint32_t>(1000 + 37 * k),
                                                                     static_cast<std::uint32_t>(2000 + 53 * k), (k & 1) != 0});
}

DemodConfig config_at(double fs) {
  DemodConfig c;
  c.sample_rate_hz = fs;
  return c;
}

// ---------------------------------------------------------------------------
// Magnitudes and formats
// ---------------------------------------------------------------------------

TEST(Demod, MagnitudeMethodsAgree) {
  std::vector<std::uint8_t> data(2 * 65536);
  for (int i = 0; i < 256; ++i) {
    for (int q = 0; q < 256; ++q) {
      data[static_cast<std::size_t>(2 * (i * 256 + q))] = static_cast<std::uint8_t>(i);
      data[static_cast<std::size_t>(2 * (i * 256 + q) + 1)] = static_cast<std::uint8_t>(q);
    }
  }
  std::vector<float> exact(65536), lut(65536), ambm(65536);
  magnitudes(data.data(), 65536, SampleFormat::kCu8, Magnitude::kExact, exact.data());
  magnitudes(data.data(), 65536, SampleFormat::kCu8, Magnitude::kLut, lut.data());
  magnitudes(data.data(), 65536, SampleFormat::kCu8, Magnitude::kAlphaMaxBetaMin, ambm.data());
  float worst_lut = 0, worst_lo = 0, worst_hi = 0;
  for (std::size_t k = 0; k < 65536; ++k) {
    const double fi = (static_cast<double>(k >> 8) - 127.5) / 127.5;
    const double fq = (static_cast<double>(k & 255) - 127.5) / 127.5;
    const auto ref = static_cast<float>(std::sqrt(fi * fi + fq * fq));
    ASSERT_NEAR(exact[k], ref, 1e-6f);
    worst_lut = std::max(worst_lut, std::fabs(lut[k] - ref));
    const float rel = ambm[k] / ref - 1.0f;
    worst_lo = std::min(worst_lo, rel);
    worst_hi = std::max(worst_hi, rel);
  }
  EXPECT_LT(worst_lut, 1.5f / 65535.0f * 1.4143f);  // one table step
  // Equiripple: about -3.96% on an axis, +3.96% at min/max = 0.414.
  EXPECT_GT(worst_lo, -0.0400f);
  EXPECT_LT(worst_hi, 0.0400f);
  EXPECT_LT(worst_lo, -0.035f);  // the approximation is really used
  EXPECT_GT(worst_hi, 0.035f);
}

TEST(Demod, BitPosteriorCombinesRfEvidenceAndVerifiedPrior) {
  const float weak_one = channel_bit_log_odds(1.1f, 1.0f, 1.0f, 0.25f);
  const float weak_zero = channel_bit_log_odds(1.0f, 1.1f, 1.0f, 0.25f);
  EXPECT_NEAR(weak_one, 0.4f, 1e-6f);
  EXPECT_NEAR(weak_zero, -0.4f, 1e-6f);
  EXPECT_NEAR(bit_probability_one(0.0f), 0.5f, 1e-6f);
  const float posterior = bit_log_odds_with_prior(weak_zero, true, 0.95f);
  EXPECT_GT(bit_probability_one(posterior), 0.9f);
  EXPECT_LT(bit_flip_cost(false, posterior), 0.0f);  // previous bit 1 wins
  EXPECT_LT(bit_probability_one(bit_log_odds_with_prior(-10.0f, true, 0.95f)), 0.01f);
}

TEST(Demod, PositionPriorNeedsCleanPairAndExpires) {
  PositionPrior prior;
  const std::uint32_t icao = 0xA13B5C;
  const auto frame = [&](double lat, double lon, bool odd) {
    return adsb::modes::encode_airborne_position(icao, 30000,
        adsb::modes::cpr_encode(lat, lon, odd, false));
  };
  const Frame even = frame(40.0, -88.0, false);
  const Frame odd = frame(40.0, -88.0, true);
  EXPECT_FALSE(prior.observe(even.bytes, 1000, 1000.0).has_value());
  EXPECT_FALSE(prior.recent(1500, 1000.0));
  EXPECT_TRUE(prior.observe(odd.bytes, 1500, 1000.0).has_value());
  ASSERT_TRUE(prior.recent(2000, 1000.0));
  EXPECT_TRUE(prior.penalty(frame(40.01, -88.0, false).bytes, 2000, 1000.0).has_value());
  EXPECT_FALSE(prior.penalty(frame(41.0, -88.0, false).bytes, 2000, 1000.0).has_value());
  EXPECT_FALSE(prior.recent(12000, 1000.0));
  EXPECT_FALSE(prior.penalty(even.bytes, 12000, 1000.0).has_value());
}

TEST(Demod, PositionPriorPredictsMotionFromCleanFixes) {
  PositionPrior prior;
  const auto frame = [](double lat, bool odd) {
    return adsb::modes::encode_airborne_position(0xA13B5C, 30000,
        adsb::modes::cpr_encode(lat, -88.0, odd, false));
  };
  prior.observe(frame(40.0, false).bytes, 1000, 1000.0);
  prior.observe(frame(40.0, true).bytes, 1500, 1000.0);
  prior.observe(frame(40.002, false).bytes, 2500, 1000.0);  // about 430 kt north
  const auto moving = prior.penalty(frame(40.012, true).bytes, 7500, 1000.0);
  const auto stationary = prior.penalty(frame(40.002, true).bytes, 7500, 1000.0);
  ASSERT_TRUE(moving.has_value());
  ASSERT_TRUE(stationary.has_value());
  EXPECT_LT(*moving, *stationary);
}

TEST(Demod, KalmanPositionPriorPredictsIrregularIntervalsWithoutChangingState) {
  KalmanPositionPrior prior;
  prior.observe_position({0.0, 0.0}, 0, 1000.0);

  const auto later = prior.forecast(2000, 1000.0);
  const auto earlier = prior.forecast(500, 1000.0);
  ASSERT_TRUE(later.has_value());
  ASSERT_TRUE(earlier.has_value());
  EXPECT_DOUBLE_EQ(earlier->position_variance_m2, 144.0 + 0.25 * 10000.0 + 9.0 * 0.125 / 3.0);
  EXPECT_DOUBLE_EQ(later->position_variance_m2, 144.0 + 4.0 * 10000.0 + 9.0 * 8.0 / 3.0);

  // A future query must not prevent ingesting an earlier observation.
  prior.observe_velocity(100.0, -50.0, 500, 1000.0);
  const auto improved = prior.forecast(2000, 1000.0);
  ASSERT_TRUE(improved.has_value());
  EXPECT_LT(improved->position_variance_m2, earlier->position_variance_m2);
  EXPECT_NEAR(improved->position.lon * 111120.0, 200.0, 0.1);
  EXPECT_NEAR(improved->position.lat * 111120.0, -100.0, 0.1);
}

TEST(Demod, KalmanPositionPriorRejectsStaleUpdatesAndReacquiresAfterExpiry) {
  KalmanPositionPrior prior;
  prior.observe_velocity(150.0, 70.0, 1000, 1000.0);
  EXPECT_FALSE(prior.forecast(1000, 1000.0).has_value());
  prior.observe_position({20.0, 30.0}, 1000, 1000.0);
  prior.observe_velocity(100.0, 0.0, 2000, 1000.0);
  const auto initial = prior.forecast(2500, 1000.0);
  ASSERT_TRUE(initial.has_value());

  prior.observe_position({25.0, 35.0}, 1500, 1000.0);
  prior.observe_velocity(-100.0, 500.0, 2000, 1000.0);
  const auto repeated = prior.forecast(2500, 1000.0);
  ASSERT_TRUE(repeated.has_value());
  EXPECT_DOUBLE_EQ(repeated->position.lat, initial->position.lat);
  EXPECT_DOUBLE_EQ(repeated->position.lon, initial->position.lon);
  EXPECT_DOUBLE_EQ(repeated->position_variance_m2, initial->position_variance_m2);

  prior.observe_velocity(100.0, 0.0, 10500, 1000.0);
  EXPECT_FALSE(prior.forecast(11001, 1000.0).has_value());
  prior.observe_position({22.0, 32.0}, 12000, 1000.0);
  const auto reacquired = prior.forecast(13000, 1000.0);
  ASSERT_TRUE(reacquired.has_value());
  EXPECT_DOUBLE_EQ(reacquired->position.lat, 22.0);
  EXPECT_DOUBLE_EQ(reacquired->position.lon, 32.0);
}

TEST(Demod, KalmanInnovationSeparatesTheForecastAndMeasurementVariances) {
  KalmanPositionPrior prior;
  prior.observe_position({0.0, 179.9999}, 1000, 1000.0);
  EXPECT_FALSE(prior.innovation({0.0, -179.9999}, 1000, 1000.0));
  const auto score = prior.innovation({0.0, -179.9999}, 2000, 1000.0);
  ASSERT_TRUE(score);
  EXPECT_NEAR(score->east_m, 22.224, 1e-6);
  EXPECT_DOUBLE_EQ(score->north_m, 0.0);
  EXPECT_DOUBLE_EQ(score->forecast_variance_m2, 10147.0);
  EXPECT_DOUBLE_EQ(score->measurement_variance_m2, 144.0);
  EXPECT_NEAR(score->squared, 22.224 * 22.224 / 10291.0, 1e-8);
}

TEST(Demod, KalmanPositionPriorWidensManeuverForecastOnlyWithRecentVelocityChanges) {
  using Uncertainty = KalmanPositionPrior::ForecastUncertainty;
  KalmanPositionPrior prior;
  prior.observe_position({0.0, 0.0}, 0, 1000.0);
  prior.observe_velocity(100.0, 0.0, 500, 1000.0);
  prior.observe_velocity(100.0, 0.0, 1000, 1000.0);
  const auto straight = prior.forecast(3000, 1000.0);
  const auto straight_maneuver = prior.forecast(3000, 1000.0, Uncertainty::kManeuver);
  ASSERT_TRUE(straight && straight_maneuver);
  EXPECT_DOUBLE_EQ(straight_maneuver->position_variance_m2, straight->position_variance_m2);

  prior.observe_velocity(100.0, 8.0, 2000, 1000.0);
  const auto ordinary = prior.forecast(3000, 1000.0);
  const auto maneuver = prior.forecast(3000, 1000.0, Uncertainty::kManeuver);
  const auto ordinary_later = prior.forecast(4000, 1000.0);
  const auto maneuver_later = prior.forecast(4000, 1000.0, Uncertainty::kManeuver);
  ASSERT_TRUE(ordinary && maneuver && ordinary_later && maneuver_later);
  EXPECT_DOUBLE_EQ(maneuver->position.lat, ordinary->position.lat);
  EXPECT_DOUBLE_EQ(maneuver->position.lon, ordinary->position.lon);
  const double extra = maneuver->position_variance_m2 - ordinary->position_variance_m2;
  EXPECT_GT(extra, 0.0);
  EXPECT_NEAR(maneuver_later->position_variance_m2 - ordinary_later->position_variance_m2, 16.0 * extra, 1e-9);

  // A new position update after the velocity history has gone stale falls back to the base covariance.
  prior.observe_position({0.0, 0.0}, 5500, 1000.0);
  const auto stale = prior.forecast(6500, 1000.0);
  const auto stale_maneuver = prior.forecast(6500, 1000.0, Uncertainty::kManeuver);
  ASSERT_TRUE(stale && stale_maneuver);
  EXPECT_DOUBLE_EQ(stale_maneuver->position_variance_m2, stale->position_variance_m2);
}

TEST(Demod, ParsesFormatNames) {
  SampleFormat f{};
  EXPECT_TRUE(parse_format("cu8", f) && f == SampleFormat::kCu8);
  EXPECT_TRUE(parse_format("ci8", f) && f == SampleFormat::kCs8);
  EXPECT_TRUE(parse_format("ci16_le", f) && f == SampleFormat::kCs16);
  EXPECT_TRUE(parse_format("cf32_le", f) && f == SampleFormat::kCf32);
  EXPECT_TRUE(parse_format("sc16q11", f) && f == SampleFormat::kSc16q11);
  EXPECT_TRUE(parse_format("SC16Q11", f) && f == SampleFormat::kSc16q11);
  EXPECT_EQ(bytes_per_sample(SampleFormat::kSc16q11), 4u);
  EXPECT_FALSE(parse_format("ci16_be", f));
  EXPECT_EQ(bytes_per_sample(SampleFormat::kCs16), 4u);
}

TEST(Demod, RejectsBadConfigurations) {
  auto bad = [](auto edit) {
    DemodConfig c;
    edit(c);
    std::string why;
    return !validate(c, &why) && !why.empty();
  };
  EXPECT_TRUE(validate(DemodConfig{}));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.sample_rate_hz = 1e6; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.sample_rate_hz = std::nan(""); }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.phases = 0; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.phases = 17; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.min_signal_ratio = 0.5; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.min_pulse_quiet = 0.9; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.gate_ratio = -1; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.resume_overlap_us = 60; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.address_ttl_s = 0; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.block_samples = 100; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.first_arrival_us = -1; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.first_arrival_us = 300; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.first_arrival_match = 0; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.first_arrival_match = 1.5; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.duplicate_window_us = -1; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.weak_bits = -1; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.weak_bits = 3; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.weak_pool = 1; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.weak_pool = 9; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.identity_prior_probability = 0.5; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.identity_prior_probability = 1.0; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.identity_prior_ttl_s = 0; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.kalman_repair_nis_max = -1.0; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.kalman_repair_nis_max = std::nan(""); }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.kalman_repair_nis_max = 10.0; c.track_position_prior = false; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.kalman_repair_rank = true; c.track_position_prior = false; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.kalman_repair_pool = 24; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.kalman_repair_pool = 25; c.kalman_repair_nis_max = 10.0; }));
  EXPECT_TRUE(bad([](DemodConfig& c) { c.kalman_repair_fallback = true; }));
}

// SC16Q11 (readsb's name): 12-bit ADC values in 16-bit words, full scale
// 2048, so a pulse at half of full scale reads 0.5, not 1/32 of it.
TEST(Demod, Sc16q11IsTwelveBitFullScale) {
  std::vector<std::uint8_t> b(4);
  const std::int16_t i = 1024, q = 0;
  std::memcpy(b.data(), &i, 2);
  std::memcpy(b.data() + 2, &q, 2);
  float m16 = 0, m12 = 0;
  magnitudes(b.data(), 1, SampleFormat::kCs16, Magnitude::kExact, &m16);
  magnitudes(b.data(), 1, SampleFormat::kSc16q11, Magnitude::kExact, &m12);
  EXPECT_FLOAT_EQ(m16, 1024.0f / 32768.0f);
  EXPECT_FLOAT_EQ(m12, 0.5f);
}

// ---------------------------------------------------------------------------
// Single frames
// ---------------------------------------------------------------------------

// Every sample rate (2.4 MS/s, the RTL-SDR rate: 1.2 samples per half-bit;
// 12 MS/s: six, the general weight path), every fractional start, a carrier
// offset: the frame comes out exactly, its start within 20 ns (0.05
// samples at 2.4 MS/s).
TEST(Demod, DecodesACleanFrameAtAnyRateAndOffset) {
  for (double fs : {2.4e6, 3.2e6, 6.0e6, 12.0e6}) {
    for (int k = 0; k < 7; ++k) {
      const Frame f = position_frame(0x4840D6, k);
      const double start_us = 100.0 + k / 7.0 / (fs / 1e6);
      Burst b{f, start_us, 0.3, 0.4 * k, 25e3 * (k - 3)};
      const auto frames = demod_floats(render({b}, fs, static_cast<std::size_t>(400 * fs / 1e6), 0.01),
                                       config_at(fs));
      ASSERT_EQ(frames.size(), 1u) << "fs " << fs << " k " << k;
      EXPECT_EQ(hex(frames[0]), hex(f));
      EXPECT_EQ(frames[0].df, 17);
      EXPECT_EQ(frames[0].icao, 0x4840D6u);
      EXPECT_NEAR(frames[0].sample_pos, start_us * fs / 1e6, 0.02 * fs / 1e6) << "fs " << fs << " k " << k;  // 20 ns
      EXPECT_NEAR(frames[0].signal, 0.3f, 0.03f);
      EXPECT_GT(frames[0].snr_db, 20.0f);
      EXPECT_EQ(frames[0].corrected_bit, -1);
    }
  }
}

// At 2.0 MS/s a half-bit is exactly one sample. A frame that starts on a
// sample boundary (start = k + 0.5 in sample units, since sample k covers
// [k - 0.5, k + 0.5)) decodes with the half-bit comparison; one that starts
// at a sample centre splits every pulse evenly over two samples, so each
// sample holds half of two half-bits and the comparison cannot tell the bits
// apart (dump1090's 2 MS/s demodulator has the same blind phase). The
// sequence detector models those shared samples and still reads it.
TEST(Demod, TwoMegasamplesPerSecondHasABlindPhaseThatTheSequenceDetectorReads) {
  const double fs = 2.0e6;
  auto decoded = [&](double frac, bool sequence) {
    const Frame f = position_frame(0x4840D6, 2);
    const double start_us = (200.0 + frac) / 2.0;
    DemodConfig c = config_at(fs);
    c.sequence_detector = sequence;
    DemodStats st;
    const auto frames = demod_floats(render({{f, start_us, 0.3}}, fs, 800, 0.005), c, &st);
    return frames.size() == 1 && hex(frames[0]) == hex(f) && std::fabs(frames[0].sample_pos - (200.0 + frac)) < 0.05;
  };
  for (double frac : {0.3, 0.4, 0.5, 0.6, 0.7}) EXPECT_TRUE(decoded(frac, false)) << frac;
  EXPECT_FALSE(decoded(0.0, false));
  EXPECT_TRUE(decoded(0.0, true));
}

TEST(Demod, EveryFormatGivesTheSameFrames) {
  std::vector<Burst> bursts;
  for (int k = 0; k < 6; ++k) bursts.push_back({position_frame(0xA00001 + static_cast<std::uint32_t>(k), k), 50.0 + 150.0 * k, 0.2, 0.0, 0.0});
  const auto iq = render(bursts, 2.4e6, 2400 * 2, 0.01);
  const auto ref = demod_all(as_bytes(iq, SampleFormat::kCf32), SampleFormat::kCf32, DemodConfig{});
  ASSERT_EQ(ref.size(), 6u);
  for (SampleFormat f : {SampleFormat::kCu8, SampleFormat::kCs8, SampleFormat::kCs16, SampleFormat::kSc16q11}) {
    const auto got = demod_all(as_bytes(iq, f), f, DemodConfig{});
    ASSERT_EQ(got.size(), ref.size()) << format_name(f);
    for (std::size_t i = 0; i < got.size(); ++i) {
      EXPECT_EQ(hex(got[i]), hex(ref[i]));
      EXPECT_NEAR(got[i].sample_pos, ref[i].sample_pos, 0.05);
      EXPECT_NEAR(got[i].sample_pos, (50.0 + 150.0 * static_cast<double>(i)) * 2.4, 0.05);
      // The level is relative to each format's full scale (sc16q11: 2048,
      // not int16's 32768), so the Beast signal byte means the same.
      EXPECT_NEAR(got[i].signal, ref[i].signal, 0.01f) << format_name(f);
      EXPECT_NEAR(got[i].signal, 0.2f, 0.02f) << format_name(f);
    }
  }
}

// DF11 parity may carry an interrogator code (syndrome 1..79); anything
// larger is an error.
TEST(Demod, Df11SyndromesFrom80UpAreRejected) {
  Frame bad = adsb::modes::encode_df11(0x3C6586, 5, 0);
  bad.bytes[5] ^= 0x01;  // syndrome 0x100
  Frame edge = adsb::modes::encode_df11(0x3C6587, 5, 0);
  edge.bytes[6] ^= 0x50;  // syndrome 80
  Frame ok79 = adsb::modes::encode_df11(0x3C6588, 5, 0);
  ok79.bytes[6] ^= 0x4F;  // syndrome 79
  const auto frames = demod_floats(render({{bad, 40, 0.3}, {edge, 200, 0.3}, {ok79, 300, 0.3}}, 2.4e6, 1200, 0.01), DemodConfig{});
  ASSERT_EQ(frames.size(), 1u);
  EXPECT_EQ(hex(frames[0]), hex(ok79));
}

TEST(Demod, ShortFramesAndInterrogatorCodes) {
  const Frame df11 = adsb::modes::encode_df11(0x3C6586, 5, 0);
  const Frame df11_ii = adsb::modes::encode_df11(0x3C6586, 5, 9);  // II code 9: syndrome 9
  const auto frames = demod_floats(render({{df11, 40, 0.3}, {df11_ii, 200, 0.3}}, 2.4e6, 2400, 0.01), DemodConfig{});
  ASSERT_EQ(frames.size(), 2u);
  EXPECT_EQ(hex(frames[0]), hex(df11));
  EXPECT_EQ(hex(frames[1]), hex(df11_ii));
  EXPECT_EQ(frames[0].len, 7);
  EXPECT_EQ(frames[1].icao, 0x3C6586u);
}

// ---------------------------------------------------------------------------
// Address/Parity frames
// ---------------------------------------------------------------------------

TEST(Demod, AddressParityFramesNeedARecentlyVerifiedAddress) {
  const Frame df4 = adsb::modes::encode_df4(0x71C011, 35000);
  const Frame df5 = adsb::modes::encode_df5(0x71C011, 0x7700);
  const Frame df11 = adsb::modes::encode_df11(0x71C011, 5);
  const Frame other = adsb::modes::encode_df4(0x123456, 1000);
  // DF4 alone: unknown address. Then DF11, after which DF4/DF5 pass; a DF4
  // from another address does not.
  DemodStats st;
  auto frames = demod_floats(render({{df4, 40, 0.3}, {df11, 200, 0.3}, {df5, 300, 0.3}, {other, 400, 0.3}, {df4, 500, 0.3}},
                                    2.4e6, 2400 * 2, 0.01),
                             DemodConfig{}, &st);
  ASSERT_EQ(frames.size(), 3u);
  EXPECT_EQ(hex(frames[0]), hex(df11));
  EXPECT_EQ(hex(frames[1]), hex(df5));
  EXPECT_EQ(frames[1].icao, 0x71C011u);
  EXPECT_EQ(hex(frames[2]), hex(df4));
  EXPECT_GE(st.unknown_address, 2u);

  // The address expires: with a 1 ms TTL a DF4 2 ms after the DF11 is dropped.
  DemodConfig short_ttl;
  short_ttl.address_ttl_s = 0.001;
  frames = demod_floats(render({{df11, 40, 0.3}, {df4, 500, 0.3}, {df4, 2500, 0.3}}, 2.4e6, 2400 * 3, 0.01), short_ttl);
  ASSERT_EQ(frames.size(), 2u);
  EXPECT_EQ(frames[1].sample_pos < 2400, true);
}

TEST(Demod, ADf17AddressAlsoCounts) {
  const auto frames = demod_floats(render({{position_frame(0xC0FFEE), 40, 0.3},
                                           {adsb::modes::encode_df5(0xC0FFEE, 0x1200), 200, 0.3}},
                                          2.4e6, 2400, 0.01),
                                   DemodConfig{});
  ASSERT_EQ(frames.size(), 2u);
  EXPECT_EQ(frames[1].df, 5);
}

// ---------------------------------------------------------------------------
// Errors, noise, and what is never emitted
// ---------------------------------------------------------------------------

TEST(Demod, FixesOneWrongBitOnlyWhenAsked) {
  const Frame known = adsb::modes::encode_df11(0x4B1612, 5);
  const Frame good = position_frame(0x4B1612, 3);
  Frame bad = good;
  bad.bytes[5] ^= 0x10;  // bit 43
  const auto iq = render({{known, 40, 0.3}, {bad, 200, 0.3}}, 2.4e6, 1200, 0.01);
  DemodStats st;
  EXPECT_EQ(demod_floats(iq, DemodConfig{}, &st).size(), 1u);
  EXPECT_GE(st.bad_crc, 1u);
  DemodConfig fix;
  fix.fix_single_bit = true;
  const auto frames = demod_floats(iq, fix, &st);
  ASSERT_EQ(frames.size(), 2u);
  EXPECT_EQ(hex(frames[1]), hex(good));
  EXPECT_EQ(frames[1].corrected_bit, 43);
  EXPECT_EQ(st.corrected, 1u);
  EXPECT_EQ(st.fix_unknown, 0u);
}

// A repair is trusted only for a known aircraft: one wrong-bit choice among
// ~100 makes a CRC-valid frame from a made-up address. The dropped frame
// does not make its address known either.
TEST(Demod, FixesOnlyFramesOfKnownAircraft) {
  const Frame good = position_frame(0x4B1612, 3);
  Frame bad = good;
  bad.bytes[5] ^= 0x10;  // bit 43
  const Frame df5 = adsb::modes::encode_df5(0x4B1612, 0x1200);
  DemodConfig fix;
  fix.fix_single_bit = true;
  DemodStats st;
  EXPECT_TRUE(demod_floats(render({{bad, 40, 0.3}, {df5, 200, 0.3}}, 2.4e6, 1200, 0.01), fix, &st).empty());
  EXPECT_GE(st.fix_unknown, 1u);  // per scan position: neighbours see it too
  EXPECT_EQ(st.corrected, 0u);
}

// A fixed bit inside the address: the frame reports the corrected address,
// not the one received; a repaired frame never makes an address known.
TEST(Demod, AFixedAddressBitGivesTheRightAddress) {
  const Frame known = adsb::modes::encode_df11(0x4B1612, 5);
  const Frame good = position_frame(0x4B1612, 3);
  Frame bad = good;
  bad.bytes[2] ^= 0x08;  // bit 20
  const Frame df5_right = adsb::modes::encode_df5(0x4B1612, 0x1200);
  const Frame df5_wrong = adsb::modes::encode_df5(0x4B1E12, 0x1200);  // the received, wrong address
  DemodConfig fix;
  fix.fix_single_bit = true;
  const auto frames = demod_floats(
      render({{known, 40, 0.3}, {bad, 200, 0.3}, {df5_wrong, 400, 0.3}, {df5_right, 500, 0.3}}, 2.4e6, 1600, 0.01), fix);
  ASSERT_EQ(frames.size(), 3u);
  EXPECT_EQ(hex(frames[1]), hex(good));
  EXPECT_EQ(frames[1].icao, 0x4B1612u);
  EXPECT_EQ(frames[1].corrected_bit, 20);
  EXPECT_EQ(hex(frames[2]), hex(df5_right));
}

// The single-bit fix never touches the format bits. The one way to reach
// that: a DF19 (also parity without an overlay) with bit 3 wrong reads as a
// DF17 whose syndrome is that of one bit in the format field.
TEST(Demod, NeverFixesTheFormatBits) {
  Frame df19 = position_frame(0x4B1612, 3);
  df19.bytes[0] = static_cast<std::uint8_t>((19u << 3) | (df19.bytes[0] & 7u));
  adsb::modes::write_parity(df19.bytes, 14, 0);
  Frame received = df19;
  received.bytes[0] ^= 0x10;  // bit 3: DF19 -> DF17
  ASSERT_EQ(received.bytes[0] >> 3, 17);
  DemodConfig fix;
  fix.fix_single_bit = true;
  EXPECT_TRUE(demod_floats(render({{received, 40, 0.3}}, 2.4e6, 1200, 0.01), fix).empty());
  Frame df16 = position_frame(0x4B1612, 3);
  df16.bytes[0] ^= 0x08;  // DF17 -> DF16: an (unknown) Address/Parity frame
  EXPECT_TRUE(demod_floats(render({{df16, 40, 0.3}}, 2.4e6, 1200, 0.01), fix).empty());
}

// ---------------------------------------------------------------------------
// Weak-bit flips
// ---------------------------------------------------------------------------

// Low-SNR copies of real frames: a strong DF11 (when `known`) makes the
// aircraft known, then 300 DF17 / DF4 / DF11 replies at amplitude 0.05 in
// noise (sigma 0.01: SNR ~ 14 dB, where single bit errors are common).
// Returns {frames decoded, frames that are not one that was sent, flipped}.
struct FlipRun {
  std::size_t decoded = 0, wrong = 0, flipped = 0, ap = 0;
  std::size_t marked = 0;     // frames whose flipped_bits are set
  std::size_t two_bits = 0;   // ... with two bits flipped
  std::size_t df11 = 0, df17 = 0;  // ... of those formats
  std::size_t bad_bit = 0;    // flipped bits in the format field or DF11's last 7
  std::vector<std::pair<std::string, double>> frames;  // hex, start (samples)
};
FlipRun flip_run(int weak_bits, bool known, bool address_parity = true, int weak_pool = 2) {
  std::uint32_t icao = 0x4B1612;
  std::vector<Burst> bursts;
  std::set<std::string> sent;
  if (known) {
    bursts.push_back({adsb::modes::encode_df11(icao, 5), 20.0, 0.3, 0, 0});
    sent.insert(hex(bursts.back().frame));
  }
  for (int k = 0; k < 300; ++k) {
    // Unknown: every reply from a new, scattered address (consecutive ones
    // would be one parity bit apart, so a single error would read as a
    // neighbour that is already known: a real but separate hazard).
    if (!known) icao = (0x9E3779u * static_cast<std::uint32_t>(k + 1)) & 0xFFFFFFu;
    const Frame f = k % 3 == 0   ? position_frame(icao, k)
                    : k % 3 == 1 ? adsb::modes::encode_df4(icao, 30000 + 100 * k)
                                 : adsb::modes::encode_df11(icao, 5, static_cast<unsigned>(k % 2 ? 0 : 9));
    sent.insert(hex(f));
    bursts.push_back({f, 300.0 + 300.0 * k, 0.05, 0.37 * k, 0});
  }
  DemodConfig c;
  c.weak_bits = weak_bits;
  c.weak_pool = weak_pool;
  c.weak_bits_address_parity = address_parity;
  c.track_position_prior = false;  // isolate the weak-bit pool from track-assisted two-bit repairs
  DemodStats st;
  const auto frames = demod_floats(render(bursts, 2.4e6, static_cast<std::size_t>(2.4 * (300.0 * 300 + 600)), 0.01, 9), c, &st);
  FlipRun r;
  r.decoded = frames.size();
  for (const auto& f : frames) {
    if (!sent.count(hex(f))) ++r.wrong;
    if (f.df == 4) ++r.ap;
    r.frames.emplace_back(hex(f), f.sample_pos);
    if (f.flipped_bits[0] < 0) continue;
    ++r.marked;
    if (f.df == 11) ++r.df11;
    if (f.df == 17) ++r.df17;
    if (f.flipped_bits[1] >= 0) ++r.two_bits;
    const int limit = f.df == 11 ? 56 - 7 : 8 * f.len;
    for (int b : {f.flipped_bits[0], f.flipped_bits[1]}) {
      if (b != -1 && (b < 5 || b >= limit)) ++r.bad_bit;
    }
  }
  r.flipped = st.weak_flipped;
  return r;
}

TEST(Demod, WeakBitFlipsRecoverLowSnrFramesOfAKnownAircraft) {
  const FlipRun off = flip_run(0, true), one = flip_run(1, true), two = flip_run(2, true);
  // Measured: 301 sent -> 178 / 196 / 215 decoded, 0 / 18 / 37 flipped.
  EXPECT_GT(one.decoded, off.decoded + 10);
  EXPECT_GT(two.decoded, one.decoded + 10);
  EXPECT_EQ(off.flipped, 0u);
  EXPECT_GT(one.flipped, 10u);
  EXPECT_GT(two.ap, off.ap);  // Address/Parity frames are recovered too
  // No flipped frame is one that was not sent. (The plain reading has 4:
  // DF11s with an error in the interrogator-code field, which no check can
  // see; the flips add none.)
  EXPECT_EQ(one.wrong, off.wrong);
  EXPECT_EQ(two.wrong, off.wrong);
  // Every flipped frame says which bits, never in the format field or
  // DF11's interrogator-code bits; two-bit flips happen with weak_bits 2.
  EXPECT_EQ(one.marked, one.flipped);
  EXPECT_EQ(two.marked, two.flipped);
  EXPECT_EQ(one.two_bits, 0u);
  EXPECT_GT(two.two_bits, 2u);
  EXPECT_EQ(one.bad_bit + two.bad_bit, 0u);
  // Flips only add: every frame the plain reading finds is still found, at
  // the same start (a flip at an earlier start must not take it).
  for (const FlipRun* run : {&one, &two}) {
    std::size_t lost = 0;
    for (const auto& [h, pos] : off.frames) {
      bool found = false;
      for (const auto& [h2, pos2] : run->frames) found = found || (h2 == h && std::fabs(pos2 - pos) < 0.5);
      if (!found) ++lost;
    }
    EXPECT_EQ(lost, 0u);
  }
}

// The default (Address/Parity flips off) still flips DF11/17/18 frames, and
// recovers no Address/Parity reply beyond the plain reading.
TEST(Demod, WeakBitFlipsByDefaultOnlyForSelfCheckingFormats) {
  const FlipRun off = flip_run(0, true, false, 8), dflt = flip_run(1, true, false, 8);
  ASSERT_EQ(DemodConfig{}.weak_bits, 1);
  ASSERT_EQ(DemodConfig{}.weak_pool, 8);
  ASSERT_FALSE(DemodConfig{}.weak_bits_address_parity);
  EXPECT_GT(dflt.flipped, 5u);
  EXPECT_GT(dflt.df11, 0u);
  EXPECT_GT(dflt.df17, 0u);
  EXPECT_EQ(dflt.df11 + dflt.df17, dflt.marked);
  EXPECT_GT(dflt.decoded, off.decoded + 5);
  EXPECT_EQ(dflt.ap, off.ap);
  EXPECT_EQ(dflt.wrong, off.wrong);
  EXPECT_EQ(dflt.marked, dflt.flipped);
}

TEST(Demod, WiderConfidencePoolRecoversKnownFramesWithoutChangingTheBaseline) {
  const FlipRun baseline = flip_run(1, true, false, 2);
  const FlipRun wider = flip_run(1, true, false, 8);
  EXPECT_GT(wider.decoded, baseline.decoded);
  EXPECT_EQ(wider.wrong, baseline.wrong);
  EXPECT_EQ(wider.ap, baseline.ap);
  EXPECT_EQ(wider.marked, wider.flipped);
  EXPECT_EQ(wider.bad_bit, 0u);
  for (const auto& expected : baseline.frames) {
    const auto hex = expected.first;
    const auto pos = expected.second;
    EXPECT_TRUE(std::any_of(wider.frames.begin(), wider.frames.end(), [&](const auto& frame) {
      return frame.first == hex && std::fabs(frame.second - pos) < 0.5;
    }));
  }
  const FlipRun unknown = flip_run(2, false, false, 8);
  EXPECT_EQ(unknown.flipped, 0u);
  const FlipRun two = flip_run(2, true, false, 8);
  EXPECT_GE(two.decoded, wider.decoded);
  EXPECT_EQ(two.wrong, wider.wrong);
  EXPECT_EQ(two.bad_bit, 0u);
}

// A clean odd/even pair anchors the position. Noisy subsequent position
// replies are compared to ground-truth frames, not merely to CRC validity.
TEST(Demod, CleanPositionTrackExtendsWeakBitSearchWithoutFalseRecoveries) {
  constexpr std::uint32_t icao = 0x4B1612;
  const auto frame = [&](int k) {
    return adsb::modes::encode_airborne_position(icao, 30000,
        adsb::modes::cpr_encode(40.0 + k * 0.000001, -88.0, (k & 1) != 0, false));
  };
  std::vector<Burst> bursts{{frame(0), 20, 0.3}, {frame(1), 180, 0.3}};
  for (int k = 2; k < 302; ++k) {
    const Frame f = frame(k);
    bursts.push_back({f, 300.0 * k, 0.05, 0.37 * k, 0});
  }
  const auto iq = render(bursts, 2.4e6, static_cast<std::size_t>(2.4 * (300.0 * 302 + 200)), 0.01, 29);
  DemodConfig baseline;
  baseline.track_position_prior = false;
  const auto without = demod_floats(iq, baseline);
  const auto with = demod_floats(iq, DemodConfig{});
  const auto count = [&](const auto& frames) {
    std::size_t correct = 0, wrong = 0;
    for (const auto& f : frames) {
      const bool exact = std::any_of(bursts.begin(), bursts.end(), [&](const Burst& sent) {
        return hex(f) == hex(sent.frame) && std::fabs(f.sample_pos - sent.start_us * 2.4) <= 4.0;
      });
      (exact ? correct : wrong)++;
    }
    return std::pair{correct, wrong};
  };
  const auto [old_correct, old_wrong] = count(without);
  const auto [new_correct, new_wrong] = count(with);
  ::testing::Test::RecordProperty("without_track_correct", static_cast<int>(old_correct));
  ::testing::Test::RecordProperty("with_track_correct", static_cast<int>(new_correct));
  ::testing::Test::RecordProperty("without_track_wrong", static_cast<int>(old_wrong));
  ::testing::Test::RecordProperty("with_track_wrong", static_cast<int>(new_wrong));
  const auto two_bit = std::count_if(with.begin(), with.end(), [](const DemodFrame& f) {
    return f.flipped_bits[1] >= 0;
  });
  ::testing::Test::RecordProperty("track_two_bit_repairs", static_cast<int>(two_bit));
  EXPECT_GT(new_correct, old_correct);
  EXPECT_GT(two_bit, 0);
  EXPECT_EQ(new_wrong, old_wrong);
  for (const auto& f : without) EXPECT_TRUE(std::any_of(with.begin(), with.end(), [&](const auto& g) {
    return hex(f) == hex(g) && std::fabs(f.sample_pos - g.sample_pos) < 0.5;
  }));

  DemodConfig gated;
  std::vector<PositionRepairCandidate> observed;
  gated.position_repair_context = &observed;
  gated.position_repair_observer = [](void* context, const PositionRepairCandidate& candidate) {
    static_cast<std::vector<PositionRepairCandidate>*>(context)->push_back(candidate);
  };
  const auto shadow = demod_floats(iq, gated);
  ASSERT_EQ(shadow.size(), with.size());
  for (std::size_t i = 0; i < shadow.size(); ++i) {
    EXPECT_EQ(hex(shadow[i]), hex(with[i]));
    EXPECT_DOUBLE_EQ(shadow[i].sample_pos, with[i].sample_pos);
  }
  ASSERT_FALSE(observed.empty());
  constexpr double limit = 1e-12;
  EXPECT_TRUE(std::any_of(observed.begin(), observed.end(), [](const auto& c) { return c.innovation_squared > limit; }));
  gated.kalman_repair_nis_max = limit;
  const auto strict = demod_floats(iq, gated);
  EXPECT_LT(std::count_if(strict.begin(), strict.end(), [](const auto& f) { return f.position_repaired; }),
            std::count_if(shadow.begin(), shadow.end(), [](const auto& f) { return f.position_repaired; }));
  for (const auto& f : without) EXPECT_TRUE(std::any_of(strict.begin(), strict.end(), [&](const auto& g) {
    return hex(f) == hex(g) && std::fabs(f.sample_pos - g.sample_pos) < 0.5;
  }));

  gated.kalman_repair_nis_max = 0.0;
  gated.kalman_repair_rank = true;
  gated.position_repair_observer = nullptr;
  const auto ranked = demod_floats(iq, gated);
  const auto [ranked_correct, ranked_wrong] = count(ranked);
  EXPECT_GE(ranked_correct, old_correct);
  EXPECT_EQ(ranked_wrong, old_wrong);
  for (const auto& f : without) EXPECT_TRUE(std::any_of(ranked.begin(), ranked.end(), [&](const auto& g) {
    return hex(f) == hex(g) && std::fabs(f.sample_pos - g.sample_pos) < 0.5;
  }));

  gated.kalman_repair_rank = false;
  gated.kalman_repair_nis_max = limit;
  gated.kalman_repair_pool = 24;
  gated.kalman_repair_fallback = true;
  const auto fallback = demod_floats(iq, gated);
  for (const auto& f : with) EXPECT_TRUE(std::any_of(fallback.begin(), fallback.end(), [&](const auto& g) {
    return hex(f) == hex(g) && std::fabs(f.sample_pos - g.sample_pos) < 0.5;
  }));
}

// A weak repair used to skip a clean preamble under the last 30 us
// of a DF11 or the last 17 us of a DF17. Seed the address cache first.
TEST(Demod, WeakRepairRetainsOverlappingCleanReply) {
  const auto next = position_frame(0x7C9999, 1);
  for (const bool short_frame : {true, false}) {
    const std::uint32_t icao = short_frame ? 0xB98EB9 : 0x4B1614;
    const auto known = position_frame(icao, 1);
    const auto first = short_frame ? adsb::modes::encode_df11(icao, 5) : position_frame(icao, 3);
    const double next_us = short_frame ? 334.0 : 403.0;
    SCOPED_TRACE(hex(first));
    const auto iq = render({{known, 40, 0.3}, {first, 300, 0.2}, {next, next_us, 0.22, 2.0}},
                           2.4e6, 2400, 0.002, 1);

    DemodConfig cfg;
    cfg.track_position_prior = false;
    cfg.weak_bits = 0;
    const auto clean = demod_floats(iq, cfg);
    ASSERT_EQ(clean.size(), 2u);
    ASSERT_EQ(hex(clean[1]), hex(next));

    cfg.weak_bits = 1;
    const auto bytes = as_bytes(iq, SampleFormat::kCf32);
    const auto frames = demod_all(bytes, SampleFormat::kCf32, cfg);
    ASSERT_EQ(frames.size(), 3u);
    EXPECT_EQ(hex(frames[0]), hex(known));
    EXPECT_EQ(hex(frames[1]), hex(first));
    EXPECT_GE(frames[1].flipped_bits[0], 0);
    EXPECT_EQ(hex(frames[2]), hex(next));
    EXPECT_EQ(frames[2].flipped_bits[0], -1);
    EXPECT_DOUBLE_EQ(frames[2].sample_pos, clean[1].sample_pos);

    // Splitting the input must preserve the CRC-only scan interval.
    const auto split = demod_all(bytes, SampleFormat::kCf32, cfg, 1071);
    ASSERT_EQ(split.size(), frames.size());
    for (std::size_t i = 0; i < frames.size(); ++i) {
      EXPECT_EQ(hex(split[i]), hex(frames[i]));
      EXPECT_DOUBLE_EQ(split[i].sample_pos, frames[i].sample_pos);
    }
    cfg.resume_overlap_us = 0;
    EXPECT_EQ(demod_floats(iq, cfg).size(), 2u);
  }
}

TEST(Demod, WeakRepairExtraIntervalRequiresFullCrc) {
  const auto known = position_frame(0x4B1618, 1);
  const auto first = position_frame(0x4B1618, 3);
  const auto next = adsb::modes::encode_df11(0x7C9999, 5, 9);  // nonzero interrogator code
  const auto iq = render({{known, 40, 0.3}, {first, 300, 0.2}, {next, 403, 0.22, 2.0}},
                         2.4e6, 2400, 0.002, 1);
  DemodConfig cfg;
  cfg.track_position_prior = false;
  const auto guarded = demod_floats(iq, cfg);
  ASSERT_EQ(guarded.size(), 2u);
  EXPECT_EQ(hex(guarded[1]), hex(first));
  EXPECT_GE(guarded[1].flipped_bits[0], 0);

  // An explicit 32 us ordinary scan accepts this DF11 in the same samples.
  cfg.resume_overlap_us = 32;
  const auto full = demod_floats(iq, cfg);
  ASSERT_EQ(full.size(), 3u);
  EXPECT_EQ(hex(full[2]), hex(next));
}

TEST(Demod, PositionRepairLeavesRoomForCleanOverlappingReply) {
  constexpr double fs = 2.4e6, samples_per_us = fs / 1e6;
  constexpr double delay_us = 103.0;
  constexpr std::uint32_t icao = 0x4B1612;
  const auto position = [](int k) {
    return adsb::modes::encode_airborne_position(icao, 30000,
        adsb::modes::cpr_encode(40.0 + k * 0.000001, -88.0, (k & 1) != 0, false));
  };
  std::vector<Burst> bursts{{position(0), 20, 0.3}, {position(1), 180, 0.3}};
  constexpr int count = 160;
  for (int k = 2; k < count; ++k) {
    const double start = 360.0 * k;
    bursts.push_back({position(k), start, 0.045 + 0.015 * (k % 6), 0.37 * k, 0});
    bursts.push_back({position_frame(0x7C9999, k), start + delay_us,
                      0.045 + 0.015 * ((k / 6) % 8), 0.63 * k, 0});
  }
  const auto iq = render(bursts, fs, static_cast<std::size_t>(samples_per_us * (count * 360.0 + 300)), 0.01, 29);
  const auto bytes = as_bytes(iq, SampleFormat::kCf32);
  DemodConfig cfg;
  cfg.kalman_repair_nis_max = 10.0;
  cfg.kalman_repair_pool = 24;
  cfg.kalman_repair_fallback = true;
  const auto frames = demod_all(bytes, SampleFormat::kCf32, cfg, 777);
  const auto whole = demod_all(bytes, SampleFormat::kCf32, cfg);
  ASSERT_EQ(frames.size(), whole.size());
  for (std::size_t i = 0; i < frames.size(); ++i) {
    EXPECT_EQ(hex(frames[i]), hex(whole[i]));
    EXPECT_DOUBLE_EQ(frames[i].sample_pos, whole[i].sample_pos);
  }
  cfg.resume_overlap_us = 0.0;
  const auto without_overlap = demod_all(bytes, SampleFormat::kCf32, cfg);
  const auto matches = [](const DemodFrame& frame, const Burst& sent) {
    return std::abs(frame.sample_pos - sent.start_us * samples_per_us) < 2.0 &&
        frame.len == sent.frame.len && std::memcmp(frame.bytes, sent.frame.bytes, frame.len) == 0;
  };
  bool retained_pair = false;
  for (std::size_t i = 2; i < bursts.size(); i += 2) {
    const auto repaired = [&](const DemodFrame& f) { return f.position_repaired && matches(f, bursts[i]); };
    if (std::none_of(without_overlap.begin(), without_overlap.end(), repaired) ||
        std::none_of(frames.begin(), frames.end(), repaired)) continue;
    const auto clean = [&](const DemodFrame& f) {
      return f.flipped_bits[0] < 0 && f.corrected_bit < 0 && matches(f, bursts[i + 1]);
    };
    if (std::none_of(without_overlap.begin(), without_overlap.end(), clean) &&
        std::any_of(frames.begin(), frames.end(), clean)) {
      retained_pair = true;
      break;
    }
  }
  EXPECT_TRUE(retained_pair);
}

TEST(Demod, AVerifiedIdentificationProvidesBitPriorsForWeakRepeats) {
  constexpr std::uint32_t icao = 0x4B1612;
  const Frame ident = adsb::modes::encode_identification(icao, "UAL1234 ", 0xA3);
  const Frame position = position_frame(icao);
  std::vector<Burst> bursts{{ident, 20.0, 0.3}};
  for (int k = 0; k < 250; ++k) {
    bursts.push_back({k % 5 == 0 ? position : ident, 300.0 + 300.0 * k,
                      0.05, 0.37 * k, 0});
  }
  const auto iq = render(bursts, 2.4e6, static_cast<std::size_t>(2.4 * (300.0 * 250 + 600)), 0.01, 19);
  DemodConfig plain;
  plain.probabilistic_bits = false;
  const auto without = demod_floats(iq, plain);
  const auto with = demod_floats(iq, DemodConfig{});
  auto count = [&](const auto& frames) {
    std::size_t good = 0, wrong = 0;
    for (const auto& frame : frames) {
      (hex(frame) == hex(ident) || hex(frame) == hex(position) ? good : wrong)++;
    }
    return std::pair{good, wrong};
  };
  const auto [plain_good, plain_wrong] = count(without);
  const auto [prior_good, prior_wrong] = count(with);
  ::testing::Test::RecordProperty("without_prior_correct", static_cast<int>(plain_good));
  ::testing::Test::RecordProperty("with_prior_correct", static_cast<int>(prior_good));
  ::testing::Test::RecordProperty("without_prior_wrong", static_cast<int>(plain_wrong));
  ::testing::Test::RecordProperty("with_prior_wrong", static_cast<int>(prior_wrong));
  EXPECT_GT(prior_good, plain_good);
  EXPECT_EQ(prior_wrong, plain_wrong);
  for (const auto& frame : without) {
    EXPECT_TRUE(std::any_of(with.begin(), with.end(), [&](const DemodFrame& candidate) {
      return hex(candidate) == hex(frame) && std::fabs(candidate.sample_pos - frame.sample_pos) < 0.5;
    }));
  }
  DemodConfig expired;
  expired.identity_prior_ttl_s = 0.0001;  // shorter than the 300 us inter-frame spacing
  const auto stale = demod_floats(iq, expired);
  ASSERT_EQ(stale.size(), without.size());
  for (std::size_t i = 0; i < stale.size(); ++i) {
    EXPECT_EQ(hex(stale[i]), hex(without[i]));
    EXPECT_NEAR(stale[i].sample_pos, without[i].sample_pos, 0.01);
  }
}

// A flipped frame never keeps an address known: after a strong DF11, only
// low-SNR DF4 replies follow (Address/Parity frames, which never refresh
// an address themselves); once the address times out, none decodes, even
// though flips recovered some before.
TEST(Demod, WeakBitFlipsDoNotKeepAnAddressKnown) {
  const std::uint32_t icao = 0x4B1612;
  std::vector<Burst> bursts;
  bursts.push_back({adsb::modes::encode_df11(icao, 5), 20.0, 0.3, 0, 0});
  for (int k = 0; k < 300; ++k) bursts.push_back({adsb::modes::encode_df4(icao, 30000 + 100 * k), 300.0 + 300.0 * k, 0.05, 0.37 * k, 0});
  DemodConfig c;
  c.weak_bits = 2;
  c.weak_bits_address_parity = true;
  c.address_ttl_s = 0.03;
  DemodStats st;
  const auto frames = demod_floats(render(bursts, 2.4e6, static_cast<std::size_t>(2.4 * (300.0 * 300 + 600)), 0.01, 9), c, &st);
  std::size_t before = 0, after = 0;
  for (const auto& f : frames) (f.sample_pos < 2.4e6 * 0.03 ? before : after) += 1;
  EXPECT_GT(st.weak_flipped, 3u);
  EXPECT_GT(before, 20u);
  EXPECT_EQ(after, 0u);
}

TEST(Demod, AddressParityWeakBitFlipsAreOptIn) {
  constexpr std::uint32_t actual = 0x4B1612;
  constexpr std::uint32_t cached = actual ^ (1u << 9);
  std::vector<Burst> bursts{{adsb::modes::encode_df11(cached, 5), 1820.0, 0.3}};
  for (int k = 0; k < 300; ++k) {
    bursts.push_back({adsb::modes::encode_df4(actual, 30000), 6000.0 + 300.0 * k, 0.05, 0.37 * k});
  }
  const auto samples = render(bursts, 2.4e6, 235000, 0.01, 9);
  auto replies = [&](const DemodConfig& cfg) {
    const auto frames = demod_floats(samples, cfg);
    return std::count_if(frames.begin(), frames.end(), [](const DemodFrame& frame) {
      return frame.df == 4 && frame.icao == cached;
    });
  };
  DemodConfig disabled;
  disabled.weak_bits = 0;
  DemodConfig opted_in;
  opted_in.weak_bits_address_parity = true;
  const auto baseline = replies(disabled);
  EXPECT_EQ(replies(DemodConfig{}), baseline);
  EXPECT_GT(replies(opted_in), baseline);
}

// The same replies from an aircraft never verified: no flip is accepted
// (Address/Parity frames do not decode at all, and DF17/DF11 only as read).
TEST(Demod, WeakBitFlipsNeedAKnownAircraft) {
  const FlipRun off = flip_run(0, false), two = flip_run(2, false);
  EXPECT_EQ(two.flipped, 0u);
  EXPECT_EQ(two.decoded, off.decoded);
  EXPECT_EQ(two.wrong, off.wrong);
}

// Noise, silence, a constant carrier, full-scale clipping and a pulse train
// that is not Mode S: nothing comes out.
TEST(Demod, NoiseAndJunkGiveNoFrames) {
  DemodConfig fix;
  fix.fix_single_bit = true;
  DemodConfig weak;
  weak.weak_bits = 2;
  for (const DemodConfig& cfg : {DemodConfig{}, fix, weak}) {
    DemodStats st;
    EXPECT_TRUE(demod_floats(render({}, 2.4e6, 2'400'000, 0.05, 7), cfg, &st).empty());
    // The filters before the bit reading keep noise cheap (measured: the
    // gate passes 1.2% of positions, 83 of them in 2.4 M pass the preamble).
    EXPECT_GT(st.gated, 0u);
    EXPECT_LT(st.gated, 2'400'000u * 25 / 1000);
    EXPECT_LT(st.preambles, 300u);
  }
  EXPECT_TRUE(demod_floats(std::vector<float>(2 * 100000, 0.0f), DemodConfig{}).empty());
  std::vector<float> carrier(2 * 100000);
  for (std::size_t k = 0; k < 100000; ++k) {
    carrier[2 * k] = static_cast<float>(0.5 * std::cos(0.01 * static_cast<double>(k)));
    carrier[2 * k + 1] = static_cast<float>(0.5 * std::sin(0.01 * static_cast<double>(k)));
  }
  EXPECT_TRUE(demod_floats(carrier, DemodConfig{}).empty());
  std::vector<std::uint8_t> clipped(2 * 200000);
  adsb::Rng rng(3);
  for (auto& b : clipped) b = (rng.next() & 1) ? 255 : 0;
  EXPECT_TRUE(demod_all(clipped, SampleFormat::kCu8, DemodConfig{}).empty());
  std::vector<float> square(2 * 100000, 0.0f);
  for (std::size_t k = 0; k < 100000; ++k) square[2 * k] = (k / 3) % 2 ? 0.4f : 0.0f;
  EXPECT_TRUE(demod_floats(square, DemodConfig{}).empty());
}

TEST(Demod, WeakFramesFadeOutAndStrongOnesAllDecode) {
  // 200 frames per level, 400 us apart (30% of the time busy).
  auto rate = [](double amp, double spacing = 400.0, const DemodConfig& cfg = DemodConfig{}) {
    std::vector<Burst> bursts;
    for (int k = 0; k < 200; ++k) bursts.push_back({position_frame(0x400000 + static_cast<std::uint32_t>(k), k), 20.0 + spacing * k, amp, 0.3 * k, 0});
    const auto frames = demod_floats(render(bursts, 2.4e6, static_cast<std::size_t>(2.4 * (spacing * 200 + 200)), 0.01, 5), cfg);
    return static_cast<double>(frames.size()) / 200.0;
  };
  // Noise sigma 0.01 per component (mean magnitude 0.0125). At 0.015 the
  // pulses are below the 2x preamble threshold. Higher up, bit errors decide.
  // At 2.4 MS/s a sample straddling two half-bits counts toward both, so the
  // half-bit comparison alone keeps only about half of the pulse amplitude as
  // contrast; the sequence detector models those samples. Measured (400
  // frames): 0.05 -> 22% / 44%, 0.06 -> 64% / 88%, 0.08 -> 96% / 99%, 0.10
  // -> 99% / 100% (comparison alone / with the detector).
  const double weak = rate(0.015), mid = rate(0.06), strong = rate(0.10);
  EXPECT_LT(weak, 0.5);
  EXPECT_GT(mid, 0.8);
  EXPECT_EQ(strong, 1.0);
  DemodConfig no_seq;
  no_seq.sequence_detector = false;
  EXPECT_LT(rate(0.06, 400.0, no_seq), mid - 0.15);  // the detector is worth it
  EXPECT_LE(weak, mid);
  // 20 us apart (86% busy): the noise floor estimate rises (few samples
  // hold only noise), but strong frames still all decode.
  EXPECT_EQ(rate(0.15, 140.0), 1.0);
}

// The sequence detector reads short (56-bit) frames too: one pass serves
// both lengths (the path through the first 56 bits does not depend on the
// rest), so weak DF11 replies gain as much as long frames do.
TEST(Demod, TheSequenceDetectorAlsoReadsShortFrames) {
  auto rate = [](bool sequence) {
    std::vector<Burst> bursts;
    for (int k = 0; k < 300; ++k) {
      bursts.push_back({adsb::modes::encode_df11(0x500000 + static_cast<std::uint32_t>(k), 5), 20.0 + 200.0 * k, 0.055, 0.3 * k, 0});
    }
    DemodConfig c;
    c.sequence_detector = sequence;
    DemodStats st;
    const auto frames = demod_floats(render(bursts, 2.4e6, static_cast<std::size_t>(2.4 * (200 * 300 + 200)), 0.01, 8), c, &st);
    for (const auto& f : frames) EXPECT_EQ(f.len, 7);
    return std::make_pair(static_cast<double>(frames.size()) / 300.0, st.sequence_decoded);
  };
  const auto [with, seq] = rate(true);
  const auto [without, none] = rate(false);
  EXPECT_EQ(none, 0u);
  EXPECT_GT(seq, 20u);
  EXPECT_GT(with, without + 0.1);
}

// ---------------------------------------------------------------------------
// Streaming
// ---------------------------------------------------------------------------

TEST(Demod, OutputDoesNotDependOnHowTheInputIsSplit) {
  std::vector<Burst> bursts;
  adsb::Rng rng(9);
  double t = 30;
  for (int k = 0; k < 300; ++k) {
    const bool shrt = rng.uniform() < 0.3;
    const auto icao = 0x500000 + static_cast<std::uint32_t>(k % 7);
    bursts.push_back({shrt ? adsb::modes::encode_df11(icao) : position_frame(icao, k), t, rng.uniform(0.08, 0.5), rng.uniform(0, 6), 0});
    t += (shrt ? 64 : 120) + rng.uniform(0.0, 200.0);
  }
  const auto bytes = as_bytes(render(bursts, 2.4e6, static_cast<std::size_t>((t + 50) * 2.4), 0.01, 4), SampleFormat::kCu8);
  DemodConfig small;
  small.block_samples = 1024;
  const auto ref = demod_all(bytes, SampleFormat::kCu8, DemodConfig{});
  EXPECT_GT(ref.size(), 280u);
  for (std::size_t chunk : {std::size_t{1024}, std::size_t{1000}, std::size_t{777}, std::size_t{4096}, std::size_t{65536}}) {
    const auto got = demod_all(bytes, SampleFormat::kCu8, chunk <= 1024 ? small : DemodConfig{}, chunk);
    ASSERT_EQ(got.size(), ref.size()) << chunk;
    for (std::size_t i = 0; i < got.size(); ++i) {
      EXPECT_EQ(hex(got[i]), hex(ref[i]));
      EXPECT_EQ(got[i].sample_pos, ref[i].sample_pos);
    }
  }
}

// Noise that changes within each 65,536-sample block, and two block sizes:
// the floor at a position comes from the blocks before it only, however
// many blocks one feed() completes (a 16-entry ring once read estimates from
// tens of milliseconds later with the default block size).
TEST(Demod, NoiseFloorDependsOnlyOnEarlierSamples) {
  std::vector<Burst> bursts;
  for (int k = 0; k < 300; ++k) bursts.push_back({position_frame(0x400000 + static_cast<std::uint32_t>(k), k), 20.0 + 400.0 * k, 0.06, 0.3 * k, 0});
  const std::size_t n = static_cast<std::size_t>(2.4 * (400 * 300 + 200));
  auto iq = render(bursts, 2.4e6, n, 0.01, 5);
  auto extra = render({}, 2.4e6, n, 0.03, 6);
  for (std::size_t k = 0; k < n; ++k) {
    if ((k % 65536) >= 32768) {
      iq[2 * k] += extra[2 * k];
      iq[2 * k + 1] += extra[2 * k + 1];
    }
  }
  const auto bytes = as_bytes(iq, SampleFormat::kCf32);
  DemodConfig small;
  small.block_samples = 1024;
  const auto big = demod_all(bytes, SampleFormat::kCf32, DemodConfig{});
  const auto tiny = demod_all(bytes, SampleFormat::kCf32, small, 1000);
  ASSERT_GT(big.size(), 100u);
  ASSERT_EQ(big.size(), tiny.size());
  for (std::size_t i = 0; i < big.size(); ++i) {
    EXPECT_EQ(hex(big[i]), hex(tiny[i]));
    EXPECT_EQ(big[i].sample_pos, tiny[i].sample_pos);
    EXPECT_EQ(big[i].noise, tiny[i].noise);
  }
}

// The timing climb reaches further at high rates; the margins grow with it
// (ASan found writes before the template buffer at 60 and 100 MS/s).
TEST(Demod, HighSampleRates) {
  for (double fs : {25e6, 60e6, 100e6}) {
    const Frame f = position_frame(0x4840D6, 1);
    for (double frac : {0.0, 0.37, 0.81}) {
      const double start_us = 100.0 + frac / (fs / 1e6);
      const auto frames = demod_floats(render({{f, start_us, 0.3}}, fs, static_cast<std::size_t>(300 * fs / 1e6), 0.01), config_at(fs));
      ASSERT_EQ(frames.size(), 1u) << fs;
      EXPECT_EQ(hex(frames[0]), hex(f));
      EXPECT_NEAR(frames[0].sample_pos, start_us * fs / 1e6, 0.02 * fs / 1e6);
    }
  }
}

TEST(Demod, NonFiniteSamplesCountAsSilence) {
  const Frame f = position_frame(0x4840D6, 1);
  auto iq = render({{f, 100.0, 0.3}, {f, 1000.0, 0.3}}, 2.4e6, 4800, 0.01);
  iq[2 * 2000] = std::numeric_limits<float>::quiet_NaN();
  iq[2 * 2100 + 1] = std::numeric_limits<float>::infinity();
  iq[2 * 2200] = -std::numeric_limits<float>::infinity();
  // One NaN in every noise window of the first block: unclamped, every
  // window mean (and so the floor and the gate) would be NaN.
  for (std::size_t k = 0; k < 1024; k += 16) iq[2 * k + 1] = std::numeric_limits<float>::quiet_NaN();
  const auto frames = demod_floats(iq, DemodConfig{});
  ASSERT_EQ(frames.size(), 2u);
  for (const auto& fr : frames) EXPECT_TRUE(std::isfinite(fr.noise) && std::isfinite(fr.signal));
}

// The same through feed_magnitudes(): non-finite magnitudes are silence.
TEST(Demod, NonFiniteMagnitudesCountAsSilence) {
  const Frame f = position_frame(0x4840D6, 1);
  const auto iq = render({{f, 100.0, 0.3}, {f, 1000.0, 0.3}}, 2.4e6, 4800, 0.01);
  std::vector<float> mag(iq.size() / 2);
  for (std::size_t k = 0; k < mag.size(); ++k) mag[k] = std::sqrt(iq[2 * k] * iq[2 * k] + iq[2 * k + 1] * iq[2 * k + 1]);
  for (std::size_t k = 0; k < 1024; k += 16) mag[k] = std::numeric_limits<float>::quiet_NaN();
  mag[3000] = std::numeric_limits<float>::infinity();
  Demodulator d(DemodConfig{});
  std::vector<DemodFrame> frames;
  for (std::size_t off = 0; off < mag.size(); off += 1024) {
    const auto got = d.feed_magnitudes(mag.data() + off, std::min<std::size_t>(1024, mag.size() - off));
    frames.insert(frames.end(), got.begin(), got.end());
  }
  const auto rest = d.flush();
  frames.insert(frames.end(), rest.begin(), rest.end());
  ASSERT_EQ(frames.size(), 2u);
  for (const auto& fr : frames) EXPECT_TRUE(std::isfinite(fr.noise) && std::isfinite(fr.signal));
}

TEST(Demod, FlushFindsAFrameAtTheEndButNotACutOne) {
  const Frame f = position_frame(0x111111);
  // Ends 2 us before the end of the data: found only by flush().
  std::size_t n = static_cast<std::size_t>((100 + 120 + 2) * 2.4);
  auto bytes = as_bytes(render({{f, 100, 0.3}}, 2.4e6, n, 0.01), SampleFormat::kCf32);
  Demodulator d(DemodConfig{});
  EXPECT_TRUE(d.feed(bytes.data(), n, SampleFormat::kCf32).empty());
  const auto rest = d.flush();
  ASSERT_EQ(rest.size(), 1u);
  EXPECT_EQ(hex(rest[0]), hex(f));
  // Cut 10 us short: nothing.
  n = static_cast<std::size_t>((100 + 110) * 2.4);
  bytes = as_bytes(render({{f, 100, 0.3}}, 2.4e6, n, 0.01), SampleFormat::kCf32);
  EXPECT_TRUE(demod_all(bytes, SampleFormat::kCf32, DemodConfig{}).empty());
}

// A reply that starts under the last microseconds of the previous one (a
// busy channel). The first frame's last four bits are 1, 1, x, 0, so the
// second's preamble pulses (0, 1, 3.5 us) land on pulses it already has
// and both frames stay intact; with resume_overlap_us = 0 the scan jumps
// past the second preamble.
TEST(Demod, FindsAReplyStartingUnderThePreviousOnesTail) {
  Frame a;
  bool found = false;
  for (int k = 0; k < 4000 && !found; ++k) {
    a = position_frame(0x7C1234, k);
    const std::uint8_t last = a.bytes[13];
    found = (last & 0x0D) == 0x0C;  // bits 108, 109 = 1, bit 111 = 0
  }
  ASSERT_TRUE(found);
  const Frame b = position_frame(0x7C9999, 1);
  const double a_start = 40.0, b_start = a_start + 120.0 - 4.0;
  const auto iq = render({{a, a_start, 0.3}, {b, b_start, 0.3}}, 2.4e6, 2400, 0.005);
  const auto frames = demod_floats(iq, DemodConfig{});
  ASSERT_EQ(frames.size(), 2u);
  EXPECT_EQ(hex(frames[0]), hex(a));
  EXPECT_EQ(hex(frames[1]), hex(b));
  DemodConfig no_overlap;
  no_overlap.resume_overlap_us = 0;
  const auto lost = demod_floats(iq, no_overlap);
  ASSERT_EQ(lost.size(), 1u);
  EXPECT_EQ(hex(lost[0]), hex(a));
}

// 20 frames without a gap (2.4 ms, shorter than the 8 noise blocks the
// floor looks back over), after 4 ms of noise.
TEST(Demod, BackToBackFramesAllDecode) {
  std::vector<Burst> bursts;
  double t = 4000;
  for (int k = 0; k < 20; ++k) {
    bursts.push_back({position_frame(0x600000 + static_cast<std::uint32_t>(k), k), t, 0.3, 0.7 * k, 0});
    t += 120.0;  // the next preamble starts where this frame ends
  }
  EXPECT_EQ(demod_floats(render(bursts, 2.4e6, static_cast<std::size_t>((t + 20) * 2.4), 0.01), DemodConfig{}).size(), 20u);
}

TEST(Demod, BeastOutputRoundTrips) {
  DemodFrame f;
  const Frame src = position_frame(0x1A1A1A);  // 0x1A bytes must be escaped
  std::memcpy(f.bytes, src.bytes, 14);
  f.len = 14;
  f.sample_pos = 0x1A1A1A / 5.0 + 1000.2;  // at 2.4 MS/s: 5 ticks per sample
  f.signal = 0.5f;
  std::vector<std::uint8_t> out;
  const std::size_t n = to_beast(f, 2.4e6, out);
  EXPECT_EQ(n, out.size());
  adsb::ingest::BeastParser p;
  int got = 0;
  p.feed(out.data(), out.size(), [&](const adsb::ingest::BeastFrame& bf) {
    ++got;
    EXPECT_EQ(bf.len, 14);
    EXPECT_EQ(std::memcmp(bf.payload, src.bytes, 14), 0);
    EXPECT_EQ(bf.timestamp, static_cast<std::uint64_t>(std::llround(f.sample_pos * 5.0)));
    EXPECT_EQ(bf.signal, 128);
  });
  EXPECT_EQ(got, 1);
}

// ---------------------------------------------------------------------------
// Scenarios from the IQ generator
// ---------------------------------------------------------------------------

struct Scenario {
  adsb::sim::IqPlan plan;
  std::vector<std::uint8_t> cu8;
};

Scenario scenario(const adsb::sim::SynthConfig& syn, const adsb::sim::IqConfig& cfg) {
  const auto traffic = adsb::sim::generate(syn);
  Scenario s;
  s.plan = adsb::sim::plan_iq(syn, traffic, cfg);
  s.cu8.resize(s.plan.total_samples * 2);
  std::vector<float> chunk(2 * adsb::sim::kIqChunkSamples);
  for (std::uint64_t c = 0; c * adsb::sim::kIqChunkSamples < s.plan.total_samples; ++c) {
    const std::size_t n = adsb::sim::render_iq_chunk(s.plan, cfg, c, chunk.data());
    adsb::sim::quantize_iq(chunk.data(), n, adsb::sim::IqFormat::kCu8, s.cu8.data() + c * adsb::sim::kIqChunkSamples * 2);
  }
  return s;
}

Scenario scenario(int aircraft, double seconds, std::uint64_t seed, double noise_figure_db = 5.0) {
  adsb::sim::SynthConfig syn;
  syn.seed = seed;
  syn.aircraft = aircraft;
  syn.duration_s = seconds;
  syn.keep_transmissions = true;
  adsb::sim::IqConfig cfg;
  cfg.seed = seed;
  cfg.noise_figure_db = noise_figure_db;
  return scenario(syn, cfg);
}

struct Score {
  std::size_t clean = 0, clean_hit = 0, matched = 0, false_frames = 0, false_df17 = 0;
  double max_timing = 0.0;
};

// Each truth message is matched by its bytes and a start within 4 samples.
Score score(const adsb::sim::IqPlan& plan, const std::vector<DemodFrame>& frames, double snr_lo, double snr_hi) {
  Score s;
  std::vector<bool> used(plan.messages.size(), false);
  for (const DemodFrame& f : frames) {
    std::size_t best = plan.messages.size();
    double best_d = 4.0;
    for (std::size_t i = 0; i < plan.messages.size(); ++i) {
      const auto& m = plan.messages[i];
      const double d = std::fabs(m.sample_pos - f.sample_pos);
      if (!used[i] && d <= best_d && m.len == f.len && std::memcmp(m.bytes, f.bytes, f.len) == 0) {
        best = i;
        best_d = d;
      }
    }
    if (best == plan.messages.size()) {
      ++s.false_frames;
      if (f.df == 17) ++s.false_df17;
    } else {
      used[best] = true;
      ++s.matched;
      s.max_timing = std::max(s.max_timing, best_d);
    }
  }
  for (std::size_t i = 0; i < plan.messages.size(); ++i) {
    const auto& m = plan.messages[i];
    if (!m.collided && m.snr_db >= snr_lo && m.snr_db < snr_hi) {
      ++s.clean;
      if (used[i]) ++s.clean_hit;
    }
  }
  return s;
}

TEST(DemodScenario, TimingRetryRecoversCleanFramesWithoutLosingPrimaryMatches) {
  adsb::sim::SynthConfig syn;
  syn.seed = 421;
  syn.aircraft = 150;
  syn.duration_s = 1;
  syn.max_range_nm = 180;
  syn.keep_transmissions = true;
  adsb::sim::IqConfig iq;
  iq.seed = syn.seed;
  iq.ground_reflection = 0.4;
  iq.ground_bounce_doppler = true;
  iq.reflectors = {{40.06, -88.25, 250, 15}};
  iq.tx_offset_sd_hz = 120'000;
  iq.tx_drift_sd_hz_per_s = 30;
  iq.full_scale_dbm = -62;
  iq.noise_figure_db = 6;
  const Scenario sc = scenario(syn, iq);

  DemodConfig cfg;
  const auto primary = demod_all(sc.cu8, SampleFormat::kCu8, cfg);
  cfg.timing_retry = true;
  DemodStats stats;
  const auto recovered = demod_all(sc.cu8, SampleFormat::kCu8, cfg, 0, &stats);
  const Score before = score(sc.plan, primary, 15, 30);
  const Score after = score(sc.plan, recovered, 15, 30);
  EXPECT_GT(after.matched, before.matched);
  EXPECT_EQ(after.false_df17, 0u);
  EXPECT_LE(after.max_timing, 0.5);
  EXPECT_GT(stats.timing_recovered, 0u);
  EXPECT_GT(stats.timing_retries, stats.timing_recovered);
  for (const auto& frame : primary) {
    EXPECT_TRUE(std::any_of(recovered.begin(), recovered.end(), [&](const DemodFrame& other) {
      return other.len == frame.len && std::fabs(other.sample_pos - frame.sample_pos) < 0.5 &&
             std::memcmp(other.bytes, frame.bytes, frame.len) == 0;
    })) << hex(frame) << " at " << frame.sample_pos;
  }

  const auto split = demod_all(sc.cu8, SampleFormat::kCu8, cfg, 2371);
  ASSERT_EQ(split.size(), recovered.size());
  for (std::size_t i = 0; i < split.size(); ++i) {
    EXPECT_EQ(hex(split[i]), hex(recovered[i]));
    EXPECT_EQ(split[i].sample_pos, recovered[i].sample_pos);
  }
}

TEST(DemodScenario, DecodesTheGeneratorsTrafficLikeReadsb) {
  const Scenario sc = scenario(80, 3.0, 31);
  const auto frames = demod_all(sc.cu8, SampleFormat::kCu8, DemodConfig{});
  const Score s = score(sc.plan, frames, 15.0, 30.0);
  ASSERT_GT(s.clean, 800u);
  EXPECT_GE(static_cast<double>(s.clean_hit) / static_cast<double>(s.clean), 0.97);
  EXPECT_EQ(s.false_df17, 0u);
  EXPECT_LE(s.false_frames, 10u);
  EXPECT_LT(s.max_timing, 0.5);
}

TEST(DemodScenario, MagnitudeApproximationsCostLittle) {
  const Scenario sc = scenario(60, 2.0, 32);
  DemodConfig exact, lut, ambm;
  lut.magnitude = Magnitude::kLut;
  ambm.magnitude = Magnitude::kAlphaMaxBetaMin;
  const Score se = score(sc.plan, demod_all(sc.cu8, SampleFormat::kCu8, exact), 15.0, 30.0);
  const Score sl = score(sc.plan, demod_all(sc.cu8, SampleFormat::kCu8, lut), 15.0, 30.0);
  const Score sa = score(sc.plan, demod_all(sc.cu8, SampleFormat::kCu8, ambm), 15.0, 30.0);
  EXPECT_LE(std::max(se.clean_hit, sl.clean_hit) - std::min(se.clean_hit, sl.clean_hit), 2u);
  EXPECT_GE(static_cast<double>(sa.clean_hit), 0.99 * static_cast<double>(se.clean_hit));
  EXPECT_EQ(sa.false_df17, 0u);
}

// The output is a pure function of the input: frames, positions and levels
// hash the same on every platform (float arithmetic with -ffp-contract=off,
// no libm in the decisions).
// Every bit of every output field (%a: the exact float), plus the counts
// of the decisions on the way (positions gated, preambles, detector
// decodes, failed checks): a change that moves any value or any decision,
// even by one rounding step, changes the hash. Equal on macOS Clang and
// Linux GCC / Clang, x86-64 and ARM64.
std::string pin_of(const std::vector<DemodFrame>& frames, const DemodStats& st) {
  std::string all;
  for (const DemodFrame& f : frames) {
    char buf[160];
    std::snprintf(buf, sizeof buf, "%s %a %a %a %a\n", hex(f).c_str(), f.sample_pos, static_cast<double>(f.signal),
                  static_cast<double>(f.margin), static_cast<double>(f.noise));
    all += buf;
  }
  all += std::to_string(st.gated) + " " + std::to_string(st.preambles) + " " + std::to_string(st.sequence_decoded) + " " +
         std::to_string(st.bad_crc) + " " + std::to_string(st.unknown_address);
  adsb::Sha256 sha;
  sha.update(all.data(), all.size());
  return adsb::Sha256::hex(sha.finish()).substr(0, 16) + " " + std::to_string(frames.size());
}

// weak_bits 0 pins the output as it was before weak-bit flips existed.
DemodConfig no_flips() {
  DemodConfig c;
  c.weak_bits = 0;
  return c;
}

TEST(DemodScenario, OutputIsPinned) {
  const Scenario sc = scenario(40, 1.0, 33);
  DemodStats st;
  const auto frames = demod_all(sc.cu8, SampleFormat::kCu8, no_flips(), 0, &st);
  EXPECT_EQ(pin_of(frames, st), "7f3519b88bfb0b0f 183");
  DemodStats sd;
  // Here every frame reads without a flip, so the default output is the same.
  const auto with_flips = demod_all(sc.cu8, SampleFormat::kCu8, DemodConfig{}, 0, &sd);
  EXPECT_EQ(pin_of(with_flips, sd) + " " + std::to_string(sd.weak_flipped), "7f3519b88bfb0b0f 183 0");
}

// Weak signals (noise figure 22 dB): many preambles fail the half-bit
// reading, so the sequence detector decides a good share of the frames,
// and the default weak-bit flip recovers some of the rest. Both repair
// pins include gated positions inspected during the CRC-only tail scan.
TEST(DemodScenario, WeakSignalOutputIsPinned) {
  const Scenario sc = scenario(60, 1.0, 34, 22.0);
  DemodStats st;
  const auto frames = demod_all(sc.cu8, SampleFormat::kCu8, no_flips(), 0, &st);
  EXPECT_GT(st.sequence_decoded, 5u);
  EXPECT_EQ(pin_of(frames, st), "a65c4e5264a2da9c 48");
  DemodStats sd;
  const auto with_flips = demod_all(sc.cu8, SampleFormat::kCu8, DemodConfig{}, 0, &sd);
  EXPECT_GT(sd.weak_flipped, 0u);
  EXPECT_EQ(pin_of(with_flips, sd) + " " + std::to_string(sd.weak_flipped), "823e0306d85a727f 50 2");
  DemodConfig original;
  original.weak_pool = 2;
  DemodStats so;
  const auto original_frames = demod_all(sc.cu8, SampleFormat::kCu8, original, 0, &so);
  EXPECT_EQ(pin_of(original_frames, so) + " " + std::to_string(so.weak_flipped), "c91c6266d6a1bbe2 49 1");
}

// ---------------------------------------------------------------------------
// Echoes (step 6)
// ---------------------------------------------------------------------------

struct EchoCase {
  Frame frame;
  double start_us = 0.0;   // direct path
  double delay_us = 0.0;   // echo after it
  double amp = 0.0;        // direct path's amplitude
};

// Frames with an echo 1.5-30 us later at a random carrier phase, 0.3-0.6 or
// (a direct path partly blocked) 1.6-3 times as strong: the copies garble
// each other, and the stronger one may decode.
std::vector<EchoCase> echo_cases(std::vector<Burst>& bursts, int n, std::uint64_t seed) {
  adsb::Rng rng(seed);
  std::vector<EchoCase> cases;
  double t = 40;
  for (int k = 0; k < n; ++k) {
    const Frame f = position_frame(0x710000 + static_cast<std::uint32_t>(k), k);
    const double delay = rng.uniform(1.5, 30.0);
    const double amp0 = rng.uniform(0.15, 0.3);
    const double ratio = k % 2 ? rng.uniform(0.3, 0.6) : rng.uniform(1.6, 3.0);
    const double amp = k % 2 ? amp0 : amp0 / ratio;
    const double ph = rng.uniform(0, 6.283);
    bursts.push_back({f, t, amp, ph, 0});
    bursts.push_back({f, t + delay, amp * ratio, ph + rng.uniform(1.0, 5.0), 0});
    cases.push_back({f, t, delay, amp});
    t += 400;
  }
  return cases;
}

const EchoCase* case_of(const std::vector<EchoCase>& cases, const DemodFrame& f) {
  for (const EchoCase& c : cases) {
    if (hex(c.frame) == hex(f)) return &c;
  }
  return nullptr;
}

// When the echo is what decodes, the frame takes the direct path's time:
// with step 6 every decoded frame is within 0.1 us of its direct path,
// except a few with echoes under 5 us (most of the direct path's samples
// are under the echo's pulses); with it off, many carry their echo's time.
void check_echo_timing(double fs) {
  SCOPED_TRACE(fs);
  std::vector<Burst> bursts;
  const auto cases = echo_cases(bursts, 120, 21);
  const double us = fs / 1e6;
  const auto iq = render(bursts, fs, static_cast<std::size_t>((cases.back().start_us + 400) * us), 0.01, 5);
  DemodConfig off = config_at(fs);
  off.first_arrival_us = 0;
  DemodStats st_on, st_off;
  const auto on = demod_floats(iq, config_at(fs), &st_on);
  const auto plain = demod_floats(iq, off, &st_off);
  EXPECT_EQ(on.size(), plain.size());
  // (2.0 MS/s has a blind phase: fewer frames decode at all.)
  EXPECT_GE(on.size(), fs == 2.0e6 ? 45u : 85u);
  int at_echo = 0, retimed = 0;
  for (const DemodFrame& f : on) {
    const EchoCase* c = case_of(cases, f);
    ASSERT_NE(c, nullptr) << hex(f);
    if ((c->delay_us >= 5.0 && fs != 2.0e6) || f.echo_delay_us > 0) {
      EXPECT_NEAR(f.sample_pos, c->start_us * us, 0.1 * us) << "delay " << c->delay_us;
    }
    if (f.echo_delay_us > 0) {
      ++retimed;
      EXPECT_NEAR(f.echo_delay_us, c->delay_us, 0.1) << hex(f);
      // The direct path's amplitude, not the echo's (which differs by a
      // factor 1.6-3 or 0.3-0.6).
      EXPECT_NEAR(f.signal, c->amp, 0.25 * c->amp) << hex(f);
    }
  }
  for (const DemodFrame& f : plain) {
    const EchoCase* c = case_of(cases, f);
    ASSERT_NE(c, nullptr);
    if (std::abs(f.sample_pos - (c->start_us + c->delay_us) * us) < 0.1 * us) ++at_echo;
    EXPECT_EQ(f.echo_delay_us, 0.0f);
  }
  // At 2.0 MS/s (a half-bit is one sample) the correlation of a direct
  // path is lower and fewer pass first_arrival_match: about 30%.
  EXPECT_GT(at_echo, 30);
  EXPECT_GE(retimed, fs == 2.0e6 ? at_echo / 4 : at_echo * 9 / 10);
  EXPECT_EQ(st_on.retimed, static_cast<std::uint64_t>(retimed));
  EXPECT_EQ(st_off.retimed, 0u);
}

TEST(Demod, AFrameDecodedFromItsEchoTakesTheDirectPathsTime) {
  for (double fs : {2.4e6, 2.0e6, 6.0e6, 12.0e6}) check_echo_timing(fs);
}

// Without echoes nothing is moved, also when replies from other aircraft
// overlap (a reply's preamble that failed under another one has other bits).
TEST(Demod, OverlappingRepliesFromOtherAircraftAreNotTakenForEchoes) {
  std::vector<Burst> bursts;
  adsb::Rng rng(31);
  double t = 30;
  for (int k = 0; k < 400; ++k) {
    const bool shrt = rng.uniform() < 0.3;
    const auto icao = 0x600000 + static_cast<std::uint32_t>(k);
    bursts.push_back({shrt ? adsb::modes::encode_df11(icao) : position_frame(icao, k), t, rng.uniform(0.05, 0.5),
                      rng.uniform(0, 6), 0});
    t += rng.uniform(3.0, 150.0);  // many overlaps
  }
  const double us = 2.4;
  const auto iq = render(bursts, 2.4e6, static_cast<std::size_t>((t + 200) * us), 0.01, 6);
  DemodStats st;
  const auto frames = demod_floats(iq, DemodConfig{}, &st);
  EXPECT_GT(frames.size(), 80u);
  EXPECT_EQ(st.retimed, 0u);
  int real = 0;
  for (const DemodFrame& f : frames) {
    // (DF11 near-misses with an interrogator code are not among the bursts.)
    const Burst* b = nullptr;
    for (const Burst& x : bursts) {
      if (hex(x.frame) == hex(f)) b = &x;
    }
    if (b == nullptr) continue;
    ++real;
    EXPECT_NEAR(f.sample_pos, b->start_us * us, 0.1 * us) << hex(f);
  }
  EXPECT_GT(real, 80);
}

// An echo later than the frame is long decodes as a second copy: dropped
// within the window; a real repeat after it is kept.
TEST(Demod, ACopyOfARecentFrameIsDroppedAsAnEcho) {
  const Frame f = position_frame(0x4840D6, 3);
  const double fs = 2.4e6, us = fs / 1e6;
  const std::vector<Burst> bursts = {{f, 50, 0.3, 0, 0}, {f, 50 + 150, 0.2, 1.0, 0}, {f, 50 + 600, 0.3, 2.0, 0}};
  const auto iq = render(bursts, fs, static_cast<std::size_t>(800 * us), 0.01, 7);
  DemodStats st;
  const auto frames = demod_floats(iq, DemodConfig{}, &st);
  ASSERT_EQ(frames.size(), 2u);
  EXPECT_NEAR(frames[0].sample_pos, 50 * us, 0.1 * us);
  EXPECT_NEAR(frames[1].sample_pos, 650 * us, 0.1 * us);
  EXPECT_EQ(st.duplicates, 1u);
  DemodConfig keep;
  keep.duplicate_window_us = 0;
  DemodStats st0;
  const auto all = demod_floats(iq, keep, &st0);
  ASSERT_EQ(all.size(), 3u);
  EXPECT_NEAR(all[1].sample_pos, 200 * us, 0.1 * us);
  EXPECT_EQ(st0.duplicates, 0u);
  // A different frame at the echo's place is not a copy.
  const std::vector<Burst> other = {{f, 50, 0.3, 0, 0}, {position_frame(0x4840D6, 4), 200, 0.2, 1.0, 0}};
  EXPECT_EQ(demod_floats(render(other, fs, static_cast<std::size_t>(400 * us), 0.01, 8), DemodConfig{}).size(), 2u);
}

// Step 6 looks back into samples an earlier feed() delivered: the output
// still does not depend on how the input is split.
TEST(Demod, EchoHandlingDoesNotDependOnHowTheInputIsSplit) {
  std::vector<Burst> bursts;
  const auto cases = echo_cases(bursts, 60, 41);
  const auto bytes = as_bytes(render(bursts, 2.4e6, static_cast<std::size_t>((cases.back().start_us + 400) * 2.4), 0.01, 9),
                              SampleFormat::kCu8);
  DemodConfig small;
  small.block_samples = 1024;
  DemodStats st;
  const auto ref = demod_all(bytes, SampleFormat::kCu8, DemodConfig{}, 0, &st);
  EXPECT_GT(st.retimed, 5u);
  for (std::size_t chunk : {std::size_t{1024}, std::size_t{777}, std::size_t{5000}}) {
    const auto got = demod_all(bytes, SampleFormat::kCu8, chunk <= 1024 ? small : DemodConfig{}, chunk);
    ASSERT_EQ(got.size(), ref.size()) << chunk;
    for (std::size_t i = 0; i < got.size(); ++i) {
      EXPECT_EQ(hex(got[i]), hex(ref[i]));
      EXPECT_EQ(got[i].sample_pos, ref[i].sample_pos);
      EXPECT_EQ(got[i].echo_delay_us, ref[i].echo_delay_us);
    }
  }
}

}  // namespace
