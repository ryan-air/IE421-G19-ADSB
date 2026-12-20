#pragma once
// Inline carrier-aided detection (DemodConfig::coherent_level): the
// streaming form of the offline tool adsb-coherent, used by the
// Demodulator. Internal to the demodulator (src/demod).
//
// Model, from past frames only (causal): for every aircraft that sent a
// clean DF17 or DF11 (no repair, no flips), its address, the CA fields of
// both formats (most frequent so far), the DF11 interrogator codes it used
// at least twice, and its carrier: the median of its last 9 carrier
// estimates (CarrierEstimator, coherence > 0.6). An aircraft is searched
// once it has min_estimates estimates and while its last frame (any format)
// is at most window_s old.
//
// attempt(): at a candidate start where the magnitude path found a
// preamble but no frame, the preamble + 32-bit header templates of every
// searched aircraft are screened (coherent::HeaderBank), and survivors are
// decoded (coherent::Decoder) exactly as the offline tool does; the frame
// with the lowest acceptance level (then the largest detection statistic)
// at or below the configured level wins. Nothing allocates after
// construction.

#include <algorithm>
#include <bitset>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <vector>

#include "adsb/demod/carrier.hpp"
#include "adsb/demod/coherent.hpp"
#include "adsb/demod/demod.hpp"
#include "adsb/modes/crc24.hpp"

namespace adsb::demod::detail {

class CoherentStep {
 public:
  static constexpr int kEstimates = 9;  // carrier estimates per aircraft (median of these)

  CoherentStep(const DemodConfig& cfg, double spu)
      : cfg_(cfg), spu_(spu), cap_(static_cast<std::size_t>(cfg.coherent_max_aircraft)),
        tail_(static_cast<std::size_t>(std::ceil(125.0 * spu)) + 16), len_(tail_ + 16),
        span_(static_cast<std::size_t>(130.0 * spu) + 16), est_(carrier_config(cfg)), ac_(cap_),
        bank_(2 * cap_), pass_(2 * cap_), tmpl_ac_(2 * cap_), tmpl_df_(2 * cap_), y_(len_), yl_(len_),
        ph_(cap_ * len_) {
    active_.reserve(cap_);
    scratch_.reserve(cap_);
    decoder_.reserve(len_);
    dopt_.t_min = cfg.coherent_t_min;
    dopt_.rho_min = cfg.coherent_rho_min;
    dopt_.chase_pool = cfg.coherent_chase_pool;
    window_ = static_cast<std::uint64_t>(cfg.coherent_window_s * cfg.sample_rate_hz);
  }

  // Samples a candidate at buffer index s reads after s (and 8 before), and
  // a carrier estimate after a frame's start.
  [[nodiscard]] std::ptrdiff_t need_after() const noexcept {
    return static_cast<std::ptrdiff_t>(std::max(len_, span_) + 16);
  }
  static constexpr std::ptrdiff_t kNeedBefore = 16;

  // A frame the magnitude path emitted. iq: interleaved samples of buffer
  // indices [0, n), index 0 = absolute sample `base`.
  void observe(const DemodFrame& f, const float* iq, std::uint64_t base, std::size_t n, DemodStats& st) {
    if (f.len < 7) return;
    const auto pos = static_cast<std::uint64_t>(std::max(0.0, f.sample_pos));
    const bool fmt = f.df == 17 || f.df == 11;
    const bool clean = fmt && f.corrected_bit < 0 && f.flipped_bits[0] < 0 && !f.position_repaired;
    std::uint32_t syn = 0;
    if (clean && f.df == 11) syn = modes::crc24_syndrome(f.bytes, 7);
    const bool model = clean && (f.df == 17 || syn < 80);
    const std::uint32_t icao = model ? (std::uint32_t{f.bytes[1]} << 16 | std::uint32_t{f.bytes[2]} << 8 | f.bytes[3])
                                     : f.icao;
    Ac* a = find(icao);
    if (a == nullptr) {
      if (!model) return;
      a = &insert(icao);
    }
    a->last_seen = std::max(a->last_seen, pos);
    if (!model) return;
    // CA fields and interrogator codes.
    const int ca = f.bytes[0] & 7;
    auto& counts = f.df == 17 ? a->ca17n : a->ca11n;
    if (counts[ca] < 0xFFFF) ++counts[ca];
    if (f.df == 11 && a->iidn[syn] < 0xFF) ++a->iidn[syn];
    update_headers(*a);
    // Carrier.
    const auto lo_abs = static_cast<std::int64_t>(f.sample_pos) - 8;
    const std::int64_t lo = std::max<std::int64_t>(lo_abs - static_cast<std::int64_t>(base), 0);
    if (lo >= static_cast<std::int64_t>(n)) return;
    const std::size_t cnt = std::min(span_, n - static_cast<std::size_t>(lo));
    const CarrierEstimate e =
        est_.estimate(iq + 2 * static_cast<std::size_t>(lo), static_cast<std::int64_t>(base) + lo, cnt, f);
    if (!(e.ok && e.coherence > 0.6)) return;
    ++st.coherent_estimates;
    a->est[a->n_est % kEstimates] = e.freq_hz;
    ++a->n_est;
    double v[kEstimates];
    const int m = std::min(a->n_est, kEstimates);
    // Oldest first, as the offline tool's nearest-in-time list would hold them.
    for (int i = 0; i < m; ++i) v[i] = a->est[(a->n_est - m + i) % kEstimates];
    std::nth_element(v, v + m / 2, v + m);
    const double fr = v[m / 2];
    if (!(fr == a->freq)) {
      a->freq = fr;
      a->rot.set(fr);
      dirty_ = true;
    }
  }

