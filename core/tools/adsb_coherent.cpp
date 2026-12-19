// adsb-coherent: offline experiment for carrier-aided ("GNSS-like")
// detection of weak Mode S replies. Not part of the live pipeline.
//
//   adsb-coherent INPUT [options] --out ALL.beast [--additions FILE.csv]
//
// Idea: a transponder's carrier is stable (about 100 Hz over minutes) and
// the first 32 bits of its DF17 and DF11 replies are fixed (format, CA and
// the 24-bit address). Knowing both, the preamble and the header can be
// correlated coherently, and the remaining bits decided against the
// carrier's phase instead of comparing magnitudes.
//
//  1. Pass 1: the normal Demodulator over the whole input (its default
//     configuration, so pass 1 == adsb-demod). For each clean DF17/DF11
//     frame the carrier is estimated (CarrierEstimator); per aircraft the
//     carrier at time t is the median of the nearest estimates in time.
//  2. Pass 2. Candidate starts come from a loose magnitude prefilter shared
//     by every aircraft (mean preamble pulse >= --pre-ratio x the noise
//     mean magnitude and >= --pre-quiet x the preamble's quiet parts, at
//     --phases fractional starts, local maxima over +-3 samples; starts
//     within 3 samples of a pass-1 frame are skipped). At each candidate,
//     for every aircraft whose sightings +- --margin s cover it, the
//     preamble + DF17 header (and DF11 header: format, CA, address) is
//     correlated coherently at the aircraft's carrier: C = sum over pulse
//     intervals of (interval sum of w_k z_k) e^{-j 2 pi f t}. T = |C|^2 /
//     (noise power * sum w^2) (exponential(1) on noise) must reach --t-min
//     and the correlation coefficient |C|^2 / (sum w^2 sum |z|^2) --rho-min.
//     Survivors: the samples are mixed down by the carrier, the start
//     refined in 0.05-sample steps, the phase taken from the header fit,
//     every bit decided as Re(e^-j phi (first half - second half)), then
//     phase and frequency re-fitted from all decided pulses and the bits
//     decided again.
//  3. Acceptance levels per candidate (lowest that passes is recorded):
//       0 strict: every bit decided from the signal; DF17 syndrome 0, DF11
//         syndrome = an interrogator code this aircraft used twice in pass
//         1 (0 if none), decided address == the aircraft's.
//       1 strict + Chase: flip up to 2 of the --chase-pool least reliable
//         bits.
//       2 aided: the 32 header bits forced to the aircraft's; the rest as 0.
//       3 aided + Chase.
//     Frames at level <= --accept-level and not decoded by pass 1 (same
//     bytes within 200 us) are additions.
//  --control replaces every aircraft's address by an unused one: every
//  acceptance is then false (false-accept rate of each level).
//  --plant N --plant-snr DB plants N ideal DF17 replies of tracked aircraft,
//  at their carrier, in clear air (no pass-1 frame within 300 us), at a
//  per-sample SNR of DB (pulse power / complex noise power), and reports
//  how many pass 1 and pass 2 recover. --plant-search searches only
//  +- 1 ms around the planted frames (fast; fewer chances of false accepts
//  than a full search).

#include <algorithm>
#include <atomic>
#include <bitset>
#include <chrono>
#include <cmath>
#include <complex>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include "adsb/common/rng.hpp"
#include "adsb/demod/carrier.hpp"
#include "adsb/demod/demod.hpp"
#include "adsb/ingest/iq_source.hpp"
#include "adsb/modes/altitude.hpp"
#include "adsb/modes/crc24.hpp"

