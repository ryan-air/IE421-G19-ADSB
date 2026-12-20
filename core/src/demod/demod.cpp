#include "adsb/demod/demod.hpp"
#include "adsb/demod/bit_posterior.hpp"
#include "adsb/demod/kalman_position_prior.hpp"
#include "adsb/demod/position_prior.hpp"
#include "coherent_step.hpp"

#include <algorithm>
#include <bit>
#include <cmath>
#include <cstring>
#include <limits>
#include <memory>
#include <numbers>

#if defined(__aarch64__) || defined(_M_ARM64)
#include <arm_neon.h>
#elif defined(__SSE2__)
#include <emmintrin.h>
#endif

#include "adsb/modes/crc24.hpp"
#include "adsb/modes/mode_ac.hpp"

namespace adsb::demod {

std::size_t bytes_per_sample(SampleFormat f) noexcept {
  switch (f) {
    case SampleFormat::kCu8:
    case SampleFormat::kCs8: return 2;
    case SampleFormat::kCs16:
    case SampleFormat::kSc16q11: return 4;
    case SampleFormat::kCf32: return 8;
  }
  return 2;
}

const char* format_name(SampleFormat f) noexcept {
  switch (f) {
    case SampleFormat::kCu8: return "cu8";
    case SampleFormat::kCs8: return "cs8";
    case SampleFormat::kCs16: return "cs16";
    case SampleFormat::kSc16q11: return "sc16q11";
    case SampleFormat::kCf32: return "cf32";
  }
  return "?";
}

bool parse_format(const std::string& s, SampleFormat& out) noexcept {
  if (s == "cu8" || s == "uc8") { out = SampleFormat::kCu8; return true; }
  if (s == "cs8" || s == "ci8" || s == "sc8") { out = SampleFormat::kCs8; return true; }
  if (s == "cs16" || s == "ci16_le" || s == "sc16") { out = SampleFormat::kCs16; return true; }
  if (s == "sc16q11" || s == "SC16Q11") { out = SampleFormat::kSc16q11; return true; }
  if (s == "cf32" || s == "cf32_le" || s == "fc32") { out = SampleFormat::kCf32; return true; }
  return false;
}

const char* magnitude_name(Magnitude m) noexcept {
  switch (m) {
    case Magnitude::kExact: return "exact";
    case Magnitude::kLut: return "lut";
    case Magnitude::kAlphaMaxBetaMin: return "ambm";
  }
  return "?";
}

namespace {

// 64K-entry table for cu8: index = I byte << 8 | Q byte, value =
// magnitude * 65535 / sqrt(2) (the largest magnitude, both at 127.5, is
// sqrt(2) relative to full scale).
const std::uint16_t* cu8_table() {
  static const std::vector<std::uint16_t> table = [] {
    std::vector<std::uint16_t> t(65536);
    for (int i = 0; i < 256; ++i) {
      for (int q = 0; q < 256; ++q) {
        const double fi = (i - 127.5) / 127.5;
        const double fq = (q - 127.5) / 127.5;
        const double m = std::sqrt(fi * fi + fq * fq) / std::sqrt(2.0);
        t[static_cast<std::size_t>(i << 8 | q)] = static_cast<std::uint16_t>(std::lround(m * 65535.0));
      }
    }
    return t;
  }();
  return table.data();
}

inline float ambm(float i, float q) noexcept {
  const float a = std::fabs(i);
  const float b = std::fabs(q);
  const float mx = a > b ? a : b;
  const float mn = a > b ? b : a;
  // The equiripple pair: error between -3.96% (on an axis) and +3.96% (at
  // min/max = 0.414), so the mean level is unbiased.
  return 0.96043387f * mx + 0.39782473f * mn;
}

template <typename T, typename Conv>
void mag_loop(const std::uint8_t* data, std::size_t n, float scale, Magnitude m, Conv conv, float* out) noexcept {
  const T* s = reinterpret_cast<const T*>(data);
  if (m == Magnitude::kAlphaMaxBetaMin) {
    for (std::size_t k = 0; k < n; ++k) out[k] = ambm(conv(s[2 * k]), conv(s[2 * k + 1])) * scale;
  } else {
    for (std::size_t k = 0; k < n; ++k) {
      const float i = conv(s[2 * k]);
      const float q = conv(s[2 * k + 1]);
      out[k] = std::sqrt(i * i + q * q) * scale;
    }
  }
}

}  // namespace

void magnitudes(const std::uint8_t* data, std::size_t n, SampleFormat f, Magnitude m, float* out) noexcept {
  switch (f) {
    case SampleFormat::kCu8:
      if (m == Magnitude::kLut) {
        const std::uint16_t* t = cu8_table();
        constexpr float kScale = 1.41421356237f / 65535.0f;
        for (std::size_t k = 0; k < n; ++k) {
          out[k] = static_cast<float>(t[static_cast<std::size_t>(data[2 * k]) << 8 | data[2 * k + 1]]) * kScale;
        }
      } else {
        mag_loop<std::uint8_t>(data, n, 1.0f / 127.5f, m,
                               [](std::uint8_t v) { return static_cast<float>(v) - 127.5f; }, out);
      }
      return;
    case SampleFormat::kCs8:
      mag_loop<std::int8_t>(data, n, 1.0f / 128.0f, m, [](std::int8_t v) { return static_cast<float>(v); }, out);
      return;
    case SampleFormat::kCs16:
    case SampleFormat::kSc16q11: {
      // Little-endian 16-bit: assemble from bytes (no alignment assumption).
      const float scale = f == SampleFormat::kSc16q11 ? 1.0f / 2048.0f : 1.0f / 32768.0f;
      for (std::size_t k = 0; k < n; ++k) {
        const auto* p = data + 4 * k;
        const auto i = static_cast<std::int16_t>(static_cast<std::uint16_t>(p[0] | p[1] << 8));
        const auto q = static_cast<std::int16_t>(static_cast<std::uint16_t>(p[2] | p[3] << 8));
        const float fi = static_cast<float>(i);
        const float fq = static_cast<float>(q);
        out[k] = (m == Magnitude::kAlphaMaxBetaMin ? ambm(fi, fq) : std::sqrt(fi * fi + fq * fq)) * scale;
      }
      return;
    }
    case SampleFormat::kCf32:
      for (std::size_t k = 0; k < n; ++k) {
        float iq[2];
        std::memcpy(iq, data + 8 * k, 8);
        const float v = m == Magnitude::kAlphaMaxBetaMin ? ambm(iq[0], iq[1]) : std::sqrt(iq[0] * iq[0] + iq[1] * iq[1]);
        out[k] = std::isfinite(v) ? v : 0.0f;  // NaN / inf samples count as silence
      }
      return;
  }
}

bool validate(const DemodConfig& c, std::string* why) {
  auto fail = [&](const char* m) {
    if (why) *why = m;
    return false;
  };
  if (!(c.sample_rate_hz >= 1.9e6 && c.sample_rate_hz <= 100e6)) return fail("sample rate must be in [1.9, 100] MS/s");
  if (c.phases < 1 || c.phases > 16) return fail("phases must be in [1, 16]");
  if (!(c.min_signal_ratio >= 1.0 && c.min_signal_ratio <= 1000.0)) return fail("min_signal_ratio must be in [1, 1000]");
  if (!(c.min_pulse_quiet >= 1.0 && c.min_pulse_quiet <= 1000.0)) return fail("min_pulse_quiet must be in [1, 1000]");
  if (!(c.gate_ratio >= 0.0 && c.gate_ratio <= 1000.0)) return fail("gate_ratio must be in [0, 1000]");
  if (!(c.resume_overlap_us >= 0.0 && c.resume_overlap_us <= 56.0)) return fail("resume_overlap_us must be in [0, 56]");
  if (!(c.address_ttl_s > 0.0 && c.address_ttl_s <= 1e6)) return fail("address_ttl_s must be in (0, 1e6]");
  if (c.weak_bits < 0 || c.weak_bits > 2) return fail("weak_bits must be in [0, 2]");
  if (c.weak_pool < 2 || c.weak_pool > 8) return fail("weak_pool must be in [2, 8]");
  if (!(c.identity_prior_probability > 0.5 && c.identity_prior_probability < 1.0))
    return fail("identity_prior_probability must be in (0.5, 1)");
  if (!(c.identity_prior_ttl_s > 0.0 && c.identity_prior_ttl_s <= 1e6))
    return fail("identity_prior_ttl_s must be in (0, 1e6]");
  if (!(c.kalman_repair_nis_max >= 0.0 && std::isfinite(c.kalman_repair_nis_max)))
    return fail("kalman_repair_nis_max must be finite and nonnegative");
  if ((c.kalman_repair_nis_max > 0.0 || c.kalman_repair_rank) && !c.track_position_prior)
    return fail("Kalman repair requires track_position_prior");
  if (c.kalman_repair_pool < 16 || c.kalman_repair_pool > 24 ||
      (c.kalman_repair_pool > 16 && c.kalman_repair_nis_max == 0.0))
    return fail("kalman_repair_pool must be in [16, 24]; expansion requires a positive innovation cutoff");
  if (c.kalman_repair_fallback && c.kalman_repair_pool == 16)
    return fail("kalman_repair_fallback requires an expanded pool");
  if (!(c.first_arrival_us >= 0.0 && c.first_arrival_us <= 200.0)) return fail("first_arrival_us must be in [0, 200]");
  if (!(c.first_arrival_match > 0.0 && c.first_arrival_match <= 1.0)) return fail("first_arrival_match must be in (0, 1]");
  if (!(c.duplicate_window_us >= 0.0 && c.duplicate_window_us <= 1e6)) return fail("duplicate_window_us must be in [0, 1e6]");
  if (c.coherent_level < -1 || c.coherent_level > 3) return fail("coherent_level must be in [-1, 3]");
  if (!(c.coherent_t_min > 0.0 && c.coherent_t_min <= 1e6)) return fail("coherent_t_min must be in (0, 1e6]");
  if (!(c.coherent_rho_min > 0.0 && c.coherent_rho_min <= 1.0)) return fail("coherent_rho_min must be in (0, 1]");
  if (c.coherent_chase_pool < 0 || c.coherent_chase_pool > 24) return fail("coherent_chase_pool must be in [0, 24]");
  if (c.coherent_min_estimates < 1 || c.coherent_min_estimates > 9)
    return fail("coherent_min_estimates must be in [1, 9]");
  if (!(c.coherent_window_s > 0.0 && c.coherent_window_s <= 3600.0)) return fail("coherent_window_s must be in (0, 3600]");
  if (c.coherent_max_aircraft < 1 || c.coherent_max_aircraft > 4096)
    return fail("coherent_max_aircraft must be in [1, 4096]");
  if (c.block_samples < 1024 || c.block_samples > (std::size_t{1} << 26)) return fail("block_samples must be in [1024, 2^26]");
  if (!(c.ac_min_signal_ratio >= 1.0 && c.ac_min_signal_ratio <= 1000.0)) return fail("ac_min_signal_ratio must be in [1, 1000]");
  if (!(c.ac_framing_ratio >= 1.0 && c.ac_framing_ratio <= 100.0)) return fail("ac_framing_ratio must be in [1, 100]");
  if (!(c.ac_decision_band >= 0.0 && c.ac_decision_band < 0.5)) return fail("ac_decision_band must be in [0, 0.5)");
  if (!(c.ac_max_pulse > 1.0 && c.ac_max_pulse <= 100.0)) return fail("ac_max_pulse must be in (1, 100]");
  if (!(c.ac_max_gap > 0.0 && c.ac_max_gap <= 1.0)) return fail("ac_max_gap must be in (0, 1]");
  if (!(c.ac_max_residual >= 0.0 && c.ac_max_residual <= 1000.0)) return fail("ac_max_residual must be in [0, 1000]");
  return true;
}

namespace {

// Four floats in one register (GCC/Clang vector extension: element-wise
// + - * are the IEEE operations on each lane, so a lane computes exactly
// what the scalar code computed, in the same order; -ffp-contract=off keeps
// multiply-adds unfused here as everywhere).
using f4 = float __attribute__((vector_size(16)));

inline f4 load4(const float* p) noexcept {
  f4 v;
  std::memcpy(&v, p, sizeof v);
  return v;
}
inline void store4(float* p, f4 v) noexcept { std::memcpy(p, &v, sizeof v); }
inline f4 splat4(float x) noexcept { return f4{x, x, x, x}; }

// Correctly rounded square root of each lane (IEEE: equal to std::sqrt).
inline f4 sqrt4(f4 v) noexcept {
#if defined(__aarch64__) || defined(_M_ARM64)
  return std::bit_cast<f4>(vsqrtq_f32(std::bit_cast<float32x4_t>(v)));
#elif defined(__SSE2__)
  return std::bit_cast<f4>(_mm_sqrt_ps(std::bit_cast<__m128>(v)));
#else
  return f4{std::sqrt(v[0]), std::sqrt(v[1]), std::sqrt(v[2]), std::sqrt(v[3])};
#endif
}

constexpr int kPreambleChips = 16;             // 8 us of 0.5 us chips
constexpr double kWeakRepairOverlapUs = 32.0;
constexpr double kClimbStepUs = 0.04;          // step-5 hill-climb step
constexpr int kClimbSteps = 13;                // ... and its reach, in steps either way
constexpr int kMaxChips = kPreambleChips + 2 * 112;
constexpr int kPulseChips[4] = {0, 2, 7, 9};
constexpr int kQuietChips[12] = {1, 3, 4, 5, 6, 8, 10, 11, 12, 13, 14, 15};

// Address table for Address/Parity frames: open addressing, linear probing,
// entries expire after ttl samples (replaced in place when found stale).
class AddressTable {
 public:
  static constexpr std::size_t kSize = 4096;  // power of two
  static constexpr std::size_t kProbe = 32;

