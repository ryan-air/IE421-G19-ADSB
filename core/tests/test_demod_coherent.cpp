// The demodulator's coherent step (DemodConfig::coherent_level): weak
// replies of an aircraft already heard cleanly, found with its carrier.

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <set>
#include <vector>

#include "adsb/common/portable_math.hpp"
#include "adsb/common/rng.hpp"
#include "adsb/demod/demod.hpp"
#include "adsb/ingest/iq_source.hpp"
#include "adsb/modes/crc24.hpp"
#include "adsb/record/recording.hpp"

namespace {

using adsb::demod::DemodConfig;
using adsb::demod::DemodFrame;
using adsb::demod::DemodStats;
using adsb::demod::Demodulator;
using adsb::demod::SampleFormat;

constexpr double kFs = 2.4e6;
constexpr double kSpu = kFs / 1e6;
constexpr double kTwoPi = 6.283185307179586;

struct Frame14 {
  std::uint8_t b[14];
};

// A DF17 (CA 5) frame of `icao` with a random ME field and its CRC.
Frame14 df17(std::uint32_t icao, adsb::Rng& rng) {
  Frame14 f{};
  f.b[0] = 0x8D;
  f.b[1] = static_cast<std::uint8_t>(icao >> 16);
  f.b[2] = static_cast<std::uint8_t>(icao >> 8);
  f.b[3] = static_cast<std::uint8_t>(icao);
  for (int k = 4; k < 11; ++k) f.b[k] = static_cast<std::uint8_t>(rng.next() & 0xFF);
  const std::uint32_t crc = adsb::modes::crc24(f.b, 11);
  f.b[11] = static_cast<std::uint8_t>(crc >> 16);
  f.b[12] = static_cast<std::uint8_t>(crc >> 8);
  f.b[13] = static_cast<std::uint8_t>(crc);
  return f;
}

// Complex baseband scene (interleaved float I/Q, full scale 1.0).
class Scene {
 public:
  Scene(std::size_t n, double noise_rms, std::uint64_t seed) : iq_(2 * n, 0.0f), rng_(seed) {
    // Complex Gaussian noise, E|z|^2 = noise_rms^2 (Box-Muller with the
    // portable functions, so every platform gets the same samples).
    const double s = noise_rms / std::sqrt(2.0);
    for (std::size_t k = 0; k < n; ++k) {
      const double u1 = std::max(rng_.uniform(), 1e-300), u2 = rng_.uniform();
      const double r = std::sqrt(-2.0 * adsb::pm::log(u1));
      double sn, cs;
      adsb::pm::sincos(kTwoPi * u2, sn, cs);
      iq_[2 * k] = static_cast<float>(s * r * cs);
      iq_[2 * k + 1] = static_cast<float>(s * r * sn);
    }
  }
  // A reply starting at sample `pos` with amplitude `amp` at carrier `f_hz`.
  void add(const Frame14& fr, double pos, double amp, double f_hz) {
    const double phi = kTwoPi * rng_.uniform();
    auto pulse = [&](double u0, double u1) {
      const double a = pos + u0 * kSpu, b = pos + u1 * kSpu;
      for (auto k = static_cast<std::int64_t>(std::floor(a - 0.5)); k <= static_cast<std::int64_t>(std::ceil(b + 0.5)); ++k) {
        const double kd = static_cast<double>(k);
        const double w = std::max(0.0, std::min(kd + 0.5, b) - std::max(kd - 0.5, a));
        if (w <= 0 || k < 0 || static_cast<std::size_t>(k) >= iq_.size() / 2) continue;
        double sn, cs;
        adsb::pm::sincos(phi + kTwoPi * f_hz * (kd - pos) / kFs, sn, cs);
        iq_[2 * static_cast<std::size_t>(k)] += static_cast<float>(amp * w * cs);
        iq_[2 * static_cast<std::size_t>(k) + 1] += static_cast<float>(amp * w * sn);
      }
    };
    for (double u : {0.0, 1.0, 3.5, 4.5}) pulse(u, u + 0.5);
    for (int i = 0; i < 112; ++i) {
      const bool one = (fr.b[i / 8] >> (7 - i % 8)) & 1;
      const double u = 8.0 + i + (one ? 0.0 : 0.5);
      pulse(u, u + 0.5);
    }
  }
  const std::vector<float>& iq() const { return iq_; }
  std::size_t samples() const { return iq_.size() / 2; }