namespace {

using adsb::demod::DemodFrame;
using adsb::demod::SampleFormat;
using cf = std::complex<double>;

constexpr double kPi = 3.14159265358979323846;

void usage() {
  std::fprintf(stderr,
               "usage: adsb-coherent INPUT [options]\n"
               "  INPUT               NAME.sigmf-data / .sigmf-meta, raw IQ file, or - (stdin)\n"
               "  --format F          cu8 | cs8 | cs16 | sc16q11 | cf32 (raw input)\n"
               "  --rate HZ           sample rate (raw input; default 2.4e6)\n"
               "  --seconds S         use at most the first S seconds\n"
               "  --out FILE          Beast: pass-1 frames + accepted additions, in time order\n"
               "  --pass1-out FILE    Beast: pass-1 frames only\n"
               "  --out-levels P      Beast like --out for every level: P.L0.beast .. P.L3.beast\n"
               "  --additions FILE    CSV of pass-2 frames not in pass 1 (every level)\n"
               "  --accept-level N    0 strict .. 3 aided+Chase (default 0)\n"
               "  --min-frames N      carrier estimates an aircraft needs (default 3)\n"
               "  --margin S          search this long around an aircraft's sightings (default 5)\n"
               "  --phases N          fractional starts per sample in the search (default 2)\n"
               "  --pre-ratio X       prefilter: mean preamble pulse / noise mean magnitude (default 1.3)\n"
               "  --pre-quiet X       prefilter: mean preamble pulse / preamble quiet parts (default 1.3)\n"
               "  --t-min X           detection threshold on T (default 20)\n"
               "  --rho-min X         correlation coefficient^2 threshold (default 0.5)\n"
               "  --chase-pool N      least reliable bits tried for Chase flips (default 6)\n"
               "  --no-df11           search only the DF17 template\n"
               "  --control           unused addresses instead of the aircraft's (false-accept control)\n"
               "  --plant N --plant-snr DB [--plant-seed S] [--plant-search]\n"
               "  --threads N         (default: hardware)\n");
}

bool parse_double(const char* v, double& out) {
  char* end = nullptr;
  out = std::strtod(v, &end);
  return end != v && *end == '\0' && std::isfinite(out);
}

double overlap(double a0, double a1, double b0, double b1) {
  const double lo = std::max(a0, b0);
  const double hi = std::min(a1, b1);
  return hi > lo ? hi - lo : 0.0;
}

// Pulse interval (us from the preamble start) of preamble pulse q (0..3).
void preamble_us(int q, double& a, double& b) {
  static constexpr double kStart[4] = {0.0, 1.0, 3.5, 4.5};
  a = kStart[q];
  b = a + 0.5;
}
// Interval of data bit i's half (0 first, 1 second).
void half_us(int i, int half, double& a, double& b) {
  a = 8.0 + i + 0.5 * half;
  b = a + 0.5;
}

int bit_of(const std::uint8_t* bytes, int i) { return (bytes[i >> 3] >> (7 - (i & 7))) & 1; }
void set_bit(std::uint8_t* bytes, int i, int v) {
  const auto m = static_cast<std::uint8_t>(1u << (7 - (i & 7)));
  if (v) bytes[i >> 3] = static_cast<std::uint8_t>(bytes[i >> 3] | m);
  else bytes[i >> 3] = static_cast<std::uint8_t>(bytes[i >> 3] & ~m);
}

struct Aircraft {
  std::uint32_t icao = 0;
  std::uint32_t search_icao = 0;  // == icao, or the control address
  int ca17 = 5, ca11 = 5;
  std::bitset<80> iids;  // DF11 interrogator codes accepted (seen twice in pass 1; else 0)
  std::vector<std::pair<double, double>> est;     // (sample pos, freq Hz), sorted
  std::vector<std::pair<double, double>> windows;  // sample ranges to search
  std::vector<std::pair<double, int>> alts;        // (sample pos, ft) from pass-1 DF17
  double freq_at(double pos) const {
    // Median of the 9 estimates nearest in time.
    const auto it = std::lower_bound(est.begin(), est.end(), pos,
                                     [](const std::pair<double, double>& e, double v) { return e.first < v; });
    std::ptrdiff_t lo = it - est.begin(), hi = lo;
    const auto n = static_cast<std::ptrdiff_t>(est.size());
    std::vector<double> v;
    while (static_cast<int>(v.size()) < 9 && (lo > 0 || hi < n)) {
      if (hi >= n || (lo > 0 && pos - est[static_cast<std::size_t>(lo - 1)].first <
                                    est[static_cast<std::size_t>(hi)].first - pos)) {
        v.push_back(est[static_cast<std::size_t>(--lo)].second);
      } else {
        v.push_back(est[static_cast<std::size_t>(hi++)].second);
      }
    }
    std::nth_element(v.begin(), v.begin() + static_cast<std::ptrdiff_t>(v.size() / 2), v.end());
    return v[v.size() / 2];
  }
};

struct Found {
  DemodFrame f;
  std::uint32_t icao = 0;
  int level = 0;
  double t_stat = 0.0, rho2 = 0.0, min_rel = 0.0;
};

struct Input {
  std::vector<std::uint8_t> raw;
  SampleFormat fmt = SampleFormat::kCs16;
  std::size_t bps = 4;
  std::size_t n = 0;  // complex samples
  double fs = 2.4e6;
};

std::vector<DemodFrame> run_pass1(const Input& in, double* secs) {
  const auto t0 = std::chrono::steady_clock::now();
  adsb::demod::DemodConfig cfg;
  cfg.sample_rate_hz = in.fs;
  adsb::demod::Demodulator demod(cfg);
  std::vector<DemodFrame> out;
  for (std::size_t i = 0; i < in.n; i += cfg.block_samples) {
    const std::size_t m = std::min(cfg.block_samples, in.n - i);
    for (const auto& f : demod.feed(in.raw.data() + i * in.bps, m, in.fmt)) out.push_back(f);
  }
  for (const auto& f : demod.flush()) out.push_back(f);
  *secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
  return out;
}

// Complex samples [k0, k0 + m) as doubles; outside the input = 0.
void complex_at(const Input& in, std::int64_t k0, std::size_t m, std::vector<float>& tmp, std::vector<cf>& out) {
  out.assign(m, cf{});
  const std::int64_t lo = std::max<std::int64_t>(k0, 0);
  const std::int64_t hi = std::min<std::int64_t>(k0 + static_cast<std::int64_t>(m), static_cast<std::int64_t>(in.n));
  if (hi <= lo) return;
  const auto cnt = static_cast<std::size_t>(hi - lo);
  tmp.resize(2 * cnt);
  adsb::demod::to_complex(in.raw.data() + static_cast<std::size_t>(lo) * in.bps, cnt, in.fmt, tmp.data());
  for (std::size_t i = 0; i < cnt; ++i) {
    out[static_cast<std::size_t>(lo - k0) + i] = cf(static_cast<double>(tmp[2 * i]), static_cast<double>(tmp[2 * i + 1]));
  }
}

// Noise power (complex, E|z|^2): lower quartile of 64-sample window means.
double noise_power(const std::vector<cf>& y, std::size_t from, std::size_t to) {
  std::vector<double> means;
  for (std::size_t i = from; i + 64 <= to; i += 64) {
    double s = 0.0;
    for (std::size_t k = i; k < i + 64; ++k) s += std::norm(y[k]);
    means.push_back(s / 64.0);
  }
  if (means.empty()) return 1e-12;
  const std::size_t q = means.size() / 4;
  std::nth_element(means.begin(), means.begin() + static_cast<std::ptrdiff_t>(q), means.end());
  return std::max(means[q], 1e-20);
}

struct Tap {
  int j;
  float w;
};

struct SearchOptions {
  double t_min = 20.0, rho_min = 0.5;
  double pre_ratio = 1.3, pre_quiet = 1.3;
  int phases = 2, chase_pool = 6;
  bool df11 = true;
};

// Integral of the piecewise-constant magnitude (sample i covers [i - 0.5, i + 0.5))
// over [a, b), from prefix sums F (F[i] = sum of m[k], k < i).
double integ(const std::vector<double>& F, const std::vector<double>& m, double a, double b) {
  auto g = [&](double x) {
    const auto i = static_cast<std::size_t>(std::floor(x + 0.5));
    return F[i] + (x + 0.5 - static_cast<double>(i)) * m[i];
  };
  return g(b) - g(a);
}

class Searcher {
 public:
  Searcher(const Input& in, const SearchOptions& o, const std::vector<Aircraft>& list,
           const std::vector<double>& pass1_starts)
      : in_(in), spu_(in.fs / 1e6), o_(o), list_(list), p1_(pass1_starts) {
    for (const auto& ac : list_) {
      PerAircraft p;
      header(17, ac.ca17, ac.search_icao, p.h17);
      header(11, ac.ca11, ac.search_icao, p.h11);
      per_.push_back(p);
    }
  }