  void enable_kalman() { kalman_ = std::make_unique<KalmanPositionPrior[]>(kSize); }

  void add(std::uint32_t icao, std::uint64_t now) noexcept {
    std::size_t h = hash(icao);
    std::size_t victim = h;
    std::uint64_t oldest = ~std::uint64_t{0};
    for (std::size_t i = 0; i < kProbe; ++i) {
      const std::size_t slot = (h + i) & (kSize - 1);
      Entry& e = t_[slot];
      if (e.used && e.icao == icao) {
        e.seen = now;
        return;
      }
      if (!e.used) {
        e = Entry{};
        if (kalman_) kalman_[slot] = {};
        e.icao = icao;
        e.seen = now;
        e.used = true;
        return;
      }
      if (e.seen < oldest) {
        oldest = e.seen;
        victim = (h + i) & (kSize - 1);
      }
    }
    t_[victim] = Entry{};
    if (kalman_) kalman_[victim] = {};
    t_[victim].icao = icao;
    t_[victim].seen = now;
    t_[victim].used = true;
  }

  [[nodiscard]] bool contains(std::uint32_t icao, std::uint64_t now, std::uint64_t ttl) const noexcept {
    const std::size_t h = hash(icao);
    for (std::size_t i = 0; i < kProbe; ++i) {
      const Entry& e = t_[(h + i) & (kSize - 1)];
      if (!e.used) return false;
      if (e.icao == icao) return now - e.seen <= ttl;
    }
    return false;
  }

  void remember_identity(std::uint32_t icao, const std::uint8_t* frame, std::uint64_t now) noexcept {
    const std::size_t h = hash(icao);
    for (std::size_t i = 0; i < kProbe; ++i) {
      Entry& e = t_[(h + i) & (kSize - 1)];
      if (!e.used) return;
      if (e.icao != icao) continue;
      std::memcpy(e.identity, frame + 4, sizeof e.identity);  // ME bits 32..87
      e.identity_seen = now;
      e.has_identity = true;
      return;
    }
  }

  [[nodiscard]] const std::uint8_t* identity(std::uint32_t icao, std::uint8_t type_code,
                                              std::uint64_t now, std::uint64_t ttl) const noexcept {
    const std::size_t h = hash(icao);
    for (std::size_t i = 0; i < kProbe; ++i) {
      const Entry& e = t_[(h + i) & (kSize - 1)];
      if (!e.used) return nullptr;
      if (e.icao != icao) continue;
      if (e.has_identity && now >= e.identity_seen && now - e.identity_seen <= ttl &&
          e.identity[0] >> 3 == type_code) return e.identity;
      return nullptr;
    }
    return nullptr;
  }

  void remember_position(std::uint32_t icao, const std::uint8_t* frame, std::uint64_t now,
                         double sample_rate_hz) noexcept {
    const std::size_t h = hash(icao);
    for (std::size_t i = 0; i < kProbe; ++i) {
      const std::size_t slot = (h + i) & (kSize - 1);
      Entry& e = t_[slot];
      if (!e.used) return;
      if (e.icao == icao) {
        const auto fix = e.position.observe(frame, now, sample_rate_hz);
        if (kalman_ && fix) kalman_[slot].observe_position(*fix, now, sample_rate_hz);
        return;
      }
    }
  }

  void remember_velocity(std::uint32_t icao, const std::uint8_t* frame, std::uint64_t now,
                         double rate) noexcept {
    if (auto* prior = kalman(icao)) prior->observe_ground_velocity(frame, now, rate);
  }

  [[nodiscard]] KalmanPositionPrior* kalman(std::uint32_t icao) noexcept {
    if (!kalman_) return nullptr;
    const std::size_t h = hash(icao);
    for (std::size_t i = 0; i < kProbe; ++i) {
      const std::size_t slot = (h + i) & (kSize - 1);
      if (!t_[slot].used) break;
      if (t_[slot].icao == icao) return &kalman_[slot];
    }
    return nullptr;
  }

  [[nodiscard]] const PositionPrior* position(std::uint32_t icao, std::uint64_t now,
                                               double sample_rate_hz) const noexcept {
    const std::size_t h = hash(icao);
    for (std::size_t i = 0; i < kProbe; ++i) {
      const Entry& e = t_[(h + i) & (kSize - 1)];
      if (!e.used) return nullptr;
      if (e.icao == icao) return e.position.recent(now, sample_rate_hz) ? &e.position : nullptr;
    }
    return nullptr;
  }

 private:
  struct Entry {
    std::uint32_t icao = 0;
    std::uint64_t seen = 0;
    bool used = false;
    std::uint8_t identity[7] = {};
    std::uint64_t identity_seen = 0;
    bool has_identity = false;
    PositionPrior position;
  };
  static std::size_t hash(std::uint32_t icao) noexcept {
    return static_cast<std::size_t>((icao * 0x9E3779B1u) >> 20) & (kSize - 1);
  }
  std::array<Entry, kSize> t_{};
  std::unique_ptr<KalmanPositionPrior[]> kalman_;
};

inline bool address_parity_df(unsigned df) noexcept {
  return df == 0 || df == 4 || df == 5 || df == 16 || df == 20 || df == 21;
}

inline bool supported_df(unsigned df) noexcept {
  return address_parity_df(df) || df == 11 || df == 17 || df == 18;
}

}  // namespace

struct Demodulator::Impl {
  // Sparse weights of every chip for every phase: chip c of phase p is
  // sum_j w[off + j] * m[t + first + j].
  struct Chip {
    std::int32_t first = 0;
    std::uint32_t off = 0;
    std::uint32_t count = 0;
  };
  int phases = 5;
  std::vector<double> phase_offsets;  // primary phases followed by retry phases
  std::vector<Chip> chips;      // [phase * kMaxChips + chip]
  std::vector<float> weights;
  float chip_len = 1.2f;        // samples per chip
  // Step-1 gate: window sums of `win` samples starting at t + gate_k[p] or
  // one later hold most of preamble pulse p for any start in [t, t + 1).
  std::ptrdiff_t win = 2;
  std::ptrdiff_t gate_k[4] = {};
  float gate_scale = 0.0f;      // threshold = gate_scale * noise
  std::vector<float> wsum;      // window sums, per buffered position
  std::vector<std::uint8_t> gate;  // step-1 result, per position from t0
  std::ptrdiff_t need = 0;      // samples after t a long message can reach
  std::ptrdiff_t back = 4;      // samples kept before the next position (covers the step-5 climb)
  std::uint32_t syn56[56] = {}, syn112[112] = {};
  AddressTable addresses;
  std::vector<double> templ;    // step-5 expected-magnitude template
  // Step 6 (first arrival): samples kept before the next position, so the
  // first_arrival_us before a frame are still there.
  std::ptrdiff_t hist = 0;
  std::vector<double> fa_templ;  // step-6 direct-path pulses, one value per sample
  std::vector<double> fa_echo;   // ... and the decoded copy's
  std::vector<std::uint8_t> fa_code;  // ... and the prefilter's per-sample codes
  // Duplicates: the most recent frames emitted.
  struct Recent {
    double pos = 0.0;
    std::uint8_t len = 0;
    bool timing_retry = false;
    std::uint8_t bytes[14] = {};
  };
  static constexpr std::size_t kRecent = 16;
  std::array<Recent, kRecent> recent{};
  std::size_t recent_n = 0;
  // Positions the step-1 gate opened (a direct path's pulses open it), as
  // runs of consecutive positions, most recent last: step 6 tries only
  // starts next to them.
  struct GateRun {
    std::uint64_t lo = 0, hi = 0;  // absolute positions, inclusive
  };
  static constexpr std::size_t kGateRuns = 256;
  std::array<GateRun, kGateRuns> gate_runs{};
  std::size_t gate_runs_n = 0;
  // The last emitted frame's start: step 6 never moves a frame before it,
  // so frame times stay in order.
  double last_pos = -1.0;
  std::uint64_t repair_tail_clean_until = 0;
  // Samples held for the scan: after a position (need, or more for the
  // coherent step) and before it (back / hist, or more).
  std::ptrdiff_t scan_need = 0;
  std::ptrdiff_t keep_back = 0;
  // Coherent step (coherent_level >= 0): complex samples alongside buf_
  // (interleaved I/Q, same indices), the step, and a frame it found that
  // waits until the scan is past it.
  std::unique_ptr<detail::CoherentStep> coh;
  std::vector<float> cbuf;
  struct Pending {
    bool active = false;
    DemodFrame f;
  } pending;

  // A copy of a recent frame (an echo longer than the frame) is dropped:
  // true for a duplicate; otherwise the frame is remembered.
  bool duplicate(const DemodConfig& cfg, double spu, double pos_out, int bits, const std::uint8_t* bytes,
                 bool recovered_timing) {
    bool dup = false;
    if (cfg.duplicate_window_us > 0 || cfg.timing_retry) {
      const double window = cfg.duplicate_window_us * spu;
      const double same_preamble = cfg.timing_retry ? 2 * spu : 0.0;
      const auto len = static_cast<std::uint8_t>(bits / 8);
      for (std::size_t i = 0; i < std::min(recent_n, kRecent); ++i) {
        const Recent& r = recent[(recent_n - 1 - i) % kRecent];
        const double age = pos_out - r.pos;
        if (age > std::max(window, same_preamble)) break;
        const bool same_timing = (recovered_timing || r.timing_retry) && std::fabs(age) <= same_preamble;
        if ((same_timing || (window > 0 && age <= window)) && r.len == len && std::memcmp(r.bytes, bytes, len) == 0) {
          dup = true;
          break;
        }
      }
      if (!dup) {
        Recent& r = recent[recent_n++ % kRecent];
        r.pos = pos_out;
        r.len = len;
        r.timing_retry = recovered_timing;
        std::memcpy(r.bytes, bytes, 14);
      }
    }
    return dup;
  }
  std::size_t templ_limit = 0;  // ... of which a trial may use this many (the rest: room for zero adds past the end)

  // Sequence detector (see detect_sequence). For every phase, the samples
  // of a message in order: each overlaps chip c_lo by ov_lo and chip
  // c_lo + 1 by ov_hi (a sample never spans more than two chips, as a chip
  // is at least one sample long); bit_begin[i] is the first sample whose
  // last chip belongs to data bit i (or later).
  struct SampleOv {
    std::int16_t c_lo = 0;
    float ov_lo = 0.0f, ov_hi = 0.0f;
  };
  std::ptrdiff_t sov_k0 = 0;    // first sample, relative to t
  std::size_t sov_n = 0;        // samples per phase
  std::vector<SampleOv> sov;    // [phase * sov_n + j]
  std::vector<std::uint16_t> bit_begin;  // [phase * 113 + i]
  // Pulse overlap for each sample under each (previous bit, this bit)
  // hypothesis, in lane order 00, 01, 10, 11.
  std::vector<float> sov_x;              // [(phase * sov_n + j) * 4 + lane]