  // Tries a candidate start at buffer index `start` + `frac` (frac in [0, 1),
  // passed apart so that the start the decoder sees is the same whatever the
  // buffer's origin: its statistics are continuous in the start, but only
  // the same input gives bit-identical output) with noise power
  // sigma2 (complex, E|z|^2) at absolute time `now`. iq as in observe().
  // `limit`: a frame must end at or before this buffer index. Returns true
  // with `out` filled (bytes, len, df, icao, sample_pos, signal, margin,
  // coherent_level; the caller sets noise and snr).
  bool attempt(const float* iq, std::uint64_t base, std::size_t n, std::ptrdiff_t start, double frac, double sigma2,
               std::uint64_t now, double limit, DemodFrame& out, DemodStats& st) {
    select(now);
    if (bank_.size() == 0) return false;
    ++st.coherent_candidates;
    const double o = static_cast<double>(start);
    const double s = frac;
    const auto k0 = static_cast<std::int64_t>(o) + coherent::kJ0;
    for (std::size_t i = 0; i < len_; ++i) {
      const std::int64_t k = k0 + static_cast<std::int64_t>(i);
      y_[i] = (k >= 0 && k < static_cast<std::int64_t>(n))
                  ? coherent::cf(static_cast<double>(iq[2 * static_cast<std::size_t>(k)]),
                                 static_cast<double>(iq[2 * static_cast<std::size_t>(k) + 1]))
                  : coherent::cf{};
    }
    const coherent::Samples view{y_.data(), len_, spu_};
    cs_.compute(view, s);
    bank_.screen(cs_, sigma2, dopt_.t_min, dopt_.rho_min, pass_.data());
    std::size_t mixed_for = std::numeric_limits<std::size_t>::max();
    coherent::Decoded best;
    std::size_t best_ac = 0;
    bool found = false;
    for (std::size_t t = 0; t < bank_.size(); ++t) {
      if (!pass_[t]) continue;
      const std::size_t a = tmpl_ac_[t];
      const Ac& ac = ac_[a];
      if (mixed_for != a) {
        mix(a);
        decoder_.prepare(coherent::Samples{yl_.data(), len_, spu_});
        mixed_for = a;
      }
      ++st.coherent_tries;
      coherent::Decoded d;
      if (!decoder_.decode(s, tmpl_df_[t], bank_.header(t), search_icao(ac.icao), ac.iids, sigma2, dopt_, d)) continue;
      if (d.level > cfg_.coherent_level) continue;
      if (o + d.s + (8.0 + d.nbits) * spu_ > limit) continue;
      if (!found || d.level < best.level || (d.level == best.level && d.t_stat > best.t_stat)) {
        best = d;
        best_ac = a;
        found = true;
      }
    }
    if (!found) return false;
    out = DemodFrame{};
    std::memcpy(out.bytes, best.bytes, 14);
    out.len = static_cast<std::uint8_t>(best.nbits / 8);
    out.df = static_cast<std::uint8_t>(best.df);
    out.icao = search_icao(ac_[best_ac].icao);
    out.sample_pos = static_cast<double>(base) + o + best.s;
    out.signal = static_cast<float>(best.amp);
    out.margin = static_cast<float>(best.min_rel);
    out.coherent_level = static_cast<std::int8_t>(best.level);
    return true;
  }

  [[nodiscard]] std::size_t searched() const noexcept { return active_.size(); }

 private:
  struct Ac {
    bool used = false;
    std::uint32_t icao = 0;
    std::uint64_t last_seen = 0;
    double est[kEstimates] = {};
    int n_est = 0;
    double freq = std::numeric_limits<double>::quiet_NaN();
    std::uint16_t ca17n[8] = {}, ca11n[8] = {};
    std::uint8_t iidn[80] = {};
    std::bitset<80> iids;
    std::uint8_t h17[4] = {}, h11[4] = {};
    coherent::Rotations rot;
    double ph_f = std::numeric_limits<double>::quiet_NaN();  // carrier of its mixing phasors
  };