  // Candidates starting in [from, to) (absolute samples).
  void run(std::int64_t from, std::int64_t to, std::vector<Found>& out, std::uint64_t& candidates,
           std::uint64_t& tries) {
    const std::size_t tail = static_cast<std::size_t>(std::ceil(125.0 * spu_)) + 16;
    std::vector<cf> y;
    std::vector<double> m, F;
    std::vector<float> score;
    std::vector<std::uint8_t> phase_of;
    std::vector<std::size_t> active;
    for (std::int64_t n0 = from; n0 < to; n0 += static_cast<std::int64_t>(kBlock)) {
      const auto B = static_cast<std::size_t>(std::min<std::int64_t>(static_cast<std::int64_t>(kBlock), to - n0));
      const double mid = static_cast<double>(n0) + static_cast<double>(B) / 2;
      active.clear();
      for (std::size_t a = 0; a < list_.size(); ++a) {
        for (const auto& [w0, w1] : list_[a].windows) {
          if (w0 < static_cast<double>(n0) + static_cast<double>(B) && w1 > static_cast<double>(n0)) {
            active.push_back(a);
            break;
          }
        }
      }
      if (active.empty()) continue;
      for (std::size_t a : active) set_rotations(per_[a], list_[a].freq_at(mid));
      // Samples k = n0 + kJ0 + i.
      complex_at(in_, n0 + kJ0, B + tail, tmp_, y);
      m.resize(y.size());
      F.assign(y.size() + 1, 0.0);
      for (std::size_t i = 0; i < y.size(); ++i) {
        m[i] = std::abs(y[i]);
        F[i + 1] = F[i] + m[i];
      }
      const double sigma2 = noise_power(y, 0, y.size());
      double mu = 0.0;  // noise mean magnitude: lower quartile of window means
      {
        std::vector<double> means;
        for (std::size_t i = 0; i + 64 <= y.size(); i += 64) means.push_back((F[i + 64] - F[i]) / 64.0);
        const std::size_t q = means.size() / 4;
        std::nth_element(means.begin(), means.begin() + static_cast<std::ptrdiff_t>(q), means.end());
        mu = std::max(means[q], 1e-12);
      }
      // Magnitude prefilter (shared by every aircraft): mean pulse level of the
      // preamble vs the noise floor and vs the preamble's quiet parts.
      score.assign(B, 0.0f);
      phase_of.assign(B, 0);
      const double pulse_len = 2.0 * spu_, quiet_len = 4.0 * spu_;
      for (std::size_t n = 0; n < B; ++n) {
        for (int p = 0; p < o_.phases; ++p) {
          const double s = static_cast<double>(n) + static_cast<double>(p) / o_.phases - static_cast<double>(kJ0);
          double pul = 0.0;
          for (int q = 0; q < 4; ++q) {
            double u0, u1;
            preamble_us(q, u0, u1);
            pul += integ(F, m, s + u0 * spu_, s + u1 * spu_);
          }
          pul /= pulse_len;
          if (pul < o_.pre_ratio * mu) continue;
          const double qu = (integ(F, m, s + 1.75 * spu_, s + 3.25 * spu_) +
                             integ(F, m, s + 5.25 * spu_, s + 7.75 * spu_)) / quiet_len;
          if (pul < o_.pre_quiet * qu) continue;
          if (static_cast<float>(pul) > score[n]) {
            score[n] = static_cast<float>(pul);
            phase_of[n] = static_cast<std::uint8_t>(p);
          }
        }
      }
      for (std::size_t n = 0; n < B; ++n) {
        if (score[n] <= 0.0f) continue;
        bool peak = true;
        for (std::size_t k = (n >= 3 ? n - 3 : 0); k < std::min(B, n + 4); ++k) {
          if ((k < n && score[k] >= score[n]) || (k > n && score[k] > score[n])) {
            peak = false;
            break;
          }
        }
        if (!peak) continue;
        const double s = static_cast<double>(n) + static_cast<double>(phase_of[n]) / o_.phases;
        const double abs_s = static_cast<double>(n0) + s;
        {
          // A frame pass 1 already decoded starts here.
          const auto it = std::lower_bound(p1_.begin(), p1_.end(), abs_s - 3.0);
          if (it != p1_.end() && *it <= abs_s + 3.0) continue;
        }
        ++candidates;
        half_sums(y, s);
        for (std::size_t a : active) {
          bool inside = false;
          for (const auto& [w0, w1] : list_[a].windows) inside = inside || (abs_s >= w0 && abs_s < w1);
          if (!inside) continue;
          const PerAircraft& pa = per_[a];
          for (int fmt = 0; fmt < (o_.df11 ? 2 : 1); ++fmt) {
            const std::uint8_t* h = fmt == 0 ? pa.h17 : pa.h11;
            cf c{};
            double w2 = 0.0, e2 = 0.0;
            for (int q = 0; q < 4; ++q) {
              c += hp_[q] * pa.rot_p[q];
              w2 += wp_[q];
              e2 += ep_[q];
            }
            for (int i = 0; i < 32; ++i) {
              const int half = bit_of(h, i) ? 0 : 1;
              c += hb_[half][i] * pa.rot_b[half][i];
              w2 += wb_[half][i];
              e2 += eb_[half][i];
            }
            const double t_stat = std::norm(c) / (sigma2 * w2);
            if (t_stat < o_.t_min || std::norm(c) < o_.rho_min * w2 * e2) continue;
            ++tries;
            // Local buffer mixed down by the aircraft's carrier, then decode.
            const double f = list_[a].freq_at(abs_s);
            const auto kbase = static_cast<std::int64_t>(std::floor(abs_s)) - 8;
            complex_at(in_, kbase, tail + 16, tmp_, yl_);
            const cf rot = std::polar(1.0, -2.0 * kPi * f / in_.fs);
            cf ph(1.0, 0.0);
            for (auto& v : yl_) {
              v *= ph;
              ph *= rot;
            }
            const std::int64_t n0l = kbase - kJ0;
            decode(list_[a], fmt == 0 ? 17 : 11, h, yl_, n0l, abs_s - static_cast<double>(n0l), sigma2, out);
          }
        }
      }
    }
  }

  static void header(int df, int ca, std::uint32_t icao, std::uint8_t* h) {
    h[0] = static_cast<std::uint8_t>((df << 3) | (ca & 7));
    h[1] = static_cast<std::uint8_t>(icao >> 16);
    h[2] = static_cast<std::uint8_t>(icao >> 8);
    h[3] = static_cast<std::uint8_t>(icao);
  }

 private:
  static constexpr std::int64_t kJ0 = -8;
  static constexpr std::size_t kBlock = 65536;

  struct PerAircraft {
    std::uint8_t h17[4], h11[4];
    cf rot_p[4];
    cf rot_b[2][32];
  };

  const Input& in_;
  double spu_;
  SearchOptions o_;
  const std::vector<Aircraft>& list_;
  const std::vector<double>& p1_;  // sorted pass-1 frame starts
  std::vector<PerAircraft> per_;
  std::vector<float> tmp_;
  std::vector<cf> yl_;
  // Unmixed interval sums at the current candidate: preamble pulses, bit halves.
  cf hp_[4], hb_[2][32];
  double wp_[4], ep_[4], wb_[2][32], eb_[2][32];

  // e^{-j 2 pi f t} at each interval's centre (t from the start): the intervals
  // are 0.5 us long, so treating the carrier as constant inside one loses
  // under 2% at 200 kHz.
  void set_rotations(PerAircraft& p, double f) const {
    for (int q = 0; q < 4; ++q) {
      double u0, u1;
      preamble_us(q, u0, u1);
      p.rot_p[q] = std::polar(1.0, -2.0 * kPi * f * 0.5 * (u0 + u1) * 1e-6);
    }
    for (int i = 0; i < 32; ++i) {
      for (int h = 0; h < 2; ++h) {
        double u0, u1;
        half_us(i, h, u0, u1);
        p.rot_b[h][i] = std::polar(1.0, -2.0 * kPi * f * 0.5 * (u0 + u1) * 1e-6);
      }
    }
  }