  // Maximum-likelihood bits for a frame of `bits` bits starting at phase p
  // of position t. Each sample's expected magnitude is sqrt((A x)^2 + mu^2),
  // x = its overlap with the chips that carry a pulse; A and mu come from a
  // least-squares fit over the preamble samples. A 2-state Viterbi (state =
  // previous bit) finds the bits with the least squared error, so a sample
  // shared by two half-bits counts for what it is instead of being split
  // between both.
  // Runs the detector over `bits` bits (56 or 112) and writes the most
  // likely frame of that length to `bytes`; with bits = 112 it also writes
  // the most likely 56-bit frame to `bytes56` (the path through the first
  // 56 bits does not depend on the bits after them, so one pass serves
  // both lengths). Returns false if the preamble fit fails.
  bool detect_sequence(const float* mt, int p, int bits, std::uint8_t* bytes, std::uint8_t* bytes56) {
    const SampleOv* so = sov.data() + static_cast<std::size_t>(p) * sov_n;
    const std::uint16_t* bb = bit_begin.data() + static_cast<std::size_t>(p) * 113;
    // Preamble fit: m = A x + mu.
    double sx = 0, sy = 0, sxx = 0, sxy = 0;
    int n = 0;
    auto pre_on = [](int c) { return c == 0 || c == 2 || c == 7 || c == 9; };
    for (std::size_t j = 0; j < bb[0]; ++j) {
      if (so[j].c_lo < 0) continue;
      const int c = so[j].c_lo;
      const double x = (pre_on(c) ? static_cast<double>(so[j].ov_lo) : 0.0) + (pre_on(c + 1) ? static_cast<double>(so[j].ov_hi) : 0.0);
      const auto y = static_cast<double>(mt[sov_k0 + static_cast<std::ptrdiff_t>(j)]);
      sx += x; sy += y; sxx += x * x; sxy += x * y;
      ++n;
    }
    if (n < 4) return false;
    const double var = sxx - sx * sx / n;
    if (var <= 0) return false;
    const auto amp = static_cast<float>((sxy - sx * sy / n) / var);
    const auto mu = static_cast<float>(std::max(0.0, (sy - static_cast<double>(amp) * sx) / n));
    if (!(amp > 0.0f)) return false;
    const f4 a2 = splat4(amp * amp), mu2 = splat4(mu * mu);
    float cost[2] = {0.0f, 1e30f};  // before bit 0: "previous bit" 1 = last chip (15) empty
    float cost56[2] = {0.0f, 0.0f};
    const float* xs = sov_x.data() + static_cast<std::size_t>(p) * sov_n * 4;
    // Survivor paths: the bits of the best path into each state, bit i at
    // (63 - i % 64) of word i / 64, so the frame's bytes are the words in
    // big-endian order. Taking the survivor of the chosen predecessor is
    // the same choice the traceback through the decisions made.
    std::uint64_t path[2][2] = {{0, 0}, {0, 0}};
    std::uint64_t path56[2][2] = {{0, 0}, {0, 0}};
    for (int i = 0; i < bits; ++i) {
      // Add each sample's squared error to all four transitions. Each lane
      // starts with the predecessor's cost and adds errors in sample order.
      f4 transition{cost[0], cost[0], cost[1], cost[1]};
      for (std::size_t j = bb[i]; j < bb[i + 1]; ++j) {
        const f4 x = load4(xs + 4 * j);
        const f4 d = splat4(mt[sov_k0 + static_cast<std::ptrdiff_t>(j)]) - sqrt4(a2 * x * x + mu2);
        transition += d * d;
      }
      float next[2];
      std::uint64_t npath[2][2];
      const int w = i / 64;
      const std::uint64_t bit = std::uint64_t{1} << (63 - i % 64);
      for (int b = 0; b < 2; ++b) {
        const float via0 = cost[0] < 1e30f ? transition[b] : 1e30f;
        const float via1 = cost[1] < 1e30f ? transition[2 + b] : 1e30f;
        // Ties go to previous bit 0, as the earlier per-state loop did.
        const bool one = via1 < via0;
        next[b] = one ? via1 : via0;
        const std::uint64_t* from = path[one ? 1 : 0];
        npath[b][0] = from[0];
        npath[b][1] = from[1];
        if (b) npath[b][w] |= bit;
      }
      cost[0] = next[0];
      cost[1] = next[1];
      std::memcpy(path, npath, sizeof path);
      if (i == 55) {
        cost56[0] = cost[0];
        cost56[1] = cost[1];
        std::memcpy(path56, path, sizeof path);
      }
    }
    auto emit = [](const float* end_cost, const std::uint64_t (*paths)[2], std::uint8_t* out) {
      const std::uint64_t* best = paths[end_cost[1] < end_cost[0] ? 1 : 0];
      for (int k = 0; k < 14; ++k) out[k] = static_cast<std::uint8_t>(best[k / 8] >> (56 - 8 * (k % 8)));
    };
    emit(cost, path, bytes);
    if (bits == 112 && bytes56) emit(cost56, path56, bytes56);
    return true;
  }
  std::uint64_t ttl = 0;

  // Up to 4 samples per chip (rates up to 6 MS/s): every chip has 4
  // weights, zero-padded, so a chip is 4 multiply-adds without a loop.
  bool fixed4 = true;
  std::vector<float> w4;            // [(phase * kMaxChips + chip) * 4]
  std::vector<std::int32_t> first4;  // [phase * kMaxChips + chip]

  // Chips c .. c + 3 of a phase at once (fixed4 only). Each lane is
  // ((w0 x0 + w1 x1) + w2 x2) + w3 x3, the scalar chip()'s sum: the four
  // products of each chip are formed in place, then transposed so that the
  // additions run down the lanes in that order.
  [[nodiscard]] f4 chip4(const float* m, std::ptrdiff_t t, int phase, int c) const noexcept {
    const int base = phase * kMaxChips + c;
    return chip4_of(m, t, base, base + 1, base + 2, base + 3);
  }
  // Any four chips, by index phase * kMaxChips + chip.
  [[nodiscard]] f4 chip4_of(const float* m, std::ptrdiff_t t, int i0, int i1, int i2, int i3) const noexcept {
    const f4 p0 = load4(w4.data() + 4 * i0) * load4(m + t + first4[static_cast<std::size_t>(i0)]);
    const f4 p1 = load4(w4.data() + 4 * i1) * load4(m + t + first4[static_cast<std::size_t>(i1)]);
    const f4 p2 = load4(w4.data() + 4 * i2) * load4(m + t + first4[static_cast<std::size_t>(i2)]);
    const f4 p3 = load4(w4.data() + 4 * i3) * load4(m + t + first4[static_cast<std::size_t>(i3)]);
    const f4 t0 = __builtin_shufflevector(p0, p1, 0, 4, 1, 5);
    const f4 t1 = __builtin_shufflevector(p0, p1, 2, 6, 3, 7);
    const f4 t2 = __builtin_shufflevector(p2, p3, 0, 4, 1, 5);
    const f4 t3 = __builtin_shufflevector(p2, p3, 2, 6, 3, 7);
    const f4 q0 = __builtin_shufflevector(t0, t2, 0, 1, 4, 5);
    const f4 q1 = __builtin_shufflevector(t0, t2, 2, 3, 6, 7);
    const f4 q2 = __builtin_shufflevector(t1, t3, 0, 1, 4, 5);
    const f4 q3 = __builtin_shufflevector(t1, t3, 2, 3, 6, 7);
    return ((q0 + q1) + q2) + q3;
  }
  // Chips [from, to) of a phase into out[from .. to), `from` and `to`
  // multiples of 4 (kMaxChips is one).
  void chips_into(const float* m, std::ptrdiff_t t, int phase, int from, int to, float* out) const noexcept {
    if (fixed4) {
      for (int c = from; c < to; c += 4) store4(out + c, chip4(m, t, phase, c));
    } else {
      for (int c = from; c < to; ++c) out[c] = chip(m, t, phase, c);
    }
  }