  static CarrierConfig carrier_config(const DemodConfig& cfg) {
    CarrierConfig c;
    c.sample_rate_hz = cfg.sample_rate_hz;
    return c;
  }

  std::uint32_t search_icao(std::uint32_t icao) const noexcept {
    // Control: an address no aircraft uses (with near certainty), so every
    // acceptance is false.
    return cfg_.coherent_control ? (icao ^ 0x5A5A5Au) : icao;
  }

  Ac* find(std::uint32_t icao) noexcept {
    for (std::size_t i = 0; i < used_; ++i) {
      if (ac_[i].used && ac_[i].icao == icao) return &ac_[i];
    }
    return nullptr;
  }
  Ac& insert(std::uint32_t icao) {
    std::size_t slot = used_;
    if (used_ < cap_) {
      ++used_;
    } else {
      // Full: replace the aircraft heard least recently.
      slot = 0;
      for (std::size_t i = 1; i < cap_; ++i) {
        if (ac_[i].last_seen < ac_[slot].last_seen) slot = i;
      }
    }
    ac_[slot] = Ac{};
    ac_[slot].used = true;
    ac_[slot].icao = icao;
    dirty_ = true;
    return ac_[slot];
  }

  // Most frequent value (ties: the smallest), def if none.
  static int mode(const std::uint16_t* c, int def) {
    int best = def, bc = 0;
    for (int k = 0; k < 8; ++k) {
      if (c[k] > bc) {
        bc = c[k];
        best = k;
      }
    }
    return best;
  }
  void update_headers(Ac& a) {
    const int ca17 = mode(a.ca17n, 5);
    bool any11 = false;
    for (int k = 0; k < 8; ++k) any11 = any11 || a.ca11n[k] > 0;
    const int ca11 = any11 ? mode(a.ca11n, 5) : ca17;
    std::uint8_t h17[4], h11[4];
    coherent::header_bytes(17, ca17, search_icao(a.icao), h17);
    coherent::header_bytes(11, ca11, search_icao(a.icao), h11);
    std::bitset<80> iids;
    for (std::size_t c = 0; c < 80; ++c) {
      if (a.iidn[c] >= 2) iids.set(c);
    }
    if (iids.none()) iids.set(0);
    if (std::memcmp(h17, a.h17, 4) != 0 || std::memcmp(h11, a.h11, 4) != 0) dirty_ = true;
    std::memcpy(a.h17, h17, 4);
    std::memcpy(a.h11, h11, 4);
    a.iids = iids;
  }

  // The aircraft searched at `now`; rebuilds the templates when the set or
  // any carrier or header changed.
  void select(std::uint64_t now) {
    scratch_.clear();
    for (std::size_t i = 0; i < used_; ++i) {
      const Ac& a = ac_[i];
      if (a.used && a.n_est >= cfg_.coherent_min_estimates && now <= a.last_seen + window_) scratch_.push_back(i);
    }
    if (!dirty_ && scratch_ == active_) return;
    active_.swap(scratch_);
    dirty_ = false;
    bank_.clear();
    for (std::size_t a : active_) {
      tmpl_ac_[bank_.size()] = a;
      tmpl_df_[bank_.size()] = 17;
      tmpl_ac_[bank_.size() + 1] = a;
      tmpl_df_[bank_.size() + 1] = 11;
      bank_.add(ac_[a].h17, ac_[a].h11, ac_[a].rot);
    }
  }

  // y_ mixed down by aircraft a's carrier into yl_ (phasors kept per aircraft
  // while its carrier stays the same).
  void mix(std::size_t a) {
    Ac& ac = ac_[a];
    coherent::cf* ph = &ph_[a * len_];
    if (!(ac.ph_f == ac.freq)) {
      const coherent::cf rot = std::polar(1.0, -2.0 * coherent::kPi * ac.freq / cfg_.sample_rate_hz);
      coherent::cf p(1.0, 0.0);
      for (std::size_t k = 0; k < len_; ++k) {
        ph[k] = p;
        p = coherent::cmul(p, rot);
      }
      ac.ph_f = ac.freq;
    }
    for (std::size_t k = 0; k < len_; ++k) yl_[k] = coherent::cmul(y_[k], ph[k]);
  }

  DemodConfig cfg_;
  double spu_;
  std::size_t cap_, tail_, len_, span_;
  std::uint64_t window_ = 0;
  CarrierEstimator est_;
  std::vector<Ac> ac_;
  std::size_t used_ = 0;
  bool dirty_ = true;
  std::vector<std::size_t> active_, scratch_;
  coherent::HeaderBank bank_;
  std::vector<std::uint8_t> pass_;
  std::vector<std::size_t> tmpl_ac_;
  std::vector<int> tmpl_df_;
  coherent::CandidateSums cs_;
  coherent::DecodeOptions dopt_;
  coherent::Decoder decoder_;
  std::vector<coherent::cf> y_, yl_, ph_;
};

}  // namespace adsb::demod::detail