  void half_sums(const std::vector<cf>& y, double s) {
    for (int q = 0; q < 4; ++q) {
      double u0, u1;
      preamble_us(q, u0, u1);
      wp_[q] = ep_[q] = 0.0;
      hp_[q] = interval_sum(y, s, u0, u1, &wp_[q], &ep_[q]);
    }
    for (int i = 0; i < 32; ++i) {
      for (int h = 0; h < 2; ++h) {
        double u0, u1;
        half_us(i, h, u0, u1);
        wb_[h][i] = eb_[h][i] = 0.0;
        hb_[h][i] = interval_sum(y, s, u0, u1, &wb_[h][i], &eb_[h][i]);
      }
    }
  }

  // Sum of w_k y_k over [s + u0 spu, s + u1 spu) (s relative to buffer index of k = n0 + kJ0 at 0 ... see below),
  // and of w_k^2 |y_k|^2 / w_k^2 for rho. `s` is the start in block coordinates (n), y index = k - (n0 + kJ0).
  cf interval_sum(const std::vector<cf>& y, double s, double u0, double u1, double* w2 = nullptr,
                  double* e2 = nullptr) const {
    const double a = s + u0 * spu_ - static_cast<double>(kJ0), b = s + u1 * spu_ - static_cast<double>(kJ0);
    cf acc{};
    const auto lo = static_cast<std::ptrdiff_t>(std::floor(a - 0.5));
    const auto hi = static_cast<std::ptrdiff_t>(std::ceil(b + 0.5));
    for (std::ptrdiff_t k = std::max<std::ptrdiff_t>(lo, 0); k <= hi && k < static_cast<std::ptrdiff_t>(y.size());
         ++k) {
      const double kd = static_cast<double>(k);
      const double w = overlap(kd - 0.5, kd + 0.5, a, b);
      if (w <= 0) continue;
      acc += w * y[static_cast<std::size_t>(k)];
      if (w2) *w2 += w * w;
      if (e2) *e2 += std::norm(y[static_cast<std::size_t>(k)]);
    }
    return acc;
  }

  // Coherent sum over preamble + the given bits (bit values from `bytes`), with a
  // linear phase ramp exp(-j 2 pi df t) applied (df relative to the mixing).
  cf pattern_sum(const std::vector<cf>& y, double s, const std::uint8_t* bytes, int nbits, double* w2 = nullptr,
                 double* e2 = nullptr) const {
    cf acc{};
    for (int q = 0; q < 4; ++q) {
      double u0, u1;
      preamble_us(q, u0, u1);
      acc += interval_sum(y, s, u0, u1, w2, e2);
    }
    for (int i = 0; i < nbits; ++i) {
      double u0, u1;
      half_us(i, bit_of(bytes, i) ? 0 : 1, u0, u1);
      acc += interval_sum(y, s, u0, u1, w2, e2);
    }
    return acc;
  }

  void decide(const std::vector<cf>& y, double s, cf phase, double dphi_per_us, int nbits, std::uint8_t* bytes,
              double* rel) const {
    for (int i = 0; i < nbits; ++i) {
      double a0, a1, b0, b1;
      half_us(i, 0, a0, a1);
      half_us(i, 1, b0, b1);
      const cf d = interval_sum(y, s, a0, a1) - interval_sum(y, s, b0, b1);
      const cf rot = std::conj(phase) * std::polar(1.0, -dphi_per_us * (a1 - 4.0));
      const double v = (d * rot).real();
      set_bit(bytes, i, v > 0 ? 1 : 0);
      rel[i] = std::fabs(v);
    }
  }

  static bool passes(const std::uint8_t* b, int df, std::uint32_t icao, const std::bitset<80>& iids) {
    if ((b[0] >> 3) != df) return false;
    const std::uint32_t addr = (std::uint32_t{b[1]} << 16) | (std::uint32_t{b[2]} << 8) | b[3];
    if (addr != icao) return false;
    const std::uint32_t syn = adsb::modes::crc24_syndrome(b, df == 17 ? 14 : 7);
    return df == 17 ? syn == 0 : (syn < 80 && iids[syn]);
  }

  bool chase(std::uint8_t* b, const double* rel, int nbits, int first, int df, std::uint32_t icao,
             const std::bitset<80>& iids) const {
    std::vector<int> idx;
    for (int i = first; i < nbits; ++i) idx.push_back(i);
    const auto pool = static_cast<std::size_t>(std::min<int>(o_.chase_pool, static_cast<int>(idx.size())));
    std::partial_sort(idx.begin(), idx.begin() + static_cast<std::ptrdiff_t>(pool), idx.end(),
                      [&](int x, int z) { return rel[x] < rel[z]; });
    for (std::size_t i = 0; i < pool; ++i) {
      set_bit(b, idx[i], !bit_of(b, idx[i]));
      if (passes(b, df, icao, iids)) return true;
      for (std::size_t k = i + 1; k < pool; ++k) {
        set_bit(b, idx[k], !bit_of(b, idx[k]));
        if (passes(b, df, icao, iids)) return true;
        set_bit(b, idx[k], !bit_of(b, idx[k]));
      }
      set_bit(b, idx[i], !bit_of(b, idx[i]));
    }
    return false;
  }