 private:
  std::vector<float> iq_;
  adsb::Rng rng_;
};

struct Planted {
  std::vector<Frame14> strong, weak;
  std::vector<double> weak_pos;
};

// One aircraft (0x4840D6, carrier +50 kHz): strong DF17 every 20 ms for
// the first 100 ms, then weak ones (amplitude `weak_amp`) every 7 ms,
// with a strong one every 100 ms. Noise rms 0.01.
Scene make_scene(double weak_amp, std::uint32_t weak_icao, Planted& p, std::uint64_t seed = 5) {
  const std::size_t n = static_cast<std::size_t>(0.6 * kFs);
  Scene sc(n, 0.01, seed);
  adsb::Rng rng(seed + 100);
  constexpr std::uint32_t kIcao = 0x4840D6;
  for (double ms = 2.0; ms < 590.0; ms += 20.0) {
    if (ms > 100.0 && std::fmod(ms - 2.0, 100.0) != 0.0) continue;
    const Frame14 f = df17(kIcao, rng);
    sc.add(f, ms * 1e-3 * kFs + 0.37, 0.3, 50e3);
    p.strong.push_back(f);
  }
  for (double ms = 110.0; ms < 590.0; ms += 7.0) {
    if (std::fmod(ms - 2.0, 100.0) < 1.0) continue;  // keep clear of the strong ones
    const Frame14 f = df17(weak_icao, rng);
    const double pos = ms * 1e-3 * kFs + rng.uniform();
    sc.add(f, pos, weak_amp, 50e3);
    p.weak.push_back(f);
    p.weak_pos.push_back(pos);
  }
  return sc;
}

DemodConfig config(int level) {
  DemodConfig c;
  c.sample_rate_hz = kFs;
  c.coherent_level = level;
  return c;
}

// Runs the demodulator over the scene (cf32) in blocks of `block` samples.
std::vector<DemodFrame> run(const DemodConfig& cfg, const Scene& sc, std::size_t block, DemodStats* st = nullptr,
                            bool magnitudes_only = false) {
  Demodulator d(cfg);
  std::vector<DemodFrame> out;
  const auto* bytes = reinterpret_cast<const std::uint8_t*>(sc.iq().data());
  std::vector<float> mag(block);
  for (std::size_t i = 0; i < sc.samples(); i += block) {
    const std::size_t m = std::min(block, sc.samples() - i);
    if (magnitudes_only) {
      for (std::size_t k = 0; k < m; ++k) {
        const float re = sc.iq()[2 * (i + k)], im = sc.iq()[2 * (i + k) + 1];
        mag[k] = std::sqrt(re * re + im * im);
      }
      for (const auto& f : d.feed_magnitudes(mag.data(), m)) out.push_back(f);
    } else {
      for (const auto& f : d.feed(bytes + 8 * i, m, SampleFormat::kCf32)) out.push_back(f);
    }
  }
  for (const auto& f : d.flush()) out.push_back(f);
  if (st) *st = d.stats();
  return out;
}

int count_coherent(const std::vector<DemodFrame>& v) {
  return static_cast<int>(std::count_if(v.begin(), v.end(), [](const DemodFrame& f) { return f.coherent_level >= 0; }));
}

bool is_weak(const Planted& p, const DemodFrame& f, double* pos_err = nullptr) {
  for (std::size_t i = 0; i < p.weak.size(); ++i) {
    if (f.len == 14 && std::memcmp(f.bytes, p.weak[i].b, 14) == 0) {
      if (pos_err) *pos_err = f.sample_pos - p.weak_pos[i];
      return true;
    }
  }
  return false;
}

TEST(DemodCoherent, OffByDefault) {
  const DemodConfig c;
  EXPECT_EQ(c.coherent_level, -1);
  EXPECT_FALSE(c.coherent_loose);
  EXPECT_FALSE(c.coherent_control);
}

TEST(DemodCoherent, ValidatesItsOptions) {
  DemodConfig c = config(0);
  EXPECT_TRUE(adsb::demod::validate(c));
  for (int bad : {-2, 4}) {
    c = config(bad);
    EXPECT_FALSE(adsb::demod::validate(c)) << bad;
  }
  c = config(0);
  c.coherent_rho_min = 0.0;
  EXPECT_FALSE(adsb::demod::validate(c));
  c = config(0);
  c.coherent_min_estimates = 10;
  EXPECT_FALSE(adsb::demod::validate(c));
  c = config(0);
  c.coherent_max_aircraft = 0;
  EXPECT_FALSE(adsb::demod::validate(c));
  c = config(0);
  c.coherent_window_s = 0.0;
  EXPECT_FALSE(adsb::demod::validate(c));
  c = config(0);
  c.coherent_chase_pool = 25;
  EXPECT_FALSE(adsb::demod::validate(c));
}

// Weak replies (9.5 dB per sample) of an aircraft heard cleanly before:
// the magnitude path finds few, the coherent step many of the rest (most
// with level 1), and nothing it emits is wrong; the magnitude path's
// frames are all kept.
TEST(DemodCoherent, FindsWeakRepliesOfAKnownAircraft) {
  Planted p;
  const Scene sc = make_scene(0.03, 0x4840D6, p);
  DemodStats s_off, s0;
  const auto off = run(config(-1), sc, 1 << 16, &s_off);
  int weak0 = 0;
  for (const auto& f : run(config(0), sc, 1 << 16, &s0)) {
    weak0 += is_weak(p, f);
    if (f.coherent_level >= 0) {
      EXPECT_EQ(f.coherent_level, 0);
    }
  }
  DemodStats s_on;
  const auto on = run(config(1), sc, 1 << 16, &s_on);
  int weak_off = 0, weak_on = 0;
  for (const auto& f : off) weak_off += is_weak(p, f);
  for (const auto& f : on) {
    double err = 0.0;
    const bool w = is_weak(p, f, &err);
    weak_on += w;
    if (f.coherent_level >= 0) {
      EXPECT_TRUE(w) << "coherent frame that was not planted";
      EXPECT_LE(f.coherent_level, 1);
      EXPECT_NEAR(err, 0.0, 0.3);
      EXPECT_EQ(f.icao, 0x4840D6u);
      EXPECT_EQ(f.corrected_bit, -1);
      EXPECT_EQ(f.flipped_bits[0], -1);
    }
  }
  const int n = static_cast<int>(p.weak.size());
  EXPECT_GE(n, 50);
  EXPECT_LT(weak_off, n / 4);
  EXPECT_GE(weak0, weak_off + 5);
  EXPECT_GE(weak_on, weak_off + n / 4);
  EXPECT_GT(s_on.coherent_by_level[1], 0u);
  EXPECT_EQ(static_cast<std::uint64_t>(count_coherent(on)), s_on.coherent_frames);
  EXPECT_GT(s_on.coherent_estimates, 3u);
  // Every frame of the magnitude path is still there, with the same values.
  for (const auto& f : off) {
    const bool kept = std::any_of(on.begin(), on.end(), [&](const DemodFrame& g) {
      return g.coherent_level < 0 && g.len == f.len && std::memcmp(g.bytes, f.bytes, f.len) == 0 &&
             g.sample_pos == f.sample_pos && g.signal == f.signal;
    });
    EXPECT_TRUE(kept) << f.sample_pos;
  }
  // Loose candidates find at least as many.
  DemodConfig loose = config(1);
  loose.coherent_loose = true;
  int weak_loose = 0;
  for (const auto& f : run(loose, sc, 1 << 16)) {
    if (f.coherent_level >= 0) {
      EXPECT_TRUE(is_weak(p, f));
    }
    weak_loose += is_weak(p, f);
  }
  EXPECT_GE(weak_loose, weak_on);
}

// Weak replies (6 dB) from an aircraft never heard cleanly (the
// magnitude path decodes none of them): nothing, at any level.
// An aircraft is searched only once it has coherent_min_estimates carrier
// estimates and only within coherent_window_s of its last frame: with 9
// estimates required, nothing before the magnitude path has decoded 9 of
// its frames (each gives at most one estimate); with a 30 ms window,
// nothing more than 30 ms after the last frame of the aircraft that the
// magnitude path decoded.
TEST(DemodCoherent, SearchesOnlyEstimatedRecentlyHeardAircraft) {
  Planted p;
  const Scene sc = make_scene(0.03, 0x4840D6, p);
  DemodConfig nine = config(1);
  nine.coherent_min_estimates = 9;
  const auto v9 = run(nine, sc, 1 << 16);
  int heard = 0, late = 0;
  for (const auto& f : v9) {
    if (f.coherent_level < 0) {
      ++heard;
    } else {
      EXPECT_GE(heard, 9) << "searched before its 9th estimate at " << f.sample_pos;
      ++late;
    }
  }
  EXPECT_GT(late, 0);
  EXPECT_LT(late, count_coherent(run(config(1), sc, 1 << 16)));

  DemodConfig shortw = config(1);
  shortw.coherent_window_s = 0.03;
  const auto vw = run(shortw, sc, 1 << 16);
  double last = -1e18;
  int inside = 0;
  for (const auto& f : vw) {
    if (f.coherent_level < 0) {
      last = std::max(last, f.sample_pos);
    } else {
      EXPECT_LE(f.sample_pos, last + 0.03 * kFs + 1.0) << "searched outside the window";
      ++inside;
    }
  }
  EXPECT_GT(inside, 0);
  EXPECT_LT(inside, count_coherent(run(config(1), sc, 1 << 16)));
}

// No frame comes out twice (coherent step and magnitude path).
TEST(DemodCoherent, NoFrameIsEmittedTwice) {
  Planted p;
  const Scene sc = make_scene(0.06, 0x4840D6, p);
  DemodConfig c = config(3);
  c.coherent_loose = true;
  DemodStats st;
  const auto v = run(c, sc, 1 << 16, &st);
  for (std::size_t i = 0; i < v.size(); ++i) {
    for (std::size_t j = i + 1; j < v.size() && v[j].sample_pos < v[i].sample_pos + 480.0; ++j) {
      const bool same = v[i].len == v[j].len && std::memcmp(v[i].bytes, v[j].bytes, v[i].len) == 0;
      EXPECT_FALSE(same) << v[i].sample_pos << " " << v[j].sample_pos;
    }
  }
  EXPECT_GT(st.coherent_superseded, 0u);
}

TEST(DemodCoherent, UnknownAddressIsNeverAccepted) {
  Planted p;
  const Scene sc = make_scene(0.02, 0xABCDEF, p);
  const auto off = run(config(-1), sc, 1 << 16);
  EXPECT_EQ(std::count_if(off.begin(), off.end(), [&](const DemodFrame& f) { return is_weak(p, f); }), 0);
  for (int level : {0, 1, 2, 3}) {
    DemodConfig c = config(level);
    c.coherent_loose = true;
    DemodStats st;
    const auto on = run(c, sc, 1 << 16, &st);
    EXPECT_EQ(count_coherent(on), 0) << level;
    EXPECT_GT(st.coherent_candidates, 0u);
  }
  // Control: the known aircraft's weak replies searched under an unused
  // address give nothing either.
  Planted q;
  const Scene sk = make_scene(0.03, 0x4840D6, q);
  DemodConfig c = config(3);
  c.coherent_control = true;
  EXPECT_EQ(count_coherent(run(c, sk, 1 << 16)), 0);
}

TEST(DemodCoherent, FramesStayInTimeOrderAndDoNotDependOnBlockSize) {
  Planted p;
  const Scene sc = make_scene(0.03, 0x4840D6, p);
  for (bool loose : {false, true}) {
    DemodConfig c = config(1);
    c.coherent_loose = loose;
    const auto ref = run(c, sc, 1 << 16);
    ASSERT_GT(count_coherent(ref), 0);
    for (std::size_t i = 1; i < ref.size(); ++i) EXPECT_LE(ref[i - 1].sample_pos, ref[i].sample_pos) << i;
    for (std::size_t block : {std::size_t{1024}, std::size_t{1500}, std::size_t{4093}, std::size_t{20000}}) {
      c.block_samples = std::max<std::size_t>(block, 1024);
      const auto got = run(c, sc, block);
      ASSERT_EQ(got.size(), ref.size()) << block;
      for (std::size_t i = 0; i < ref.size(); ++i) {
        EXPECT_EQ(std::memcmp(got[i].bytes, ref[i].bytes, 14), 0) << block << " " << i;
        EXPECT_EQ(got[i].sample_pos, ref[i].sample_pos) << block << " " << i;
        EXPECT_EQ(got[i].signal, ref[i].signal) << block << " " << i;
        EXPECT_EQ(got[i].coherent_level, ref[i].coherent_level) << block << " " << i;
      }
    }
  }
}

// With magnitudes only there are no complex samples: the step sees
// silence, and the output is the magnitude path's.
TEST(DemodCoherent, MagnitudesOnlyFindNothingCoherent) {
  Planted p;
  const Scene sc = make_scene(0.03, 0x4840D6, p);
  const auto off = run(config(-1), sc, 1 << 16, nullptr, true);
  DemodStats st;
  const auto on = run(config(0), sc, 1 << 16, &st, true);
  EXPECT_EQ(count_coherent(on), 0);
  EXPECT_EQ(st.coherent_estimates, 0u);
  ASSERT_EQ(on.size(), off.size());
  for (std::size_t i = 0; i < on.size(); ++i) EXPECT_EQ(on[i].sample_pos, off[i].sample_pos);
}

// Recorded as repaired frames (the track engine trusts them only for an
// existing track).
TEST(DemodCoherent, RecordedAsRepaired) {
  DemodFrame f;
  f.len = 14;
  f.bytes[0] = 0x8D;
  double end = 0.0;
  EXPECT_EQ(adsb::ingest::frame_record(f, kFs, 0, end).flags, 0);
  f.coherent_level = 0;
  EXPECT_EQ(adsb::ingest::frame_record(f, kFs, 0, end).flags, adsb::record::record_flags::kRepaired);
}

}  // namespace