  [[nodiscard]] float chip(const float* m, std::ptrdiff_t t, int phase, int c) const noexcept {
    const auto idx = static_cast<std::size_t>(phase * kMaxChips + c);
    if (fixed4) {
      const float* w = w4.data() + 4 * idx;
      const float* x = m + t + first4[idx];
      return w[0] * x[0] + w[1] * x[1] + w[2] * x[2] + w[3] * x[3];
    }
    const Chip& ch = chips[idx];
    const float* w = weights.data() + ch.off;
    const float* x = m + t + ch.first;
    float s = 0.0f;
    for (std::uint32_t j = 0; j < ch.count; ++j) s += w[j] * x[j];
    return s;
  }
};

Demodulator::Demodulator(const DemodConfig& cfg) : cfg_(cfg), impl_(std::make_unique<Impl>()) {
  spu_ = cfg_.sample_rate_hz / 1e6;
  Impl& im = *impl_;
  if (cfg_.track_position_prior && (cfg_.kalman_repair_nis_max > 0.0 || cfg_.kalman_repair_rank ||
                                   cfg_.position_repair_observer))
    im.addresses.enable_kalman();
  im.phases = std::clamp(cfg_.phases, 1, 16);
  im.chip_len = static_cast<float>(spu_ / 2);
  for (int p = 0; p < im.phases; ++p) {
    im.phase_offsets.push_back(static_cast<double>(p) / im.phases);
  }
  // Try the nine-phase grid used in the capture comparison, omitting
  // offsets already covered by the primary grid.
  constexpr int retry_phases = 9;
  if (cfg_.timing_retry) {
    for (int p = 1; p < retry_phases; ++p) {
      if ((p * im.phases) % retry_phases != 0) im.phase_offsets.push_back(static_cast<double>(p) / retry_phases);
    }
  }
  im.chips.resize(im.phase_offsets.size() * kMaxChips);
  for (std::size_t p = 0; p < im.phase_offsets.size(); ++p) {
    const double frac = im.phase_offsets[p];
    for (int c = 0; c < kMaxChips; ++c) {
      const double a = frac + c * spu_ / 2 + 0.5;  // shifted: sample k covers [k, k + 1)
      const double b = a + spu_ / 2;
      const auto ka = static_cast<std::int32_t>(std::floor(a));
      const auto kb = static_cast<std::int32_t>(std::floor(b));
      Impl::Chip& ch = im.chips[p * kMaxChips + static_cast<std::size_t>(c)];
      ch.first = ka;
      ch.off = static_cast<std::uint32_t>(im.weights.size());
      for (std::int32_t k = ka; k <= kb; ++k) {
        const double lo = std::max(a, static_cast<double>(k));
        const double hi = std::min(b, static_cast<double>(k + 1));
        if (hi > lo || k == ka) im.weights.push_back(static_cast<float>(std::max(0.0, hi - lo)));
        else break;
      }
      ch.count = static_cast<std::uint32_t>(im.weights.size() - ch.off);
    }
  }
  for (const Impl::Chip& ch : im.chips) im.fixed4 = im.fixed4 && ch.count <= 4;
  if (im.fixed4) {
    im.w4.assign(im.chips.size() * 4, 0.0f);
    im.first4.resize(im.chips.size());
    for (std::size_t i = 0; i < im.chips.size(); ++i) {
      im.first4[i] = im.chips[i].first;
      for (std::uint32_t j = 0; j < im.chips[i].count; ++j) im.w4[4 * i + j] = im.weights[im.chips[i].off + j];
    }
  }
  // Gate (see Impl): a window of floor(chip) + 1 samples starting at the
  // sample that holds a pulse's start covers at least floor(chip) samples of
  // it. Noise alone fills a window with `win` noise means; a pulse at the
  // weakest accepted level adds min_signal_ratio per covered sample.
  {
    const double c = spu_ / 2;
    const double covered = std::floor(c);
    im.win = static_cast<std::ptrdiff_t>(covered) + 1;
    for (int i = 0; i < 4; ++i) {
      im.gate_k[i] = static_cast<std::ptrdiff_t>(std::floor(kPulseChips[i] * c + 0.5));
    }
    im.gate_scale = static_cast<float>(cfg_.gate_ratio *
                                       (cfg_.min_signal_ratio * covered + static_cast<double>(im.win) - covered));
  }
  // The timing climb reaches (kClimbSteps + 1) steps either side of a
  // position, and the template a sample beyond that: the samples kept before
  // a position (back) and needed after its longest frame (need) cover it.
  const auto climb = static_cast<std::ptrdiff_t>(std::ceil((kClimbSteps + 1) * kClimbStepUs * spu_)) + 2;
  im.back = climb + 2;
  im.need = static_cast<std::ptrdiff_t>(std::ceil((kMaxChips * spu_) / 2 + 1.0)) + 6 + climb;
  // Step 6 looks back up to first_arrival_us before a frame (and its climb).
  if (cfg_.first_arrival_us > 0) {
    im.hist = static_cast<std::ptrdiff_t>(std::ceil(cfg_.first_arrival_us * spu_)) + climb + 8;
    im.fa_templ.assign(static_cast<std::size_t>(im.hist + im.need) + 32, 0.0);
    im.fa_echo.assign(im.fa_templ.size(), 0.0);
    im.fa_code.assign(im.fa_templ.size(), 0);
  }
  // Single-bit error syndromes (CRC is linear: the syndrome of a frame with
  // one bit flipped is the syndrome of that bit alone).
  for (int bits : {56, 112}) {
    for (int i = 0; i < bits; ++i) {
      std::uint8_t f[14] = {};
      f[i / 8] = static_cast<std::uint8_t>(0x80u >> (i % 8));
      const std::uint32_t s = modes::crc24_syndrome(f, static_cast<std::size_t>(bits / 8));
      (bits == 56 ? im.syn56 : im.syn112)[i] = s;
    }
  }
  // Sequence-detector tables: samples from the one holding the start of
  // chip 0 to the one holding the end of the last chip, for every phase.
  {
    const double h = spu_ / 2;
    im.sov_k0 = 0;
    const auto k_end = static_cast<std::ptrdiff_t>(std::floor(1.0 + kMaxChips * h + 0.5));
    im.sov_n = static_cast<std::size_t>(k_end - im.sov_k0 + 1);
    const std::size_t phases = im.phase_offsets.size();
    im.sov.assign(phases * im.sov_n, {});
    im.bit_begin.assign(phases * 113, 0);
    for (std::size_t p = 0; p < phases; ++p) {
      const double frac = im.phase_offsets[p];
      Impl::SampleOv* so = im.sov.data() + p * im.sov_n;
      std::uint16_t* bb = im.bit_begin.data() + p * 113;
      int bit = 0;
      for (std::size_t j = 0; j < im.sov_n; ++j) {
        const double lo = static_cast<double>(im.sov_k0 + static_cast<std::ptrdiff_t>(j)) - 0.5 - frac;  // chip units * h
        const double hi = lo + 1.0;
        auto ov = [&](int c) { return std::max(0.0, std::min(hi, (c + 1) * h) - std::max(lo, c * h)); };
        int c_lo = static_cast<int>(std::floor(lo / h));
        if (c_lo < 0 && ov(0) > 0) c_lo = -1;
        Impl::SampleOv& e = so[j];
        if (hi <= 0.0 || c_lo >= kMaxChips) {
          e.c_lo = -1;  // outside the message
        } else {
          e.c_lo = static_cast<std::int16_t>(std::max(c_lo, 0));
          e.ov_lo = static_cast<float>(ov(e.c_lo));
          e.ov_hi = e.c_lo + 1 < kMaxChips ? static_cast<float>(ov(e.c_lo + 1)) : 0.0f;
          if (c_lo < 0) {  // the sample starts before chip 0: only chip 0 counts
            e.ov_lo = static_cast<float>(ov(0));
            e.ov_hi = static_cast<float>(ov(1));
          }
        }
        // The last chip this sample touches decides which bit it belongs to.
        const int c_hi = e.c_lo < 0 ? -1 : (e.ov_hi > 0.0f ? e.c_lo + 1 : e.c_lo);
        while (bit < 113 && c_hi >= kPreambleChips + 2 * bit) bb[bit++] = static_cast<std::uint16_t>(j);
      }
      while (bit < 113) bb[bit++] = static_cast<std::uint16_t>(im.sov_n);
    }
    im.sov_x.assign(phases * im.sov_n * 4, 0.0f);
    for (std::size_t p = 0; p < phases; ++p) {
      const Impl::SampleOv* so = im.sov.data() + p * im.sov_n;
      const std::uint16_t* bb = im.bit_begin.data() + p * 113;
      float* xs = im.sov_x.data() + p * im.sov_n * 4;
      for (int i = 0; i < 112; ++i) {
        const int first = kPreambleChips + 2 * i;
        for (std::size_t j = bb[i]; j < bb[i + 1]; ++j) {
          const int chip = so[j].c_lo;
          for (int prev = 0; prev < 2; ++prev) {
            for (int b = 0; b < 2; ++b) {
              // A one pulses in the first half, a zero in the second.
              // The chip before bit 0 is part of the preamble and is quiet.
              const int pulse = first + 1 - b;
              const auto on = [&](int c) { return c == pulse || (i > 0 && prev == 0 && c == first - 1); };
              xs[4 * j + static_cast<std::size_t>(prev * 2 + b)] =
                  so[j].ov_lo * static_cast<float>(on(chip)) + so[j].ov_hi * static_cast<float>(on(chip + 1));
            }
          }
        }
      }
    }
  }
  im.scan_need = im.need;
  im.keep_back = std::max(im.back, im.hist);
  if (cfg_.coherent_level >= 0) {
    im.coh = std::make_unique<detail::CoherentStep>(cfg_, spu_);
    im.scan_need = std::max(im.need, im.coh->need_after());
    im.keep_back = std::max(im.keep_back, im.back + detail::CoherentStep::kNeedBefore);
  }
  im.ttl = static_cast<std::uint64_t>(cfg_.address_ttl_s * cfg_.sample_rate_hz);
  im.templ_limit = static_cast<std::size_t>(im.need + im.back) + 16;
  im.templ.assign(im.templ_limit + static_cast<std::size_t>(spu_ / 2) + 4, 0.0);

  // Everything is allocated here: room for a block, the held-back samples,
  // the up to 1023 samples that wait for the first noise block, and the
  // zero padding flush() puts after the data.
  const std::size_t data_cap = cfg_.block_samples + static_cast<std::size_t>(im.scan_need + im.keep_back) + kNoiseBlock + 64;
  buf_.assign(data_cap + static_cast<std::size_t>(im.scan_need) + 64, 0.0f);
  im.wsum.assign(buf_.size(), 0.0f);
  im.gate.assign(buf_.size(), 0);
  // Short DF11 repairs can also resume early. Size for the largest overlap
  // used by either scan, including the extra CRC-only interval.
  const double overlap = cfg_.weak_bits > 0 && cfg_.resume_overlap_us > 0.0
                             ? std::max(cfg_.resume_overlap_us, kWeakRepairOverlapUs)
                             : cfg_.resume_overlap_us;
  const double min_frame_samples = std::max(8.0, 64.0 - overlap) * spu_;
  out_.resize(static_cast<std::size_t>(static_cast<double>(data_cap) / min_frame_samples) + 16);
  // Noise estimates: every block the buffer can hold at once, and the
  // history before the oldest of them.
  block_est_.assign(data_cap / kNoiseBlock + kNoiseHistory + 4, 0.0f);
  block_id_.assign(block_est_.size(), ~std::uint64_t{0});
  if (cfg_.mode_ac) init_mode_ac();  // grows buf_ and out_ for what it keeps and finds
  if (im.coh) im.cbuf.assign(2 * buf_.size(), 0.0f);
}

Demodulator::~Demodulator() = default;

std::span<const DemodFrame> Demodulator::feed(const std::uint8_t* data, std::size_t n, SampleFormat f) {
  n = std::min(n, cfg_.block_samples);
  magnitudes(data, n, f, cfg_.magnitude, buf_.data() + valid_);
  if (impl_->coh) to_complex(data, n, f, impl_->cbuf.data() + 2 * valid_);
  append(n);
  scan(false);
  return {out_.data(), n_out_};
}

std::span<const DemodFrame> Demodulator::feed_magnitudes(const float* mag, std::size_t n) {
  n = std::min(n, cfg_.block_samples);
  // NaN / inf count as silence, as in magnitudes() (a NaN would otherwise
  // reach the noise floor's comparisons).
  float* dst = buf_.data() + valid_;
  for (std::size_t k = 0; k < n; ++k) dst[k] = std::isfinite(mag[k]) ? mag[k] : 0.0f;
  // No complex samples here: the coherent step sees silence.
  if (impl_->coh) std::fill_n(impl_->cbuf.data() + 2 * valid_, 2 * n, 0.0f);
  append(n);
  scan(false);
  return {out_.data(), n_out_};
}

std::span<const DemodFrame> Demodulator::flush() {
  // Pad with zeros so the held-back positions can be scanned; frames that
  // would reach into the padding fail their checks or are discarded below.
  scan(true);
  return {out_.data(), n_out_};
}

// Noise floor. Each 1024-sample block is cut into 64 windows of 16 samples
// (6.7 us at 2.4 MS/s); the estimate is the mean of the lowest quarter of
// the window means. Averaging over a window smooths out quantization (with
// noise near one ADC step, cu8 magnitudes take only a few values, so a plain
// percentile jumps between them), and the lowest quarter stays on windows
// without replies unless the channel is busy more than about 3/4 of the
// time. A window mean of noise alone is close to Gaussian with a standard
// deviation of 0.523 / 4 of the mean (Rayleigh: sd / mean = 0.523); the
// mean of its lowest quarter is 1.271 such deviations below the mean, so the
// estimate is divided by 1 - 1.271 * 0.1308 = 0.8338. The floor used at a
// position is the smallest estimate of the 8 blocks before its block (block
// 0 uses itself), so it depends only on the samples, not on how they were
// fed in.
namespace {
constexpr float kNoiseQuarterScale = 1.0f / 0.8338f;

float lowest_quarter_mean(const float* win, std::size_t n) {
  // The q smallest, ascending, by insertion into a sorted run of q (a value
  // not below the run's largest is skipped). Equal values are the same
  // float, so the sum below adds the same values in the same order as any
  // other way of finding them (a partial sort did it before).
  const std::size_t q = std::max<std::size_t>(1, n / 4);
  std::array<float, 17> run{};  // q <= 65 / 4
  std::size_t k = 0;
  for (; k < q && k < n; ++k) {
    const float x = win[k];
    std::size_t i = k;
    for (; i > 0 && run[i - 1] > x; --i) run[i] = run[i - 1];
    run[i] = x;
  }
  for (; k < n; ++k) {
    const float x = win[k];
    if (!(x < run[q - 1])) continue;
    std::size_t i = q - 1;
    for (; i > 0 && run[i - 1] > x; --i) run[i] = run[i - 1];
    run[i] = x;
  }
  float sum = 0.0f;
  for (std::size_t i = 0; i < q; ++i) sum += run[i];
  return sum / static_cast<float>(q) * kNoiseQuarterScale;
}
}  // namespace

void Demodulator::finish_noise_block() noexcept {
  const float est = n_sub_ > 0 ? lowest_quarter_mean(sub_.data(), n_sub_) : 0.0f;
  const std::uint64_t id = (pos_ - 1) / kNoiseBlock;  // the block that just ended (pos_ is past it)
  block_est_[id % block_est_.size()] = est;
  block_id_[id % block_id_.size()] = id;
  have_block_ = true;
  last_block_ = id;
  n_sub_ = 0;
  noise_ = est;
}

float Demodulator::noise_for(std::uint64_t block, bool final) const noexcept {
  // The 8 blocks before `block` (those still present: skip() leaves holes).
  const std::uint64_t lo = block > kNoiseHistory ? block - kNoiseHistory : 0;
  bool found = false;
  float best = 0.0f;
  for (std::uint64_t b = lo; b < block; ++b) {
    const std::size_t slot = b % block_est_.size();
    if (block_id_[slot] != b) continue;
    best = found ? std::min(best, block_est_[slot]) : block_est_[slot];
    found = true;
  }
  if (found) return best;
  // The start of the stream (or of the samples after a long gap): the block
  // itself once complete, else the latest earlier block, else (at the end of
  // a short stream) the partial block's own windows.
  if (const std::size_t slot = block % block_est_.size(); block_id_[slot] == block) return block_est_[slot];
  if (have_block_ && last_block_ < block) return block_est_[last_block_ % block_est_.size()];
  if (!final) return 0.0f;
  std::array<float, 65> w{};  // the block's windows and a partial one
  std::copy(sub_.begin(), sub_.begin() + static_cast<std::ptrdiff_t>(n_sub_), w.begin());
  std::size_t n = n_sub_;
  if (win_count_ > 0) {
    float sum = 0.0f;
    for (std::size_t i = 0; i < win_count_; ++i) sum += win_buf_[i];
    w[n++] = sum / static_cast<float>(win_count_);
  }
  return n > 0 ? lowest_quarter_mean(w.data(), n) : 0.0f;
}

std::span<const DemodFrame> Demodulator::skip(std::uint64_t n) {
  n_out_ = 0;
  if (n == 0) return {};  // no gap: keep the held samples (a flush would lose frames across them)
  scan(true);  // as at the end of a stream: the buffer is emptied (base_ == pos_)
  // The partial noise window and block straddle the gap: drop them.
  win_count_ = 0;
  n_sub_ = 0;
  pos_ += n;
  base_ = pos_;
  valid_ = 0;
  next_ = base_;
  impl_->repair_tail_clean_until = 0;
  stats_.skipped += n;
  return {out_.data(), n_out_};
}

namespace {
// Sum of 16 values, one after another from zero: the order the noise
// floor has always used, so its value (and every decision made from it) is
// unchanged by how the samples arrive.
inline float window_sum16(const float* x) noexcept {
  float sum = 0.0f;
  for (int j = 0; j < 16; ++j) sum += x[j];
  return sum;
}

// window_sum16 of four consecutive windows (x[0..63]), one per lane: 4x4
// blocks are transposed so that lane i adds window i's samples one after
// another, from zero, as window_sum16 does.
inline f4 window_sums4(const float* x) noexcept {
  f4 acc{0.0f, 0.0f, 0.0f, 0.0f};
  for (int j = 0; j < 16; j += 4) {
    const f4 r0 = load4(x + j), r1 = load4(x + 16 + j), r2 = load4(x + 32 + j), r3 = load4(x + 48 + j);
    const f4 t0 = __builtin_shufflevector(r0, r1, 0, 4, 1, 5);
    const f4 t1 = __builtin_shufflevector(r0, r1, 2, 6, 3, 7);
    const f4 t2 = __builtin_shufflevector(r2, r3, 0, 4, 1, 5);
    const f4 t3 = __builtin_shufflevector(r2, r3, 2, 6, 3, 7);
    acc += __builtin_shufflevector(t0, t2, 0, 1, 4, 5);
    acc += __builtin_shufflevector(t0, t2, 2, 3, 6, 7);
    acc += __builtin_shufflevector(t1, t3, 0, 1, 4, 5);
    acc += __builtin_shufflevector(t1, t3, 2, 3, 6, 7);
  }
  return acc;
}
}  // namespace

void Demodulator::append(std::size_t n) {
  static_assert(kNoiseWindow == 16 && kNoiseBlock % kNoiseWindow == 0);
  const float* m = buf_.data() + valid_;
  std::size_t k = 0;
  while (k < n) {
    const std::uint64_t in_block = pos_ % kNoiseBlock;
    if (win_count_ == 0 && k + 4 * kNoiseWindow <= n && in_block + 4 * kNoiseWindow <= kNoiseBlock) {
      // Four whole windows inside one block: what four passes of the case
      // below give (only the last can end the block).
      const f4 sums = window_sums4(m + k) / splat4(static_cast<float>(kNoiseWindow));
      for (int w = 0; w < 4; ++w) sub_[n_sub_++] = sums[w];
      pos_ += 4 * kNoiseWindow;
      k += 4 * kNoiseWindow;
      if (in_block + 4 * kNoiseWindow == kNoiseBlock) finish_noise_block();
      continue;
    }
    if (win_count_ == 0 && k + kNoiseWindow <= n && in_block + kNoiseWindow <= kNoiseBlock) {
      // A whole window inside one block, straight from the buffer.
      sub_[n_sub_++] = window_sum16(m + k) / static_cast<float>(kNoiseWindow);
      pos_ += kNoiseWindow;
      k += kNoiseWindow;
      if (in_block + kNoiseWindow == kNoiseBlock) finish_noise_block();
      continue;
    }
    // A window split across feed() calls, or not aligned to the block (after
    // a skip): collect it sample by sample, then sum it the same way.
    win_buf_[win_count_++] = m[k++];
    ++pos_;
    if (win_count_ == kNoiseWindow) {
      sub_[n_sub_++] = window_sum16(win_buf_.data()) / static_cast<float>(kNoiseWindow);
      win_count_ = 0;
    }
    if ((pos_ - 1) % kNoiseBlock == kNoiseBlock - 1) finish_noise_block();
  }
  valid_ += n;
  stats_.samples += n;
}

void Demodulator::scan(bool final) {
  Impl& im = *impl_;
  n_out_ = 0;
  const float* m = buf_.data();
  const auto valid = static_cast<std::ptrdiff_t>(valid_);
  // Positions whose longest possible message fits in the buffer. At the end
  // of the stream every position is tried and a frame must fit itself.
  std::ptrdiff_t end = valid - im.scan_need;
  std::vector<float>& buf = buf_;
  // Complex samples the coherent step may read: [0, coh_n).
  std::size_t coh_n = valid_;
  if (final) {
    // Zero padding so reads past the data stay in bounds.
    // (buf_ was allocated with this room.)
    const std::size_t pad = std::min(static_cast<std::size_t>(im.scan_need) + 8, buf.size() - valid_);
    std::fill(buf.begin() + valid, buf.begin() + valid + static_cast<std::ptrdiff_t>(pad), 0.0f);
    if (im.coh) {
      std::fill_n(im.cbuf.data() + 2 * valid_, 2 * pad, 0.0f);
      coh_n = valid_ + pad;
    }
    m = buf.data();
    end = valid;
  }
  // Until the first noise block is complete nothing can be judged (at the
  // end of a short stream the partial block is used).
  if (!have_block_ && !final) end = 0;
  const auto pulse_quiet = static_cast<float>(cfg_.min_pulse_quiet);
  const float chip_len = im.chip_len;

  std::ptrdiff_t t = std::max<std::ptrdiff_t>(static_cast<std::ptrdiff_t>(next_ - base_), im.back);

  // Step 1 for the whole range at once (branch-free loops, vectorized).
  const std::ptrdiff_t t0 = t;
  if (end > t0) {
    const std::ptrdiff_t w_end = end + im.gate_k[3] + 2;  // window sums needed: [t0, w_end)
    float* ws = im.wsum.data();
    if (im.win == 2) {  // 2.0-2.9 MS/s: a fixed width the compiler vectorizes
      for (std::ptrdiff_t k = t0; k < w_end; ++k) ws[k] = m[k] + m[k + 1];
    } else {
      for (std::ptrdiff_t k = t0; k < w_end; ++k) {
        float acc = 0.0f;
        for (std::ptrdiff_t j = 0; j < im.win; ++j) acc += m[k + j];
        ws[k] = acc;
      }
    }
    // The larger of the two windows a pulse can sit in, once per position
    // (in place: ws[k] only needs ws[k + 1], which is read before it changes).
    for (std::ptrdiff_t k = t0; k + 1 < w_end; ++k) ws[k] = std::max(ws[k], ws[k + 1]);
    std::uint8_t* g = im.gate.data();
    const std::ptrdiff_t k0 = im.gate_k[0], k1 = im.gate_k[1], k2 = im.gate_k[2], k3 = im.gate_k[3];
    // One threshold per noise block.
    for (std::ptrdiff_t seg = t0; seg < end;) {
      const std::uint64_t blk = (base_ + static_cast<std::uint64_t>(seg)) / kNoiseBlock;
      const auto seg_end = std::min<std::ptrdiff_t>(end, static_cast<std::ptrdiff_t>((blk + 1) * kNoiseBlock - base_));
      const float gate = im.gate_scale * noise_for(blk, final);
      for (std::ptrdiff_t u = seg; u < seg_end; ++u) {
        g[u - t0] = static_cast<std::uint8_t>((ws[u + k0] > gate) & (ws[u + k1] > gate) & (ws[u + k2] > gate) &
                                              (ws[u + k3] > gate));
      }
      seg = seg_end;
    }
  }
  std::uint64_t noise_blk = ~std::uint64_t{0};
  float noise = 0.0f, min_signal = 0.0f;
  const bool coh_on = im.coh != nullptr;
  // Step 7 (coherent_level >= 0): tries a known aircraft's reply starting
  // at t + frac (frac = a phase offset); a frame found waits in im.pending.
  auto try_coherent = [&](double frac, bool repair_tail_now) {
    if (im.pending.active || repair_tail_now) return;
    const double sigma2 = 4.0 / std::numbers::pi * static_cast<double>(noise) * static_cast<double>(noise);
    const double limit = final ? static_cast<double>(valid) : std::numeric_limits<double>::infinity();
    DemodFrame cfr;
    if (sigma2 > 0 && im.coh->attempt(im.cbuf.data(), base_, coh_n, t, frac, sigma2, base_ + static_cast<std::uint64_t>(t),
                                      limit, cfr, stats_)) {
      cfr.noise = noise;
      cfr.snr_db = noise > 0 && cfr.signal > 0 ? 20.0f * std::log10(cfr.signal / noise) : 99.0f;
      im.pending.active = true;
      im.pending.f = cfr;
    }
  };
  // Emits the coherent step's held frame (unless it repeats a recent one).
  auto emit_pending = [&]() {
    im.pending.active = false;
    const DemodFrame& pf = im.pending.f;
    if (!(pf.sample_pos > im.last_pos)) return;  // frame times stay in order
    if (im.duplicate(cfg_, spu_, pf.sample_pos, pf.len * 8, pf.bytes, false)) {
      ++stats_.duplicates;
      return;
    }
    if (n_out_ == out_.size()) return;  // cannot happen: out_ is sized for the block
    out_[n_out_++] = pf;
    ++stats_.frames;
    ++stats_.by_df[pf.df];
    ++stats_.coherent_frames;
    ++stats_.coherent_by_level[pf.coherent_level & 3];
    im.last_pos = pf.sample_pos;
  };

  for (; t < end; ++t) {
    if (!im.gate[static_cast<std::size_t>(t - t0)]) {
      // Most positions are closed: jump to the next open one.
      const void* hit = std::memchr(im.gate.data() + (t - t0), 1, static_cast<std::size_t>(end - t));
      if (hit == nullptr) {
        t = end;
        break;
      }
      t = t0 + (static_cast<const std::uint8_t*>(hit) - im.gate.data());
    }
    // The scan is past the coherent step's held frame: emit it. Scanning
    // goes on under it (a stronger reply may start there; the magnitude
    // path did not find this one).
    if (coh_on && im.pending.active &&
        static_cast<double>(base_ + static_cast<std::uint64_t>(t)) > im.pending.f.sample_pos + 5.0) {
      emit_pending();
    }
    ++stats_.gated;
    const bool repair_tail = base_ + static_cast<std::uint64_t>(t) < im.repair_tail_clean_until;
    if (im.hist > 0) {
      const std::uint64_t pos = base_ + static_cast<std::uint64_t>(t);
      Impl::GateRun* last = im.gate_runs_n > 0 ? &im.gate_runs[(im.gate_runs_n - 1) % Impl::kGateRuns] : nullptr;
      if (last != nullptr && last->hi + 1 == pos) {
        last->hi = pos;
      } else {
        im.gate_runs[im.gate_runs_n++ % Impl::kGateRuns] = {pos, pos};
      }
    }
    if (const std::uint64_t blk = (base_ + static_cast<std::uint64_t>(t)) / kNoiseBlock; blk != noise_blk) {
      noise_blk = blk;
      noise = noise_for(blk, final);
      min_signal = static_cast<float>(cfg_.min_signal_ratio) * noise;
    }

    // Steps 2-4 per phase.
    struct Best {
      int score = 0;
      float margin = 0.0f;
      int phase = 0;
      float signal = 0.0f;
      float preamble_quality = 0.0f;
      std::uint8_t bytes[14] = {};
      int bits = 0;
      std::uint32_t icao = 0;
      int corrected = -1;
      int flipped[2] = {-1, -1};
      bool position_repaired = false;
    } best;
    bool any_preamble = false;
    bool saw_unknown_address = false;
    bool saw_fix_unknown = false;
    // Failed phases' readings, for the weak-bit flips (after step 3b).
    struct Weak {
      std::uint8_t bytes[14];
      int bits;
      int phase;
      std::uint32_t syn;
      int bit[24];
      float flip_cost[24];
      int pool_size;
      int pool_limit;
      const PositionPrior* position;
      std::uint32_t raw_icao;
      float quality;
      float signal;
    };
    Weak weak[16];
    int n_weak = 0;
    int seq_phase = -1;
    float seq_quality = 0.0f;
    int retry_seq_phase = -1;
    float retry_seq_quality = 0.0f;
    auto fits = [&](int nbits) {
      return !final || static_cast<double>(t) + 2.0 + (kPreambleChips + 2 * nbits) * spu_ / 2 <= static_cast<double>(valid);
    };
    auto scan_phase = [&]<bool Retry>(int p) {
      // Chip energies of this phase, filled as far as they are needed.
      alignas(16) float cv[kMaxChips];
      float pulse[4];
      const int pb = p * kMaxChips;
      if (im.fixed4) {
        store4(pulse, im.chip4_of(m, t, pb + kPulseChips[0], pb + kPulseChips[1], pb + kPulseChips[2], pb + kPulseChips[3]));
      } else {
        for (int i = 0; i < 4; ++i) pulse[i] = im.chip(m, t, p, kPulseChips[i]);
      }
      float pmin = 1e30f, psum = 0.0f;
      for (int i = 0; i < 4; ++i) {
        pmin = std::min(pmin, pulse[i]);
        psum += pulse[i];
      }
      const float signal = psum / (4.0f * chip_len);
      if (signal < min_signal) return;
      float quiet_chips[12];
      if (im.fixed4) {
        for (int g = 0; g < 12; g += 4) {
          store4(quiet_chips + g, im.chip4_of(m, t, pb + kQuietChips[g], pb + kQuietChips[g + 1], pb + kQuietChips[g + 2],
                                              pb + kQuietChips[g + 3]));
        }
      } else {
        for (int g = 0; g < 12; ++g) quiet_chips[g] = im.chip(m, t, p, kQuietChips[g]);
      }
      float qsum = 0.0f;
      for (float q : quiet_chips) qsum += q;
      const float quiet = qsum / 12.0f;
      if (pmin < quiet * pulse_quiet) return;
      any_preamble = true;

      // Step 3: bits. (The margin, the sum of |first - second half| in bit
      // order, is needed only for a frame that passes: it is added up then.)
      std::uint8_t bytes[14] = {};
      auto read_bits = [&](int from, int to) {
        for (int i = from; i < to; ++i) {
          const float a = cv[kPreambleChips + 2 * i];
          const float b = cv[kPreambleChips + 2 * i + 1];
          bytes[i / 8] = static_cast<std::uint8_t>(bytes[i / 8] | (a > b ? 0x80u >> (i % 8) : 0u));
        }
      };
      // Step 4: check. Scores: 4 clean; 3 DF11 with an interrogator code (a
      // nonzero syndrome below 80: also what one wrong bit in the last 7
      // parity bits looks like, so a phase that reads it clean wins); 2 one
      // bit fixed; 1 Address/Parity with a known address; 0 rejected.
      std::uint32_t icao = 0;
      int corrected = -1;
      bool unknown = false;
      bool fix_unknown = false;
      auto check = [&](std::uint8_t* fb, int nbits) {
        const unsigned fdf = fb[0] >> 3;
        const std::uint32_t syn = modes::crc24_syndrome(fb, static_cast<std::size_t>(nbits / 8));
        corrected = -1;
        unknown = false;
        if (fdf == 17 || fdf == 18 || fdf == 11) {
          auto address = [&] { icao = std::uint32_t{fb[1]} << 16 | std::uint32_t{fb[2]} << 8 | fb[3]; };
          address();
          if (syn == 0) return 4;
          if (repair_tail) return 0;
          if (fdf == 11 && syn < 80) return 3;
          if (cfg_.fix_single_bit) {
            const std::uint32_t* tab = nbits == 56 ? im.syn56 : im.syn112;
            for (int i = 5; i < nbits; ++i) {
              if (tab[i] == syn) {
                fb[i / 8] = static_cast<std::uint8_t>(fb[i / 8] ^ (0x80u >> (i % 8)));
                address();  // the bit may have been in the address
                // A repair is trusted only for an aircraft already known:
                // one wrong-bit choice among ~100 turns garbage into a
                // CRC-valid frame from a made-up address otherwise.
                if (!im.addresses.contains(icao, base_ + static_cast<std::uint64_t>(t), im.ttl)) {
                  fb[i / 8] = static_cast<std::uint8_t>(fb[i / 8] ^ (0x80u >> (i % 8)));
                  address();
                  fix_unknown = true;
                  return 0;
                }
                corrected = i;
                return 2;
              }
            }
          }
          return 0;
        }
        icao = syn;
        if (repair_tail) return 0;
        if (im.addresses.contains(syn, base_ + static_cast<std::uint64_t>(t), im.ttl)) return 1;
        unknown = true;
        return 0;
      };

      // The format (bits 0-4) first: chips 16-27.
      im.chips_into(m, t, p, kPreambleChips, kPreambleChips + 12, cv);
      read_bits(0, 5);
      unsigned df = bytes[0] >> 3;
      if constexpr (Retry) {
        if (df != 17 && df != 18) return;
      }
      int bits = df >= 16 ? 112 : 56;
      int score = 0;
      const bool read_all = supported_df(df) && fits(bits);
      if (read_all) {
        im.chips_into(m, t, p, kPreambleChips + 12, kPreambleChips + 2 * bits, cv);
        read_bits(5, bits);
        if constexpr (Retry) {
          if (modes::crc24_syndrome(bytes, 14) != 0) {
            if (signal - quiet > retry_seq_quality) {
              retry_seq_quality = signal - quiet;
              retry_seq_phase = p;
            }
            return;
          }
          icao = std::uint32_t{bytes[1]} << 16 | std::uint32_t{bytes[2]} << 8 | bytes[3];
          score = 4;
        } else {
          score = check(bytes, bits);
        }
        if (fix_unknown) saw_fix_unknown = true;
      }
      if (!Retry && score == 0 && read_all && !repair_tail && cfg_.weak_bits > 0 &&
          (df == 11 || df == 17 || df == 18 || cfg_.weak_bits_address_parity)) {
        // The least certain bits after the format field. In DF11 the
        // last 7 parity bits also carry the interrogator code: left out.
        const int flip_end = df == 11 ? bits - 7 : bits;
        Weak& w = weak[n_weak++];
        std::memcpy(w.bytes, bytes, sizeof bytes);
        w.bits = bits;
        w.phase = p;
        w.syn = modes::crc24_syndrome(bytes, static_cast<std::size_t>(bits / 8));
        w.quality = signal - quiet;
        w.signal = signal;
        w.pool_size = 0;
        const float pulse_level = signal * chip_len;
        float chip_variance = 0.0f;
        for (float q : quiet_chips) chip_variance += (q - quiet) * (q - quiet);
        chip_variance = chip_variance / 12.0f + 0.0225f * pulse_level * pulse_level;
        const std::uint32_t raw_icao = std::uint32_t{bytes[1]} << 16 | std::uint32_t{bytes[2]} << 8 | bytes[3];
        w.raw_icao = raw_icao;
        const std::uint64_t now = base_ + static_cast<std::uint64_t>(t);
        const std::uint8_t tc = bytes[4] >> 3;
        w.position = cfg_.track_position_prior && df == 17 &&
            ((tc >= 9 && tc <= 18) || (tc >= 20 && tc <= 22)) &&
            im.addresses.contains(raw_icao, now, im.ttl)
            ? im.addresses.position(raw_icao, now, cfg_.sample_rate_hz) : nullptr;
        w.pool_limit = w.position ? std::clamp(cfg_.kalman_repair_pool, 16, 24) : cfg_.weak_pool;
        const std::uint64_t prior_ttl = std::min(im.ttl, static_cast<std::uint64_t>(
            cfg_.identity_prior_ttl_s * cfg_.sample_rate_hz));
        const std::uint8_t* identity = cfg_.probabilistic_bits && df == 17 && tc >= 1 && tc <= 4 &&
            im.addresses.contains(raw_icao, now, im.ttl)
            ? im.addresses.identity(raw_icao, tc, now, prior_ttl) : nullptr;
        for (int i = 5; i < flip_end; ++i) {
          const float d = std::fabs(cv[kPreambleChips + 2 * i] - cv[kPreambleChips + 2 * i + 1]);
          float cost = d;
          if (cfg_.probabilistic_bits) {
            const bool hard_bit = (bytes[i / 8] & (0x80u >> (i % 8))) != 0;
            float log_odds = channel_bit_log_odds(cv[kPreambleChips + 2 * i],
                cv[kPreambleChips + 2 * i + 1], pulse_level, chip_variance);
            // Only the callsign (ME bits 40..87) receives a temporal prior.
            // CPR, velocity, parity, type code and address bits remain RF-only.
            if (identity != nullptr && i >= 40 && i < 88) {
              const int j = i - 32;
              const bool previous = (identity[j / 8] & (0x80u >> (j % 8))) != 0;
              log_odds = bit_log_odds_with_prior(log_odds, previous,
                  static_cast<float>(cfg_.identity_prior_probability));
            }
            cost = bit_flip_cost(hard_bit, log_odds);
          }
          int j = 0;
          while (j < w.pool_size && w.flip_cost[j] <= cost) ++j;
          if (j >= w.pool_limit) continue;
          if (w.pool_size < w.pool_limit) ++w.pool_size;
          for (int h = w.pool_size - 1; h > j; --h) {
            w.flip_cost[h] = w.flip_cost[h - 1];
            w.bit[h] = w.bit[h - 1];
          }
          w.flip_cost[j] = cost;
          w.bit[j] = i;
        }
      }
      // Remember the most promising phase that failed, for step 3b.
      if (!Retry && score == 0 && signal - quiet > seq_quality) {
        seq_quality = signal - quiet;
        seq_phase = p;
      }
      if (score == 0) {
        if (unknown) saw_unknown_address = true;
        return;
      }
      float margin = 0.0f;
      for (int i = 0; i < bits; ++i) margin += std::fabs(cv[kPreambleChips + 2 * i] - cv[kPreambleChips + 2 * i + 1]);
      margin /= static_cast<float>(bits) * signal * chip_len;
      if (score > best.score || (score == best.score && score > 0 && margin > best.margin)) {
        best.score = score;
        best.margin = margin;
        best.phase = p;
        best.signal = signal;
        best.preamble_quality = signal - quiet;
        std::memcpy(best.bytes, bytes, sizeof bytes);
        best.bits = bits;
        best.icao = icao;
        best.corrected = corrected;
      }
    };
    for (int p = 0; p < im.phases; ++p) scan_phase.operator()<false>(p);
    if (!any_preamble) {
      // Loose candidates: the gate opened but no phase passed step 2. A
      // weaker preamble test (mean pulse / noise and / quiet parts) picks
      // the phase.
      if (coh_on && cfg_.coherent_loose && !im.pending.active && !repair_tail) {
        int bp = -1;
        float bs = 0.0f;
        for (int p = 0; p < im.phases; ++p) {
          float psum = 0.0f, qsum = 0.0f;
          for (int c : kPulseChips) psum += im.chip(m, t, p, c);
          const float sig = psum / (4.0f * chip_len);
          if (sig < static_cast<float>(cfg_.coherent_loose_ratio) * noise || !(sig > bs)) continue;
          for (int c : kQuietChips) qsum += im.chip(m, t, p, c);
          if (sig < static_cast<float>(cfg_.coherent_loose_ratio) * qsum / (12.0f * chip_len)) continue;
          bs = sig;
          bp = p;
        }
        if (bp >= 0) try_coherent(im.phase_offsets[static_cast<std::size_t>(bp)], repair_tail);
      }
      continue;
    }
    ++stats_.preambles;
    // Step 3b: no phase gave a valid frame. Run the sequence detector once,
    // on the failed phase with the clearest preamble (pulses over quiet),
    // for both frame lengths. It accepts only clean CRCs and known
    // Address/Parity addresses (not DF11 interrogator codes or fixed bits:
    // it sees many more candidates than frames, and those would let
    // near-misses through).
    if (best.score == 0 && seq_phase >= 0 && cfg_.sequence_detector) {
      std::uint8_t seq112[14], seq56[14];
      const int run = fits(112) ? 112 : (fits(56) ? 56 : 0);
      if (run > 0 && im.detect_sequence(m + t, seq_phase, run, run == 112 ? seq112 : seq56, run == 112 ? seq56 : nullptr)) {
        for (int nbits : {112, 56}) {
          if (nbits > run) continue;
          std::uint8_t* seq = nbits == 112 ? seq112 : seq56;
          const unsigned sdf = seq[0] >> 3;
          if (!supported_df(sdf) || (sdf >= 16 ? 112 : 56) != nbits) continue;
          const std::uint32_t syn = modes::crc24_syndrome(seq, static_cast<std::size_t>(nbits / 8));
          int sc = 0;
          std::uint32_t sicao = syn;
          if (sdf == 17 || sdf == 18 || sdf == 11) {
            sicao = std::uint32_t{seq[1]} << 16 | std::uint32_t{seq[2]} << 8 | seq[3];
            if (syn == 0) sc = 4;
          } else if (!repair_tail && im.addresses.contains(syn, base_ + static_cast<std::uint64_t>(t), im.ttl)) {
            sc = 1;
          }
          if (sc > 0) {
            best.score = sc;
            best.phase = seq_phase;
            std::memcpy(best.bytes, seq, 14);
            best.bits = nbits;
            best.icao = sicao;
            best.corrected = -1;
            best.margin = 0.0f;
            ++stats_.sequence_decoded;
            break;
          }
        }
      }
    }
    // Let a better preamble on the primary grid within the next
    // microsecond take precedence over a recovery attempt here.
    auto later_fits_better = [&](float quality) {
      const auto ahead = static_cast<std::ptrdiff_t>(std::ceil(spu_));
      for (std::ptrdiff_t dt = 1; dt <= ahead; ++dt) {
        for (int p = 0; p < im.phases; ++p) {
          float psum = 0.0f, qsum = 0.0f;
          for (int c : kPulseChips) psum += im.chip(m, t + dt, p, c);
          for (int c : kQuietChips) qsum += im.chip(m, t + dt, p, c);
          if (psum / (4.0f * chip_len) - qsum / 12.0f > quality) return true;
        }
      }
      return false;
    };
    // Weak-bit flips: the failed phases, clearest preamble first; the
    // ranked bits alone, then pairs from the confidence pool. Accepted only
    // for a known address (see DemodConfig::weak_bits).
    if (best.score == 0 && n_weak > 0) {
      for (int a = 1; a < n_weak; ++a) {
        for (int b = a; b > 0 && weak[b].quality > weak[b - 1].quality; --b) std::swap(weak[b], weak[b - 1]);
      }
      // A start one or two samples before the true one often reads two
      // bits wrong, one where no flip reaches (format bits, DF11's last
      // seven); a flip there would take the frame away from the start that
      // reads it right, or give it a wrong interrogator code. So flips are
      // tried only where the preamble fits best: if a start within the
      // next microsecond fits better, that start reads the frame (and
      // flips there if it must).
      if (later_fits_better(weak[0].quality)) n_weak = 0;
      const std::uint64_t now = base_ + static_cast<std::uint64_t>(t);
      const bool rank_legacy = cfg_.kalman_repair_rank && !cfg_.kalman_repair_fallback;
      float chosen_kalman_cost = std::numeric_limits<float>::infinity();
      Best fallback;
      float fallback_cost = std::numeric_limits<float>::infinity();
      const auto set_weak = [](Best& selected, const Weak& weak_phase, const std::uint8_t* bytes,
                               std::uint32_t addr, int first, int second, bool extended) {
        selected.score = 2;
        selected.phase = weak_phase.phase;
        selected.signal = weak_phase.signal;
        std::memcpy(selected.bytes, bytes, sizeof selected.bytes);
        selected.bits = weak_phase.bits;
        selected.icao = addr;
        selected.corrected = -1;
        selected.flipped[0] = first;
        selected.flipped[1] = second;
        selected.position_repaired = extended;
        selected.margin = 0.0f;
      };
      for (int k = 0; k < n_weak; ++k) {
        if (best.score != 0 && (!best.position_repaired ||
            (!rank_legacy && !cfg_.position_repair_observer))) break;
        Weak& w = weak[k];
        const std::uint32_t* tab = w.bits == 56 ? im.syn56 : im.syn112;
        const unsigned wdf = w.bytes[0] >> 3;
        // Search in ascending margin cost. With a two-bit pool, retain the
        // original priority: weakest single, second single, then the pair.
        float best_cost = 1e30f;
        bool baseline_found = false;
        bool chosen_extended = false;
        bool chosen_scored = false;
        int chosen0 = -1, chosen1 = -1;
        std::uint32_t chosen_addr = 0;
        std::uint8_t chosen_bytes[14] = {};
        const int candidates = (cfg_.weak_pool == 2 && cfg_.weak_bits == 1 && !w.position ? 1 : w.pool_size) +
            (cfg_.weak_bits == 2 || w.position ? w.pool_size * (w.pool_size - 1) / 2 : 0);
        int pair_first = 0, pair_second = 1;
        for (int c = 0; c < candidates; ++c) {
          const bool pair = c >= w.pool_size;
          const int a = pair ? pair_first : c;
          const int b = pair ? pair_second : -1;
          if (pair && ++pair_second == w.pool_size) {
            ++pair_first;
            pair_second = pair_first + 1;
          }
          const int f0 = w.bit[a];
          const int f1 = b >= 0 ? w.bit[b] : -1;
          const bool extended = a >= cfg_.weak_pool || b >= cfg_.weak_pool ||
                                (b >= 0 && cfg_.weak_bits < 2);
          const bool fallback_candidate = cfg_.kalman_repair_fallback && (a >= 16 || b >= 16);
          if (extended && (baseline_found || w.position == nullptr)) continue;
          const float cost = w.flip_cost[a] + (b >= 0 ? w.flip_cost[b] : 0.0f);
          if (extended && cost > 12.0f) continue;  // require RF support as well as a plausible track
          if (!fallback_candidate && cost >= best_cost && (extended || baseline_found) &&
              !(extended && cfg_.position_repair_observer)) continue;
          const std::uint32_t syn = w.syn ^ tab[f0] ^ (f1 >= 0 ? tab[f1] : 0u);
          if (extended && syn != 0) continue;  // The extended path only considers DF17.
          std::uint8_t fb[14];
          std::memcpy(fb, w.bytes, sizeof fb);
          fb[f0 / 8] = static_cast<std::uint8_t>(fb[f0 / 8] ^ (0x80u >> (f0 % 8)));
          if (f1 >= 0) {
            fb[f1 / 8] = static_cast<std::uint8_t>(fb[f1 / 8] ^ (0x80u >> (f1 % 8)));
          }
          std::uint32_t addr = syn;
          bool ok = false;
          if (wdf == 17 || wdf == 18 || wdf == 11) {
            addr = std::uint32_t{fb[1]} << 16 | std::uint32_t{fb[2]} << 8 | fb[3];
            ok = syn == 0 && im.addresses.contains(addr, now, im.ttl);
          } else {
            ok = im.addresses.contains(syn, now, im.ttl);
          }
          if (!ok) continue;
          float ranked_cost = cost;
          bool scored = false;
          if (extended) {
            if (addr != w.raw_icao) continue;  // The reference belongs to the original address.
            const auto p = w.position->penalty(fb, now, cfg_.sample_rate_hz);
            if (!p) continue;
            double penalty = *p;
            const bool apply_veto = cfg_.kalman_repair_nis_max > 0.0 &&
                                   (!cfg_.kalman_repair_fallback || fallback_candidate);
            if (apply_veto || rank_legacy || cfg_.position_repair_observer) {
              const auto* prior = im.addresses.kalman(addr);
              const auto reference = w.position->reference(now, cfg_.sample_rate_hz);
              const auto position = reference ? PositionPrior::local_candidate(fb, reference->position) : std::nullopt;
              const auto score = prior && position ? prior->innovation(*position, now, cfg_.sample_rate_hz) : std::nullopt;
              if (cfg_.position_repair_observer && score) {
                PositionRepairCandidate candidate{now, {}, {f0, f1}, w.phase, reference->age_s, score->east_m,
                    score->north_m, score->forecast_variance_m2, score->measurement_variance_m2,
                    score->squared, cost, *p};
                std::memcpy(candidate.bytes, fb, sizeof fb);
                cfg_.position_repair_observer(cfg_.position_repair_context, candidate);
              }
              if (apply_veto && (!score || score->squared > cfg_.kalman_repair_nis_max)) continue;
              if ((rank_legacy || fallback_candidate) && score) {
                penalty = 0.5 * score->squared;
                scored = true;
              }
            }
            ranked_cost += static_cast<float>(penalty);
            if (fallback_candidate) {
              if (scored && ranked_cost < fallback_cost && (fallback.score == 0 || addr == fallback.icao)) {
                set_weak(fallback, w, fb, addr, f0, f1, true);
                fallback_cost = ranked_cost;
              }
              continue;
            }
          } else if (!baseline_found) {
            // Existing eight-bit search has priority even if an extended
            // candidate was encountered earlier in the enumeration.
            baseline_found = true;
            best_cost = 1e30f;
          }
          if (ranked_cost >= best_cost) continue;
          best_cost = ranked_cost;
          chosen0 = f0;
          chosen1 = f1;
          chosen_addr = addr;
          chosen_extended = extended;
          chosen_scored = scored;
          std::memcpy(chosen_bytes, fb, sizeof fb);
        }
        const bool better_extended = rank_legacy && best.position_repaired && chosen_extended &&
            chosen_scored && chosen_addr == best.icao && best_cost < chosen_kalman_cost;
        if (chosen0 >= 0 && (best.score == 0 || better_extended)) {
          set_weak(best, w, chosen_bytes, chosen_addr, chosen0, chosen1, chosen_extended);
          chosen_kalman_cost = chosen_scored ? best_cost : -std::numeric_limits<float>::infinity();
        }
      }
      if (best.score == 0 && fallback.score != 0) best = fallback;
    }
    if (best.score == 0 && cfg_.timing_retry && static_cast<std::size_t>(im.phases) < im.phase_offsets.size()) {
      ++stats_.timing_retries;
      for (int p = im.phases; p < static_cast<int>(im.phase_offsets.size()); ++p) scan_phase.operator()<true>(p);
      if (best.score == 0 && cfg_.sequence_detector && retry_seq_phase >= 0 && retry_seq_quality > seq_quality) {
        std::uint8_t bytes[14];
        if (im.detect_sequence(m + t, retry_seq_phase, 112, bytes, nullptr)) {
          const unsigned df = bytes[0] >> 3;
          if ((df == 17 || df == 18) && modes::crc24_syndrome(bytes, 14) == 0) {
            best.score = 4;
            best.phase = retry_seq_phase;
            best.preamble_quality = retry_seq_quality;
            best.bits = 112;
            best.icao = std::uint32_t{bytes[1]} << 16 | std::uint32_t{bytes[2]} << 8 | bytes[3];
            std::memcpy(best.bytes, bytes, sizeof bytes);
          }
        }
      }
      if (best.score != 0 && later_fits_better(best.preamble_quality)) best.score = 0;
    }
    if (best.score == 0) {
      ++stats_.bad_crc;
      if (saw_unknown_address) ++stats_.unknown_address;
      if (saw_fix_unknown) ++stats_.fix_unknown;
        // Step 7: carrier-aided detection of a known aircraft's reply.
      if (coh_on && seq_phase >= 0) try_coherent(im.phase_offsets[static_cast<std::size_t>(seq_phase)], repair_tail);
      continue;
    }

    // Step 5: timing. A matched filter: for a trial start the expected
    // magnitude of every sample is e_k = sum over chips of sign * (overlap
    // of the chip with the sample), and the score is <m, e> / |e|. Signs:
    // data chips +-1 from the bits, preamble pulses +1 and the four quiet
    // chips right after them -1, so the template sums to zero and the noise
    // floor drops out; dividing by |e| removes the dependence of |e| on the
    // sampling phase, so the peak sits at the true start. Trial starts on a
    // 0.1-sample grid within +-0.3 samples of the winning phase, then a
    // parabola through the peak. All positions are relative to t, so the
    // result does not depend on where t sits in the buffer.
    const float* mt = m + t;
    const bool recovered_timing = best.phase >= im.phases;
    const double rel0 = im.phase_offsets[static_cast<std::size_t>(best.phase)];
    const int nchips = kPreambleChips + 2 * best.bits;
    std::int8_t sign[kMaxChips] = {};
    for (int c : kPulseChips) sign[c] = 1;
    for (int c : {1, 3, 8, 10}) sign[c] = -1;
    for (int i = 0; i < best.bits; ++i) {
      const bool one = (best.bytes[i / 8] >> (7 - i % 8)) & 1;
      sign[kPreambleChips + 2 * i] = one ? 1 : -1;
      sign[kPreambleChips + 2 * i + 1] = one ? -1 : 1;
    }
    // 0.04 us steps (0.096 samples at 2.4 MS/s) up to +-0.5 us: at high
    // rates the first passing phase can be more than a sample early.
    const double kStep = kClimbStepUs * spu_;
    constexpr int kMaxSteps = kClimbSteps;
    const std::ptrdiff_t off = im.back;  // e[k + off] holds sample k (k >= -back)
    const double h = spu_ / 2;
    std::vector<double>& e = im.templ;
    const int chip_span = static_cast<int>(std::floor(h)) + 2;
    // Score <m, e> / |e| and amplitude 2 <m, e> / |e|^2 (m ~ A/2 e + const).
    auto evaluate = [&](double rel, double& amp) {
      // Samples k (relative to t) cover [k - 0.5, k + 0.5); stored at e[k + off].
      const auto k_lo = static_cast<std::ptrdiff_t>(std::floor(rel + 0.5)) - 1;
      const auto k_hi = static_cast<std::ptrdiff_t>(std::floor(rel + nchips * h + 0.5)) + 1;
      // The margins (back, need, templ's size) cover the climb's reach; a
      // trial outside them would touch memory it must not, so it never wins.
      if (k_lo + off < 0 || k_lo < -static_cast<std::ptrdiff_t>(t) ||
          static_cast<std::size_t>(k_hi + off + 1) > im.templ_limit || t + k_hi >= static_cast<std::ptrdiff_t>(valid_) + static_cast<std::ptrdiff_t>(final ? im.need + 8 : 0)) {
        amp = 0.0;
        return -std::numeric_limits<double>::infinity();
      }
      std::fill(e.begin() + (k_lo + off), e.begin() + (k_hi + off + 1), 0.0);
      // Every chip covers at most floor(h) + 2 samples: a fixed number of
      // trials per chip (no unpredictable loop exit), the samples the loop
      // would not have reached or with no overlap getting + 0.0, which
      // leaves them unchanged (they are never -0.0: they start at +0.0 and
      // only nonzero overlaps are added).
      for (int c = 0; c < nchips; ++c) {
        if (sign[c] == 0) continue;
        const double a = rel + c * h, bnd = a + h;
        const auto k0 = static_cast<std::ptrdiff_t>(std::floor(a + 0.5));
        const double sg = sign[c];
        for (int j = 0; j < chip_span; ++j) {
          const std::ptrdiff_t k = k0 + j;
          const double ov = std::min(bnd, static_cast<double>(k) + 0.5) - std::max(a, static_cast<double>(k) - 0.5);
          // (ov > 0 implies k - 0.5 < bnd, the old loop's condition.)
          e[static_cast<std::size_t>(k + off)] += ov > 0 ? sg * ov : 0.0;
        }
      }
      double dot = 0.0, norm = 0.0;
      for (std::ptrdiff_t k = k_lo; k <= k_hi; ++k) {
        const double v = e[static_cast<std::size_t>(k + off)];
        dot += static_cast<double>(mt[k]) * v;
        norm += v * v;
      }
      amp = norm > 0 ? 2.0 * dot / norm : 0.0;
      return norm > 0 ? dot / std::sqrt(norm) : 0.0;
    };
    // Hill climb from the winning phase in 0.04 us steps (the first
    // position whose phase passes is not always the closest one), then a
    // parabola through the peak and its neighbours.
    // Each trial is evaluated once: a step reuses the neighbour it moves to
    // (score and amplitude) and evaluates only the new one beyond it.
    double amp_c = 0.0, amp_m = 0.0, amp_p = 0.0;
    int jc = 0;
    double yc = evaluate(rel0, amp_c);
    double ym = evaluate(rel0 - kStep, amp_m);
    double yp = evaluate(rel0 + kStep, amp_p);
    const int dir = yp > yc ? 1 : (ym > yc ? -1 : 0);
    while (dir != 0 && std::abs(jc) < kMaxSteps) {
      const double ahead = dir > 0 ? yp : ym;
      if (!(ahead > yc)) break;
      jc += dir;
      if (dir > 0) {
        ym = yc;
        amp_m = amp_c;
        yc = yp;
        amp_c = amp_p;
        yp = evaluate(rel0 + (jc + 1) * kStep, amp_p);
      } else {
        yp = yc;
        amp_p = amp_c;
        yc = ym;
        amp_c = amp_m;
        ym = evaluate(rel0 + (jc - 1) * kStep, amp_m);
      }
    }
    double rel_best = rel0 + jc * kStep;
    {
      const double den = ym - 2 * yc + yp;
      // yc is not below its neighbours, so the vertex lies within half a step.
      if (den < 0 && yc >= ym && yc >= yp) rel_best += kStep * std::clamp(0.5 * (ym - yp) / den, -0.5, 0.5);
    }
    double amplitude = amp_c;
    const double s_best = static_cast<double>(t) + rel_best;

    // Step 6: first arrival. A preamble that failed shortly before this
    // frame may be its direct path, garbled by this copy (the echo). Where
    // this copy has no pulse, the samples hold the direct path alone (and
    // noise): compare them with the pulses this frame's bits give the
    // direct path (preamble and data half-bits that carry a pulse = 1, the
    // rest 0) by their correlation coefficient. Before the echo begins that
    // is every sample, after it about half, so the test sees the direct
    // path's data bits for any delay; another reply's preamble that failed
    // there has other bits and does not match. The earliest match is the
    // first arrival.
    double rel_out = rel_best;
    double echo_delay = 0.0;
    if (im.hist > 0) {
      const double min_delay = 2 * h;  // 1 us; this copy's pulses are left out, so it never matches itself
      const double max_delay = cfg_.first_arrival_us * spu_;
      std::vector<double>& fe = im.fa_templ;
      std::vector<double>& echo = im.fa_echo;
      // Samples relative to t from k_base on; this copy's pulse overlaps.
      const auto k_base = static_cast<std::ptrdiff_t>(std::floor(rel_best - max_delay - (kMaxSteps + 1) * kStep)) - 2;
      const auto k_end = static_cast<std::ptrdiff_t>(std::floor(rel_best + nchips * h + 0.5)) + 1;  // exclusive
      auto pulses_into = [&](std::vector<double>& v, double rel, std::ptrdiff_t lo, std::ptrdiff_t hi, int upto) {
        std::fill(v.begin() + (lo - k_base), v.begin() + (hi - k_base), 0.0);
        for (int c = 0; c < upto; ++c) {
          if (sign[c] <= 0) continue;
          const double a = rel + c * h, bnd = a + h;
          for (auto k = static_cast<std::ptrdiff_t>(std::floor(a + 0.5)); k < hi && static_cast<double>(k) - 0.5 < bnd; ++k) {
            const double ov = std::min(bnd, static_cast<double>(k) + 0.5) - std::max(a, static_cast<double>(k) - 0.5);
            if (ov > 0 && k >= lo) v[static_cast<std::size_t>(k - k_base)] += ov;
          }
        }
      };
      const bool room = t + k_base >= 0 && static_cast<std::size_t>(k_end - k_base) <= echo.size();
      if (room) pulses_into(echo, rel_best, k_base, k_end, nchips);
      // Correlation coefficient for a direct-path start rel, and the
      // direct path's amplitude (least-squares slope).
      auto direct = [&](double rel, double& amp, int upto) {
        amp = 0.0;
        const auto lo = std::max(k_base, static_cast<std::ptrdiff_t>(std::floor(rel + 0.5)) - 1);
        const auto hi = std::min(k_end, static_cast<std::ptrdiff_t>(std::floor(rel + upto * h + 0.5)) + 1);
        if (hi <= lo) return -1.0;
        pulses_into(fe, rel, lo, hi, upto);
        double n = 0, sx = 0, se = 0, sxx = 0, see = 0, sxe = 0;
        for (std::ptrdiff_t k = lo; k < hi; ++k) {
          const auto u = static_cast<std::size_t>(k - k_base);
          if (echo[u] > 0) continue;
          const auto x = static_cast<double>(mt[k]);
          const double v = fe[u];
          n += 1;
          sx += x;
          se += v;
          sxx += x * x;
          see += v * v;
          sxe += x * v;
        }
        const double vx = n * sxx - sx * sx, ve = n * see - se * se;
        if (!(vx > 0 && ve > 0)) return -1.0;
        const double cov = n * sxe - sx * se;
        amp = cov / ve;
        return cov / std::sqrt(vx * ve);
      };
      // A cheap test first: the samples at the centres of the preamble's
      // pulses (those this copy leaves free, at least two) must carry at
      // least half the weakest acceptable pulse. Per sample: 2 = under this
      // copy's pulses, 1 = that strong, 0 = not.
      const double pulse_floor = 0.5 * static_cast<double>(min_signal);
      std::uint8_t* code = im.fa_code.data();
      if (room) {
        for (std::ptrdiff_t k = k_base; k < k_end; ++k) {
          const auto u = static_cast<std::size_t>(k - k_base);
          code[u] = echo[u] > 0 ? 2 : (static_cast<double>(mt[k]) >= pulse_floor ? 1 : 0);
        }
      }
      double best_rel = 0.0, best_amp = 0.0;
      bool found = false;
      // Starts from the earliest on, every half sample: the first that
      // matches over the preamble (cheap) and then over the whole frame.
      // Start i is r0 + i / 2: its pulse centres fall on samples i / 2 +
      // kof[i % 2][pulse] (integers only in the loop).
      const double r0 = std::ceil((rel_best - max_delay) * 2.0) / 2.0;
      std::ptrdiff_t kof[2][4];
      for (int par = 0; par < 2; ++par) {
        for (int q = 0; q < 4; ++q) {
          kof[par][q] = static_cast<std::ptrdiff_t>(std::floor(r0 + 0.5 * par + (kPulseChips[q] + 0.5) * h + 0.5));
        }
      }
      auto pulses_there = [&](std::ptrdiff_t i) {
        int free = 0;
        const std::ptrdiff_t j = i >> 1;
        const std::ptrdiff_t* ko = kof[i & 1];
        for (int q = 0; q < 4; ++q) {
          const std::ptrdiff_t k = j + ko[q];
          if (k < k_base || k >= k_end) continue;
          const std::uint8_t cd = code[static_cast<std::size_t>(k - k_base)];
          if (cd == 2) continue;
          if (cd == 0) return false;
          ++free;
        }
        return free >= 2;
      };
      // Not before the previous frame (frame times stay in order).
      const double floor_rel = im.last_pos - static_cast<double>(base_ + static_cast<std::uint64_t>(t));
      const double last_rel = rel_best - min_delay;
      // Gate runs that reach into the window, earliest first. A start in
      // [p, p + 1) opens the gate at p (or a neighbour).
      const double abs_t = static_cast<double>(base_ + static_cast<std::uint64_t>(t));
      std::size_t first_run = im.gate_runs_n;
      while (first_run > 0 && im.gate_runs_n - first_run < Impl::kGateRuns &&
             static_cast<double>(im.gate_runs[(first_run - 1) % Impl::kGateRuns].hi) + 1.5 - abs_t >= r0) {
        --first_run;
      }
      std::ptrdiff_t i_next = 0;  // starts below it were tried already
      for (std::size_t ri = first_run; room && !found && ri < im.gate_runs_n; ++ri) {
        const Impl::GateRun& run = im.gate_runs[ri % Impl::kGateRuns];
        const double lo_rel = static_cast<double>(run.lo) - abs_t - 1.0;
        const double hi_rel = static_cast<double>(run.hi) - abs_t + 1.5;
        if (lo_rel > last_rel) break;
        const auto i_lo = std::max(i_next, static_cast<std::ptrdiff_t>(std::ceil((lo_rel - r0) * 2.0)));
        const auto i_hi = static_cast<std::ptrdiff_t>(std::floor((hi_rel - r0) * 2.0));
        for (std::ptrdiff_t i = i_lo; i <= i_hi; ++i) {
        i_next = i + 1;
        const double rel_c = r0 + 0.5 * static_cast<double>(i);
        if (rel_c > last_rel) break;
        if (rel_c <= floor_rel + 1.0) continue;
        double a0 = 0.0;
        if (!pulses_there(i) || !(direct(rel_c, a0, kPreambleChips) >= cfg_.first_arrival_match)) continue;
        const double y0 = direct(rel_c, a0, nchips);
        if (!(y0 >= cfg_.first_arrival_match) || !(a0 >= static_cast<double>(min_signal))) continue;
        // Climb as in step 5 for the time.
        int jb = 0;
        double yb = y0, ab = a0;
        for (int sweep : {1, -1}) {
          for (int j = sweep; std::abs(j) <= kMaxSteps; j += sweep) {
            double aj = 0.0;
            const double yj = direct(rel_c + j * kStep, aj, nchips);
            if (!(yj > yb)) break;
            yb = yj;
            ab = aj;
            jb = j;
          }
          if (jb != 0) break;
        }
        double rel_d = rel_c + jb * kStep;
        {
          double am_ = 0.0, ap_ = 0.0;
          const double ym2 = direct(rel_d - kStep, am_, nchips), yp2 = direct(rel_d + kStep, ap_, nchips);
          const double den = ym2 - 2 * yb + yp2;
          if (den < 0 && yb >= ym2 && yb >= yp2) rel_d += kStep * std::clamp(0.5 * (ym2 - yp2) / den, -0.5, 0.5);
        }
        if (rel_best - rel_d < min_delay || rel_best - rel_d > max_delay || rel_d <= floor_rel) continue;
        found = true;
        best_rel = rel_d;
        best_amp = ab;
        break;
        }
      }
      if (found) {
        echo_delay = (rel_best - best_rel) / spu_;
        rel_out = best_rel;
        amplitude = best_amp;
      }
    }
    const double pos_out = static_cast<double>(base_ + static_cast<std::uint64_t>(t)) + rel_out;

    // A frame held by the coherent step: one the magnitude path decoded
    // within 3 samples replaces it; one more than 3 samples later is
    // emitted after it.
    if (coh_on && im.pending.active) {
      const double dp = pos_out - im.pending.f.sample_pos;
      if (std::fabs(dp) <= 3.0) {
        im.pending.active = false;
        ++stats_.coherent_superseded;
      } else if (dp > 3.0) {
        emit_pending();
      }
    }
    // A copy of a recent frame (an echo longer than the frame) is dropped.
    const bool duplicate = im.duplicate(cfg_, spu_, pos_out, best.bits, best.bytes, recovered_timing);

    if (duplicate) {
      ++stats_.duplicates;
    } else {
      if (n_out_ == out_.size()) break;  // cannot happen: out_ is sized for the block
      DemodFrame& f = out_[n_out_++];
      std::memcpy(f.bytes, best.bytes, 14);
      f.len = static_cast<std::uint8_t>(best.bits / 8);
      f.df = static_cast<std::uint8_t>(best.bytes[0] >> 3);
      f.icao = best.icao;
      f.sample_pos = pos_out;
      f.echo_delay_us = static_cast<float>(echo_delay);
      f.signal = static_cast<float>(amplitude);
      f.noise = noise;
      f.snr_db = noise > 0 && amplitude > 0 ? 20.0f * std::log10(static_cast<float>(amplitude) / noise) : 99.0f;
      f.margin = best.margin;
      f.corrected_bit = static_cast<std::int8_t>(best.corrected);
      f.flipped_bits[0] = static_cast<std::int8_t>(best.flipped[0]);
      f.flipped_bits[1] = static_cast<std::int8_t>(best.flipped[1]);
      f.position_repaired = best.position_repaired;
      f.coherent_level = -1;
      if (best.flipped[0] >= 0) ++stats_.weak_flipped;
      if (recovered_timing) ++stats_.timing_recovered;
      ++stats_.frames;
      ++stats_.by_df[f.df];
      if (best.corrected >= 0) ++stats_.corrected;
      if (echo_delay > 0) ++stats_.retimed;
      im.last_pos = pos_out;
      if (coh_on) im.coh->observe(f, im.cbuf.data(), base_, coh_n, stats_);
    }
    // A verified DF11/17/18 address makes Address/Parity replies from it
    // acceptable; a repaired or flipped frame (score 2) never does.
    // Let the primary scan inspect following preambles, with its address
    // cache unaffected by the retry.
    if (recovered_timing) continue;
    if (best.score >= 3) {
      const std::uint64_t now = base_ + static_cast<std::uint64_t>(t);
      im.addresses.add(best.icao, now);
      if (best.score == 4 && best.bytes[0] >> 3 == 17) {
        const std::uint8_t tc = best.bytes[4] >> 3;
        if (tc >= 1 && tc <= 4) im.addresses.remember_identity(best.icao, best.bytes, now);
        if (cfg_.track_position_prior && ((tc >= 9 && tc <= 18) || (tc >= 20 && tc <= 22)))
          im.addresses.remember_position(best.icao, best.bytes, now, cfg_.sample_rate_hz);
        if (tc == 19) im.addresses.remember_velocity(best.icao, best.bytes, now, cfg_.sample_rate_hz);
      }
    }
    // Resume shortly before the message's end: the next reply's preamble
    // may overlap its last microseconds (a busy channel). Less than the
    // shortest message, so the same message is never found twice.
    const double frame_end = s_best + nchips * spu_ / 2;
    double resume = frame_end - cfg_.resume_overlap_us * spu_;
    // A short or long weak-bit repair may cover another reply's preamble.
    // Only full CRC matches may start before the usual resume point.
    if (best.flipped[0] >= 0 && cfg_.resume_overlap_us > 0.0 &&
        cfg_.resume_overlap_us < kWeakRepairOverlapUs) {
      im.repair_tail_clean_until = base_ + static_cast<std::uint64_t>(std::floor(resume));
      resume = frame_end - kWeakRepairOverlapUs * spu_;
    }
    t = std::max(t, static_cast<std::ptrdiff_t>(std::floor(resume)) - 1);
  }
  // A held coherent frame the scan has passed (or every frame, at the end).
  if (im.pending.active &&
      (final || static_cast<double>(base_ + static_cast<std::uint64_t>(std::max<std::ptrdiff_t>(t, 0))) >
                    im.pending.f.sample_pos + 5.0)) {
    emit_pending();
  }
  if (t < im.back) t = im.back;
  // Mode A/C over the same samples (merges its replies into out_).
  const std::ptrdiff_t ac_keep = ac_ ? scan_mode_ac(final, end) : valid;

  // Keep the samples the next scan needs.
  const std::ptrdiff_t keep_from = final ? valid : std::min({t - im.keep_back, valid, ac_keep});
  next_ = base_ + static_cast<std::uint64_t>(std::max<std::ptrdiff_t>(t, 0));
  if (keep_from > 0) {
    const std::size_t keep = valid_ - static_cast<std::size_t>(keep_from);
    std::memmove(buf.data(), buf.data() + keep_from, keep * sizeof(float));
    if (im.coh) {
      std::memmove(im.cbuf.data(), im.cbuf.data() + 2 * keep_from, 2 * keep * sizeof(float));
    }
    base_ += static_cast<std::uint64_t>(keep_from);
    valid_ = keep;
  }
}

std::size_t to_beast(const DemodFrame& f, double sample_rate_hz, std::vector<std::uint8_t>& out) {
  const std::size_t before = out.size();
  out.push_back(0x1A);
  out.push_back(f.len == 2 ? '1' : f.len == 7 ? '2' : '3');
  std::uint8_t body[7 + 14];
  // Mode A/C: the time of F2 (readsb, Beast).
  const double at = f.len == 2 ? f.sample_pos + modes::kModeAcF2Us * sample_rate_hz / 1e6 : f.sample_pos;
  const double ts_d = std::max(0.0, at) * 12e6 / sample_rate_hz;
  const auto ts = static_cast<std::uint64_t>(std::llround(ts_d)) & 0xFFFFFFFFFFFFull;
  for (int i = 0; i < 6; ++i) body[i] = static_cast<std::uint8_t>(ts >> (40 - 8 * i));
  body[6] = static_cast<std::uint8_t>(std::clamp(std::lround(f.signal * 255.0f), 0L, 255L));
  std::memcpy(body + 7, f.bytes, f.len);
  for (std::size_t i = 0; i < 7u + f.len; ++i) {
    out.push_back(body[i]);
    if (body[i] == 0x1A) out.push_back(0x1A);
  }
  return out.size() - before;
}

}  // namespace adsb::demod