  void decode(const Aircraft& ac, int df, const std::uint8_t* hdr, const std::vector<cf>& y, std::int64_t n0,
              double s0, double sigma2, std::vector<Found>& out) const {
    const int nbits = df == 17 ? 112 : 56;
    // Refine the start on the header template.
    double best = -1, s = s0;
    for (int k = -10; k <= 10; ++k) {
      const double t = s0 + 0.05 * k;
      const double v = std::abs(pattern_sum(y, t, hdr, 32));
      if (v > best) {
        best = v;
        s = t;
      }
    }
    double w2 = 0, e2 = 0;
    const cf c = pattern_sum(y, s, hdr, 32, &w2, &e2);
    const double t_stat = std::norm(c) / (sigma2 * w2);
    const double rho2 = std::norm(c) / (w2 * e2);
    if (rho2 < o_.rho_min || t_stat < o_.t_min) return;
    cf phase = c / std::abs(c);
    std::uint8_t bytes[14] = {};
    double rel[112];
    double dphi = 0.0;  // rad per us
    decide(y, s, phase, dphi, nbits, bytes, rel);
    // Decision-directed refit: phase from all pulses, frequency from the two halves.
    {
      std::uint8_t ref[14];
      std::memcpy(ref, bytes, 14);
      std::memcpy(ref, hdr, 4);
      cf first{}, second{};
      for (int i = 0; i < nbits; ++i) {
        double u0, u1;
        half_us(i, bit_of(ref, i) ? 0 : 1, u0, u1);
        (i < nbits / 2 ? first : second) += interval_sum(y, s, u0, u1);
      }
      for (int q = 0; q < 4; ++q) {
        double u0, u1;
        preamble_us(q, u0, u1);
        first += interval_sum(y, s, u0, u1);
      }
      const double dt_us = static_cast<double>(nbits) / 2.0;
      dphi = std::arg(second * std::conj(first)) / dt_us;
      // Limit to +-2 kHz around the aircraft's carrier.
      dphi = std::clamp(dphi, -2.0 * kPi * 2e3 * 1e-6, 2.0 * kPi * 2e3 * 1e-6);
      // Phase at 4 us (reference of decide()).
      cf tot{};
      for (int i = 0; i < nbits; ++i) {
        double u0, u1;
        half_us(i, bit_of(ref, i) ? 0 : 1, u0, u1);
        tot += interval_sum(y, s, u0, u1) * std::polar(1.0, -dphi * (u1 - 4.0));
      }
      for (int q = 0; q < 4; ++q) {
        double u0, u1;
        preamble_us(q, u0, u1);
        tot += interval_sum(y, s, u0, u1) * std::polar(1.0, -dphi * (u1 - 4.0));
      }
      if (std::abs(tot) > 0) phase = tot / std::abs(tot);
      decide(y, s, phase, dphi, nbits, bytes, rel);
    }
    int level = -1;
    std::uint8_t b[14];
    std::memcpy(b, bytes, 14);
    if (passes(b, df, ac.search_icao, ac.iids)) level = 0;
    else if (o_.chase_pool > 0 && chase(b, rel, nbits, 0, df, ac.search_icao, ac.iids)) level = 1;
    if (level < 0) {
      std::memcpy(b, bytes, 14);
      std::memcpy(b, hdr, 4);
      if (passes(b, df, ac.search_icao, ac.iids)) level = 2;
      else if (o_.chase_pool > 0 && chase(b, rel, nbits, 32, df, ac.search_icao, ac.iids)) level = 3;
    }
    if (level < 0) return;
    Found r;
    std::memcpy(r.f.bytes, b, 14);
    r.f.len = static_cast<std::uint8_t>(nbits / 8);
    r.f.df = static_cast<std::uint8_t>(df);
    r.f.icao = ac.search_icao;
    r.f.sample_pos = static_cast<double>(n0) + s;
    const double amp = std::abs(c) / w2;
    r.f.signal = static_cast<float>(amp);
    r.f.noise = static_cast<float>(std::sqrt(sigma2) * 0.886);
    r.f.snr_db = static_cast<float>(10.0 * std::log10(amp * amp / sigma2));
    r.icao = ac.icao;
    r.level = level;
    r.t_stat = t_stat;
    r.rho2 = rho2;
    double mr = 1e300;
    for (int i = 0; i < nbits; ++i) mr = std::min(mr, rel[i]);
    r.min_rel = mr / (amp > 0 ? amp : 1.0);
    out.push_back(r);
  }
};

std::uint64_t key_of(const std::uint8_t* b, int len) {
  std::uint64_t h = 1469598103934665603ull;
  for (int i = 0; i < len; ++i) h = (h ^ b[i]) * 1099511628211ull;
  return h;
}

int df17_altitude(const std::uint8_t* b, bool& ok) {
  ok = false;
  if ((b[0] >> 3) != 17) return 0;
  const int tc = b[4] >> 3;
  if (tc < 9 || tc > 18) return 0;
  const auto ac12 = static_cast<std::uint16_t>((b[5] << 4) | (b[6] >> 4));
  const auto a = adsb::modes::decode_ac12(ac12);
  if (!a) return 0;
  ok = true;
  return *a;
}

bool write_beast(const char* path, std::vector<DemodFrame> frames, double fs) {
  std::sort(frames.begin(), frames.end(),
            [](const DemodFrame& a, const DemodFrame& b) { return a.sample_pos < b.sample_pos; });
  FILE* o = std::fopen(path, "wb");
  if (!o) return false;
  std::vector<std::uint8_t> buf;
  for (const auto& f : frames) adsb::demod::to_beast(f, fs, buf);
  const bool ok = std::fwrite(buf.data(), 1, buf.size(), o) == buf.size();
  return std::fclose(o) == 0 && ok;
}

}  // namespace

int main(int argc, char** argv) {
  std::string input, out_path, pass1_path, add_path, fmt_s, levels_prefix;
  double rate = 2.4e6, seconds = 0, margin_s = 5, plant_snr = 0;
  int accept_level = 0, min_frames = 3, plant_n = 0;
  std::uint64_t plant_seed = 1;
  bool control = false, plant_search = false;
  SearchOptions so;
  unsigned threads = std::max(1u, std::thread::hardware_concurrency());
  for (int i = 1; i < argc; ++i) {
    const std::string a = argv[i];
    auto val = [&]() -> const char* {
      if (i + 1 >= argc) {
        std::fprintf(stderr, "adsb-coherent: %s needs a value\n", a.c_str());
        std::exit(2);
      }
      return argv[++i];
    };
    auto num = [&](double& d) {
      const char* v = val();
      if (!parse_double(v, d)) {
        std::fprintf(stderr, "adsb-coherent: bad value for %s: %s\n", a.c_str(), v);
        std::exit(2);
      }
    };
    auto inum = [&](int& d) {
      double x;
      num(x);
      d = static_cast<int>(x);
    };
    if (a == "--format") fmt_s = val();
    else if (a == "--rate") num(rate);
    else if (a == "--seconds") num(seconds);
    else if (a == "--out") out_path = val();
    else if (a == "--pass1-out") pass1_path = val();
    else if (a == "--out-levels") levels_prefix = val();
    else if (a == "--additions") add_path = val();
    else if (a == "--accept-level") inum(accept_level);
    else if (a == "--min-frames") inum(min_frames);
    else if (a == "--margin") num(margin_s);
    else if (a == "--phases") inum(so.phases);
    else if (a == "--pre-ratio") num(so.pre_ratio);
    else if (a == "--pre-quiet") num(so.pre_quiet);
    else if (a == "--t-min") num(so.t_min);
    else if (a == "--rho-min") num(so.rho_min);
    else if (a == "--chase-pool") inum(so.chase_pool);
    else if (a == "--no-df11") so.df11 = false;
    else if (a == "--control") control = true;
    else if (a == "--plant") inum(plant_n);
    else if (a == "--plant-snr") num(plant_snr);
    else if (a == "--plant-seed") {
      double x;
      num(x);
      plant_seed = static_cast<std::uint64_t>(x);
    } else if (a == "--plant-search") plant_search = true;
    else if (a == "--threads") {
      int t;
      inum(t);
      threads = static_cast<unsigned>(std::max(1, t));
    } else if (a == "-h" || a == "--help") {
      usage();
      return 0;
    } else if (input.empty() && (a == "-" || a[0] != '-')) input = a;
    else {
      std::fprintf(stderr, "adsb-coherent: unknown option %s\n", a.c_str());
      usage();
      return 2;
    }
  }
  if (input.empty() || so.phases < 1 || so.phases > 8) {
    usage();
    return 2;
  }
  Input in;
  in.fs = rate;
  std::string data_path = input;
  if (input.size() > 11 && (input.ends_with(".sigmf-data") || input.ends_with(".sigmf-meta"))) {
    std::string err;
    if (!adsb::ingest::read_sigmf(input, data_path, in.fmt, in.fs, &err)) {
      std::fprintf(stderr, "adsb-coherent: %s\n", err.c_str());
      return 1;
    }
  } else if (!adsb::demod::parse_format(fmt_s, in.fmt)) {
    std::fprintf(stderr, "adsb-coherent: --format needed for raw input\n");
    return 2;
  }
  in.bps = adsb::demod::bytes_per_sample(in.fmt);
  {
    FILE* f = data_path == "-" ? stdin : std::fopen(data_path.c_str(), "rb");
    if (!f) {
      std::fprintf(stderr, "adsb-coherent: cannot open %s\n", data_path.c_str());
      return 1;
    }
    const std::size_t limit =
        seconds > 0 ? static_cast<std::size_t>(seconds * in.fs) * in.bps : static_cast<std::size_t>(-1);
    std::vector<std::uint8_t> chunk(1 << 22);
    while (in.raw.size() < limit) {
      const std::size_t want = std::min(chunk.size(), limit - in.raw.size());
      const std::size_t got = std::fread(chunk.data(), 1, want, f);
      if (got == 0) break;
      in.raw.insert(in.raw.end(), chunk.begin(), chunk.begin() + static_cast<std::ptrdiff_t>(got));
    }
    if (f != stdin) std::fclose(f);
    in.n = in.raw.size() / in.bps;
  }
  std::fprintf(stderr, "input: %zu samples (%.1f s)\n", in.n, static_cast<double>(in.n) / in.fs);

  double p1s = 0;
  std::vector<DemodFrame> pass1 = run_pass1(in, &p1s);
  std::fprintf(stderr, "pass 1: %zu frames in %.1f s\n", pass1.size(), p1s);

  // Aircraft model from pass 1.
  adsb::demod::CarrierConfig ccfg;
  ccfg.sample_rate_hz = in.fs;
  adsb::demod::CarrierEstimator est(ccfg);
  std::map<std::uint32_t, Aircraft> acs;
  std::set<std::uint32_t> seen;
  {
    std::vector<float> tmp, iq;
    std::map<std::uint32_t, std::map<int, int>> ca17, ca11, iid;
    const auto span = static_cast<std::size_t>(130.0 * in.fs / 1e6) + 16;
    for (const auto& f : pass1) {
      if (f.len < 7) continue;
      seen.insert(f.icao);
      if (f.df != 17 && f.df != 11) continue;
      if (f.corrected_bit >= 0 || f.flipped_bits[0] >= 0 || f.position_repaired) continue;
      const std::uint32_t icao = (std::uint32_t{f.bytes[1]} << 16) | (std::uint32_t{f.bytes[2]} << 8) | f.bytes[3];
      if (f.df == 11 && adsb::modes::crc24_syndrome(f.bytes, 7) != 0 &&
          adsb::modes::crc24_syndrome(f.bytes, 7) >= 80)
        continue;
      (f.df == 17 ? ca17 : ca11)[icao][f.bytes[0] & 7]++;
      if (f.df == 11) iid[icao][static_cast<int>(adsb::modes::crc24_syndrome(f.bytes, 7))]++;
      const auto base = static_cast<std::int64_t>(f.sample_pos) - 8;
      const std::int64_t lo = std::max<std::int64_t>(base, 0);
      const std::size_t cnt = std::min<std::size_t>(span, in.n - static_cast<std::size_t>(lo));
      iq.resize(2 * cnt);
      adsb::demod::to_complex(in.raw.data() + static_cast<std::size_t>(lo) * in.bps, cnt, in.fmt, iq.data());
      const auto e = est.estimate(iq.data(), lo, cnt, f);
      auto& ac = acs[icao];
      ac.icao = icao;
      if (e.ok && e.coherence > 0.6) ac.est.emplace_back(f.sample_pos, e.freq_hz);
    }
    for (auto& [icao, ac] : acs) {
      auto mode = [](const std::map<int, int>& m, int def) {
        int best = def, bc = -1;
        for (const auto& [k, c] : m) {
          if (c > bc) {
            bc = c;
            best = k;
          }
        }
        return best;
      };
      ac.ca17 = mode(ca17[icao], 5);
      ac.ca11 = ca11[icao].empty() ? ac.ca17 : mode(ca11[icao], 5);
      std::sort(ac.est.begin(), ac.est.end());
      for (const auto& [code, c] : iid[icao]) {
        if (c >= 2) ac.iids.set(static_cast<std::size_t>(code));
      }
      if (ac.iids.none()) ac.iids.set(0);
    }
    // Sightings (any format with this address) -> search windows; altitudes.
    std::map<std::uint32_t, std::vector<double>> sight;
    for (const auto& f : pass1) {
      if (f.len < 7) continue;
      sight[f.icao].push_back(f.sample_pos);
      bool ok = false;
      const int alt = df17_altitude(f.bytes, ok);
      if (ok && acs.count(f.icao)) acs[f.icao].alts.emplace_back(f.sample_pos, alt);
    }
    const double margin = margin_s * in.fs;
    for (auto& [icao, ac] : acs) {
      auto& v = sight[icao];
      std::sort(v.begin(), v.end());
      for (double p : v) {
        if (!ac.windows.empty() && p - margin <= ac.windows.back().second) {
          ac.windows.back().second = p + margin;
        } else {
          ac.windows.emplace_back(p - margin, p + margin);
        }
      }
    }
  }
  std::vector<Aircraft> list;
  for (auto& [icao, ac] : acs) {
    if (static_cast<int>(ac.est.size()) >= min_frames) list.push_back(ac);
  }
  std::fprintf(stderr, "aircraft: %zu with clean DF17/DF11, %zu with >= %d carrier estimates\n", acs.size(),
               list.size(), min_frames);
  if (control) {
    for (auto& ac : list) {
      std::uint32_t c = ac.icao ^ 0x5A5A5Au;
      while (seen.count(c) || acs.count(c)) c = (c * 2654435761u + 1u) & 0xFFFFFFu;
      ac.search_icao = c;
    }
  } else {
    for (auto& ac : list) ac.search_icao = ac.icao;
  }

  // Planting.
  struct Planted {
    std::uint8_t b[14];
    double pos;
    std::uint32_t icao;
  };
  std::vector<Planted> planted;
  if (plant_n > 0) {
    if (in.fmt != SampleFormat::kCs16 && in.fmt != SampleFormat::kSc16q11) {
      std::fprintf(stderr, "adsb-coherent: --plant needs cs16 or sc16q11 input\n");
      return 2;
    }
    if (list.empty()) return 1;
    const double scale = in.fmt == SampleFormat::kSc16q11 ? 2048.0 : 32768.0;
    adsb::Rng rng(plant_seed);
    std::vector<double> pos1;
    for (const auto& f : pass1) pos1.push_back(f.sample_pos);
    std::sort(pos1.begin(), pos1.end());
    const double guard = 300.0 * in.fs / 1e6;
    const double flen = 120.0 * in.fs / 1e6;
    std::vector<float> tmp;
    std::vector<cf> y;
    int tries = 0;
    while (static_cast<int>(planted.size()) < plant_n && tries++ < plant_n * 1000) {
      const double p = 1000.0 + rng.uniform() * (static_cast<double>(in.n) - 2000.0 - flen);
      const auto it = std::lower_bound(pos1.begin(), pos1.end(), p - guard - flen);
      if (it != pos1.end() && *it < p + flen + guard) continue;
      bool clash = false;
      for (const auto& q : planted) clash = clash || std::fabs(q.pos - p) < 2 * guard;
      if (clash) continue;
      const Aircraft& ac = list[planted.size() % list.size()];
      Planted pl;
      pl.pos = p;
      pl.icao = ac.icao;
      Searcher::header(17, ac.ca17, ac.icao, pl.b);
      for (int k = 4; k < 11; ++k) pl.b[k] = static_cast<std::uint8_t>(rng.next() & 0xFF);
      const std::uint32_t crc = adsb::modes::crc24(pl.b, 11);
      pl.b[11] = static_cast<std::uint8_t>(crc >> 16);
      pl.b[12] = static_cast<std::uint8_t>(crc >> 8);
      pl.b[13] = static_cast<std::uint8_t>(crc);
      // Noise power around it.
      const auto k0 = static_cast<std::int64_t>(p) - 2048;
      complex_at(in, k0, 4096 + 512, tmp, y);
      const double sigma2 = noise_power(y, 0, y.size());
      const double amp = std::sqrt(sigma2 * std::pow(10.0, plant_snr / 10.0));
      const double f = ac.freq_at(p);
      const double phi = 2 * kPi * rng.uniform();
      const double spu = in.fs / 1e6;
      auto add = [&](double u0, double u1) {
        const double a = p + u0 * spu, b = p + u1 * spu;
        for (auto k = static_cast<std::int64_t>(std::floor(a - 0.5)); k <= static_cast<std::int64_t>(std::ceil(b + 0.5));
             ++k) {
          const double kd = static_cast<double>(k);
          const double w = overlap(kd - 0.5, kd + 0.5, a, b);
          if (w <= 0 || k < 0 || k >= static_cast<std::int64_t>(in.n)) continue;
          const cf v = amp * w * std::polar(1.0, phi + 2 * kPi * f * (kd - p) / in.fs);
          auto* s = reinterpret_cast<std::int16_t*>(in.raw.data() + static_cast<std::size_t>(k) * 4);
          std::int16_t iv[2];
          std::memcpy(iv, s, 4);
          const double ni = std::clamp(std::round(iv[0] + v.real() * scale), -32768.0, 32767.0);
          const double nq = std::clamp(std::round(iv[1] + v.imag() * scale), -32768.0, 32767.0);
          iv[0] = static_cast<std::int16_t>(ni);
          iv[1] = static_cast<std::int16_t>(nq);
          std::memcpy(s, iv, 4);
        }
      };
      for (int q = 0; q < 4; ++q) {
        double u0, u1;
        preamble_us(q, u0, u1);
        add(u0, u1);
      }
      for (int i = 0; i < 112; ++i) {
        double u0, u1;
        half_us(i, bit_of(pl.b, i) ? 0 : 1, u0, u1);
        add(u0, u1);
      }
      planted.push_back(pl);
    }
    pass1 = run_pass1(in, &p1s);
    std::fprintf(stderr, "planted %zu DF17 at %.1f dB per-sample SNR; pass 1 rerun: %zu frames\n", planted.size(),
                 plant_snr, pass1.size());
    if (plant_search) {
      for (auto& ac : list) ac.windows.clear();
      std::map<std::uint32_t, std::size_t> idx;
      for (std::size_t i = 0; i < list.size(); ++i) idx[list[i].icao] = i;
      for (const auto& pl : planted) {
        list[idx[pl.icao]].windows.emplace_back(pl.pos - 1000.0 * in.fs / 1e6, pl.pos + 1000.0 * in.fs / 1e6);
      }
      for (auto& ac : list) std::sort(ac.windows.begin(), ac.windows.end());
    }
  }

  // Pass 2.
  const auto t2 = std::chrono::steady_clock::now();
  std::vector<double> p1starts;
  for (const auto& f : pass1) p1starts.push_back(f.sample_pos);
  std::sort(p1starts.begin(), p1starts.end());
  const std::int64_t chunk = static_cast<std::int64_t>(std::ceil(in.fs));  // 1 s per task
  const std::int64_t ntask = (static_cast<std::int64_t>(in.n) + chunk - 1) / chunk;
  std::vector<std::vector<Found>> found(static_cast<std::size_t>(ntask));
  std::vector<std::uint64_t> cands(found.size()), tries(found.size());
  std::atomic<std::int64_t> next{0};
  std::vector<std::thread> pool;
  for (unsigned t = 0; t < threads; ++t) {
    pool.emplace_back([&]() {
      Searcher s(in, so, list, p1starts);
      for (;;) {
        const std::int64_t i = next.fetch_add(1);
        if (i >= ntask) break;
        const auto iu = static_cast<std::size_t>(i);
        s.run(i * chunk, std::min<std::int64_t>((i + 1) * chunk, static_cast<std::int64_t>(in.n)), found[iu],
              cands[iu], tries[iu]);
      }
    });
  }
  for (auto& th : pool) th.join();
  const double p2s = std::chrono::duration<double>(std::chrono::steady_clock::now() - t2).count();
  std::uint64_t ncand = 0, ntries = 0;
  for (auto c : cands) ncand += c;
  for (auto c : tries) ntries += c;

  // Dedup pass-2 frames (same bytes within 200 us: keep the lowest level, then highest T).
  std::vector<Found> all;
  for (auto& v : found) all.insert(all.end(), v.begin(), v.end());
  std::sort(all.begin(), all.end(), [](const Found& a, const Found& b) { return a.f.sample_pos < b.f.sample_pos; });
  const double win = 200.0 * in.fs / 1e6;
  std::vector<Found> uniq;
  {
    std::unordered_map<std::uint64_t, std::size_t> last;  // key -> index in uniq
    for (const auto& r : all) {
      const auto k = key_of(r.f.bytes, r.f.len);
      const auto it = last.find(k);
      if (it != last.end() && r.f.sample_pos - uniq[it->second].f.sample_pos < win) {
        Found& u = uniq[it->second];
        if (r.level < u.level || (r.level == u.level && r.t_stat > u.t_stat)) {
          const double keep = u.f.sample_pos;
          u = r;
          u.f.sample_pos = std::min(keep, r.f.sample_pos);
        }
        continue;
      }
      last[k] = uniq.size();
      uniq.push_back(r);
    }
  }
  std::unordered_map<std::uint64_t, std::vector<double>> p1keys;
  for (const auto& f : pass1) p1keys[key_of(f.bytes, f.len)].push_back(f.sample_pos);
  auto in_pass1 = [&](const DemodFrame& f, double w) {
    const auto it = p1keys.find(key_of(f.bytes, f.len));
    if (it == p1keys.end()) return false;
    for (double p : it->second) {
      if (std::fabs(p - f.sample_pos) < w) return true;
    }
    return false;
  };
  std::vector<Found> adds;
  std::uint64_t dup_of_pass1[4] = {};
  for (const auto& r : uniq) {
    if (in_pass1(r.f, win)) ++dup_of_pass1[r.level];
    else adds.push_back(r);
  }
  std::uint64_t add_by[4][2] = {};
  for (const auto& r : adds) add_by[r.level][r.f.df == 17 ? 0 : 1]++;

  std::fprintf(stderr, "pass 2: %zu aircraft, %llu candidate starts, %llu aircraft tries decoded, %.1f s (%u threads)\n",
               list.size(), static_cast<unsigned long long>(ncand), static_cast<unsigned long long>(ntries), p2s, threads);
  for (int l = 0; l < 4; ++l) {
    static const char* names[4] = {"strict", "strict+chase", "aided", "aided+chase"};
    std::fprintf(stderr, "  level %d %-13s: also in pass 1 %llu, additions DF17 %llu DF11 %llu\n", l, names[l],
                 static_cast<unsigned long long>(dup_of_pass1[l]), static_cast<unsigned long long>(add_by[l][0]),
                 static_cast<unsigned long long>(add_by[l][1]));
  }

  // Altitude check: DF17 airborne-position additions vs the same aircraft's
  // pass-1 DF17 altitudes within 30 s.
  {
    std::map<std::uint32_t, const Aircraft*> by;
    for (const auto& ac : list) by[ac.icao] = &ac;
    int n = 0, within = 0, far = 0;
    for (const auto& r : adds) {
      if (r.level > accept_level) continue;
      bool ok = false;
      const int alt = df17_altitude(r.f.bytes, ok);
      if (!ok || !by.count(r.icao)) continue;
      double bestd = 1e300;
      int ref = 0;
      for (const auto& [p, a] : by[r.icao]->alts) {
        const double d = std::fabs(p - r.f.sample_pos);
        if (d < bestd) {
          bestd = d;
          ref = a;
        }
      }
      if (bestd > 30.0 * in.fs) continue;
      ++n;
      if (std::abs(alt - ref) <= 500) ++within;
      if (std::abs(alt - ref) > 2000) ++far;
    }
    std::fprintf(stderr, "altitude check (level <= %d DF17 additions with a pass-1 altitude within 30 s): %d, within "
                 "500 ft %d, beyond 2000 ft %d\n", accept_level, n, within, far);
  }

  if (!planted.empty()) {
    const double w50 = 50.0 * in.fs / 1e6;
    int got1 = 0, got2[4] = {};
    for (const auto& pl : planted) {
      DemodFrame f;
      std::memcpy(f.bytes, pl.b, 14);
      f.len = 14;
      f.sample_pos = pl.pos;
      const bool p1 = in_pass1(f, w50);
      got1 += p1 ? 1 : 0;
      int lvl = 99;
      for (const auto& r : uniq) {
        if (std::fabs(r.f.sample_pos - pl.pos) < w50 && std::memcmp(r.f.bytes, pl.b, 14) == 0) lvl = std::min(lvl, r.level);
      }
      for (int l = 0; l < 4; ++l) got2[l] += (p1 || lvl <= l) ? 1 : 0;
    }
    std::fprintf(stderr, "planted recovered: pass 1 %d/%zu; pass 1 + pass 2 at level <=0 %d, <=1 %d, <=2 %d, <=3 %d\n",
                 got1, planted.size(), got2[0], got2[1], got2[2], got2[3]);
    std::printf("{\"snr_db\": %.2f, \"planted\": %zu, \"pass1\": %d, \"l0\": %d, \"l1\": %d, \"l2\": %d, \"l3\": %d}\n",
                plant_snr, planted.size(), got1, got2[0], got2[1], got2[2], got2[3]);
  }

  if (!add_path.empty()) {
    FILE* o = std::fopen(add_path.c_str(), "w");
    if (!o) return 1;
    std::fprintf(o, "time_s,df,icao,level,t_stat,rho2,snr_db,min_rel,hex\n");
    for (const auto& r : adds) {
      std::fprintf(o, "%.7f,%d,%06X,%d,%.1f,%.3f,%.1f,%.3f,", r.f.sample_pos / in.fs, r.f.df, r.icao, r.level,
                   r.t_stat, r.rho2, static_cast<double>(r.f.snr_db), r.min_rel);
      for (int i = 0; i < r.f.len; ++i) std::fprintf(o, "%02X", r.f.bytes[i]);
      std::fputc('\n', o);
    }
    std::fclose(o);
  }
  if (!pass1_path.empty() && !write_beast(pass1_path.c_str(), pass1, in.fs)) return 1;
  if (!out_path.empty()) {
    std::vector<DemodFrame> merged = pass1;
    for (const auto& r : adds) {
      if (r.level <= accept_level) merged.push_back(r.f);
    }
    if (!write_beast(out_path.c_str(), merged, in.fs)) return 1;
  }
  if (!levels_prefix.empty()) {
    for (int l = 0; l < 4; ++l) {
      std::vector<DemodFrame> merged = pass1;
      for (const auto& r : adds) {
        if (r.level <= l) merged.push_back(r.f);
      }
      const std::string p = levels_prefix + ".L" + std::to_string(l) + ".beast";
      if (!write_beast(p.c_str(), merged, in.fs)) return 1;
    }
  }
  return 0;
}
