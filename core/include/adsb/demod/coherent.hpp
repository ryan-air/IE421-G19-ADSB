#pragma once
// Carrier-aided ("coherent") detection of Mode S replies from known aircraft:
// the core of the offline tool adsb-coherent (tools/adsb_coherent.cpp), kept
// here so it can be tested on its own. Not used by the live Demodulator.
//
// Coordinates. A Samples view holds complex samples; index 0 is the sample
// kJ0 (= -8) samples before the origin that start positions `s` count from,
// so a reply starting at s covers indices s + 8 + [0, 120 us * spu).
// Sample k covers [k - 0.5, k + 0.5); an interval [a, b) us after the start
// sums w_k y_k with w_k its overlap with sample k (interval_sum()).
//
// Detection tests (screen(), decode()), with C the coherent sum over a
// template's intervals and every sum over its (interval, sample) pairs:
//   T    = |C|^2 / (noise power * sum w^2)        (exponential(1) on noise)
//   rho2 = |C|^2 / (sum w^2 / v * sum v |y|^2)    (in [0, 1] by Cauchy-Schwarz)
// with v = min(1, w / kEdge). A sample covered by at least kEdge counts its
// whole power, as before; one an interval barely touches fades out linearly,
// so both statistics are continuous in the start. (Until 2026-12, every
// sample touched counted fully: rho2 jumped by a whole sample's power when an
// interval end crossed a sample boundary, so starts 1e-12 apart could be
// accepted differently, and the offline tool's output depended on where its
// buffers started.)
//
// Pieces:
//  * CandidateSums: the unmixed interval sums at one candidate start (four
//    preamble pulses, both halves of the first 32 bits).
//  * HeaderBank: per (aircraft, format) the preamble + 32-bit header template
//    at the aircraft's carrier; screen() evaluates every template's detection
//    statistic T = |C|^2 / (noise power * sum w^2) and correlation test at one
//    candidate, four templates per vector.
//  * Decoder: refines the start, decides every bit against the carrier phase,
//    re-fits phase and frequency, and assigns an acceptance level 0..3.
//
// The arithmetic (operation order) is that of the original tool, so the tool's
// output did not change when it moved here. Nothing allocates after
// construction; nothing throws.

#include <algorithm>
#include <bitset>
#include <cmath>
#include <complex>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

#include "adsb/modes/crc24.hpp"

namespace adsb::demod::coherent {

using cf = std::complex<double>;

inline constexpr double kPi = 3.14159265358979323846;
inline constexpr std::int64_t kJ0 = -8;  // index 0 of a Samples view = origin + kJ0
inline constexpr int kTerms = 36;        // 4 preamble pulses + 32 header bits

inline double overlap(double a0, double a1, double b0, double b1) {
  const double lo = std::max(a0, b0);
  const double hi = std::min(a1, b1);
  return hi > lo ? hi - lo : 0.0;
}

// Pulse interval (us from the preamble start) of preamble pulse q (0..3).
inline void preamble_us(int q, double& a, double& b) {
  static constexpr double kStart[4] = {0.0, 1.0, 3.5, 4.5};
  a = kStart[q];
  b = a + 0.5;
}
// Interval of data bit i's half (0 first, 1 second).
inline void half_us(int i, int half, double& a, double& b) {
  a = 8.0 + i + 0.5 * half;
  b = a + 0.5;
}

inline int bit_of(const std::uint8_t* bytes, int i) { return (bytes[i >> 3] >> (7 - (i & 7))) & 1; }
inline void set_bit(std::uint8_t* bytes, int i, int v) {
  const auto m = static_cast<std::uint8_t>(1u << (7 - (i & 7)));
  if (v) bytes[i >> 3] = static_cast<std::uint8_t>(bytes[i >> 3] | m);
  else bytes[i >> 3] = static_cast<std::uint8_t>(bytes[i >> 3] & ~m);
}

// a * b as std::complex computes it: (ac - bd, ad + bc), with the standard
// library's own recovery when both parts are NaN. Inlined, unlike the
// library's operator*.
inline cf cmul(const cf& a, const cf& b) {
  const double x = a.real() * b.real() - a.imag() * b.imag();
  const double y = a.real() * b.imag() + a.imag() * b.real();
  if (x != x && y != y) return a * b;
  return {x, y};
}

// First 32 bits of a DF17 / DF11 reply: format, CA, address.
inline void header_bytes(int df, int ca, std::uint32_t icao, std::uint8_t* h) {
  h[0] = static_cast<std::uint8_t>((df << 3) | (ca & 7));
  h[1] = static_cast<std::uint8_t>(icao >> 16);
  h[2] = static_cast<std::uint8_t>(icao >> 8);
  h[3] = static_cast<std::uint8_t>(icao);
}

struct Samples {
  const cf* y = nullptr;
  std::size_t n = 0;
  double spu = 2.4;  // samples per microsecond
};

// Overlap below which a sample's power fades out of rho2 (see the top). Half
// the start search's 0.05-sample step: on that grid an overlap is either
// about 0 (an interval end on a sample boundary, up to rounding) or >= 0.05,
// so only the rounding-dependent samples change.
inline constexpr double kEdge = 0.025;

// Sum of w_k y_k over [s + u0 spu, s + u1 spu) (plus kJ0 offset); adds sum w_k^2
// to *w2, and with v_k = min(1, w_k / kEdge) sum v_k |y_k|^2 to *e2 and
// sum w_k^2 / v_k to *wq.
inline cf interval_sum(const Samples& in, double s, double u0, double u1, double* w2 = nullptr,
                       double* e2 = nullptr, double* wq = nullptr) {
  const double a = s + u0 * in.spu - static_cast<double>(kJ0), b = s + u1 * in.spu - static_cast<double>(kJ0);
  double re = 0.0, im = 0.0;
  const auto lo = static_cast<std::ptrdiff_t>(std::floor(a - 0.5));
  const auto hi = static_cast<std::ptrdiff_t>(std::ceil(b + 0.5));
  const auto n = static_cast<std::ptrdiff_t>(in.n);
  for (std::ptrdiff_t k = std::max<std::ptrdiff_t>(lo, 0); k <= hi && k < n; ++k) {
    const double kd = static_cast<double>(k);
    const double w = overlap(kd - 0.5, kd + 0.5, a, b);
    if (w <= 0) continue;
    const cf v = in.y[k];
    re += w * v.real();
    im += w * v.imag();
    if (w2) *w2 += w * w;
    if (w >= kEdge) {
      if (e2) *e2 += v.real() * v.real() + v.imag() * v.imag();
      if (wq) *wq += w * w;
    } else {
      if (e2) *e2 += (w / kEdge) * (v.real() * v.real() + v.imag() * v.imag());
      if (wq) *wq += w * kEdge;
    }
  }
  return {re, im};
}

// Coherent sum over the preamble + the first nbits bits (values from `bytes`).
inline cf pattern_sum(const Samples& in, double s, const std::uint8_t* bytes, int nbits, double* w2 = nullptr,
                      double* e2 = nullptr, double* wq = nullptr) {
  cf acc{};
  for (int q = 0; q < 4; ++q) {
    double u0, u1;
    preamble_us(q, u0, u1);
    acc += interval_sum(in, s, u0, u1, w2, e2, wq);
  }
  for (int i = 0; i < nbits; ++i) {
    double u0, u1;
    half_us(i, bit_of(bytes, i) ? 0 : 1, u0, u1);
    acc += interval_sum(in, s, u0, u1, w2, e2, wq);
  }
  return acc;
}

// Both detection tests from a template's sums (see the top of this file).
inline bool detection_passes(double norm_c, double w2, double wq, double e2, double sigma2, double t_min,
                             double rho_min) {
  const double t_stat = norm_c / (sigma2 * w2);
  return !(t_stat < t_min || norm_c < rho_min * wq * e2);
}

// Unmixed interval sums at one candidate start: preamble pulses, bit halves
// (sum w y as re/im, sum w^2, sum v |y|^2, sum w^2 / v; see interval_sum()).
struct CandidateSums {
  double hp_re[4], hp_im[4], wp[4], ep[4], qp[4];
  double hb_re[2][32], hb_im[2][32], wb[2][32], eb[2][32], qb[2][32];

  void compute(const Samples& in, double s) {
    for (int q = 0; q < 4; ++q) {
      double u0, u1;
      preamble_us(q, u0, u1);
      wp[q] = ep[q] = qp[q] = 0.0;
      const cf v = interval_sum(in, s, u0, u1, &wp[q], &ep[q], &qp[q]);
      hp_re[q] = v.real();
      hp_im[q] = v.imag();
    }
    for (int i = 0; i < 32; ++i) {
      for (int h = 0; h < 2; ++h) {
        double u0, u1;
        half_us(i, h, u0, u1);
        wb[h][i] = eb[h][i] = qb[h][i] = 0.0;
        const cf v = interval_sum(in, s, u0, u1, &wb[h][i], &eb[h][i], &qb[h][i]);
        hb_re[h][i] = v.real();
        hb_im[h][i] = v.imag();
      }
    }
  }
};

// e^{-j 2 pi f t} at the centre of every preamble pulse and bit half (t from
// the start). The intervals are 0.5 us long, so treating the carrier as
// constant inside one loses under 2% at 200 kHz.
struct Rotations {
  cf p[4];
  cf b[2][32];
  void set(double f_hz) {
    for (int q = 0; q < 4; ++q) {
      double u0, u1;
      preamble_us(q, u0, u1);
      p[q] = std::polar(1.0, -2.0 * kPi * f_hz * 0.5 * (u0 + u1) * 1e-6);
    }
    for (int i = 0; i < 32; ++i) {
      for (int h = 0; h < 2; ++h) {
        double u0, u1;
        half_us(i, h, u0, u1);
        b[h][i] = std::polar(1.0, -2.0 * kPi * f_hz * 0.5 * (u0 + u1) * 1e-6);
      }
    }
  }
};

// Header templates of several aircraft, evaluated together. An aircraft adds
// one or two templates (DF17 and DF11) that share its address bits.
class HeaderBank {
 public:
  // Room for `capacity` templates.
  explicit HeaderBank(std::size_t capacity)
      : cap_(capacity), exact_(capacity), groups_((capacity + kLanes - 1) / kLanes),
        headers_(4 * capacity) {}

  void clear() {
    size_ = 0;
    slots_ = 0;
  }
  std::size_t size() const { return size_; }
  std::size_t capacity() const { return cap_; }
  const std::uint8_t* header(std::size_t t) const { return &headers_[4 * t]; }
  // Templates decided by the exact (double) evaluation because the fast one
  // was too close to a threshold (or out of float range), since construction.
  std::uint64_t exact_checks() const { return exact_checks_; }

  // Appends the template of header ha (4 bytes) and, when hb is not null,
  // of header hb (same address bytes 1..3), both at the carrier rotations r.
  // Template indices follow the order of the calls (ha before hb). Returns
  // false (adding nothing) when full or when the addresses differ.
  bool add(const std::uint8_t* ha, const std::uint8_t* hb, const Rotations& r) {
    const std::size_t need = hb ? 2 : 1;
    if (size_ + need > cap_ || (hb && std::memcmp(ha + 1, hb + 1, 3) != 0)) return false;
    const std::size_t g = slots_ / kLanes, l = slots_ % kLanes;
    Group& G = groups_[g];
    if (l == 0) G = Group{};  // unused lanes: zero rotations
    for (std::size_t k = 0; k < need; ++k) {
      const std::uint8_t* h = k == 0 ? ha : hb;
      const std::size_t t = size_ + k;
      std::memcpy(&headers_[4 * t], h, 4);
      Exact& X = exact_[t];
      for (int j = 0; j < kTerms; ++j) {
        const int half = j < 4 ? 0 : (bit_of(h, j - 4) ? 0 : 1);
        const cf v = j < 4 ? r.p[j] : r.b[half][j - 4];
        X.rr[j] = v.real();
        X.ri[j] = v.imag();
        X.half[j] = static_cast<std::uint8_t>(half);
        // Float layout: preamble 0..3, address bits 4..27, then bits 0..7 of
        // header a (28..35) and of header b (36..43).
        int fj;
        if (j < 4) fj = j;
        else if (j - 4 >= 8) fj = j - 8;
        else fj = 28 + 8 * static_cast<int>(k) + (j - 4);
        if (k == 1 && fj < 28) continue;  // shared with header a
        G.rr[fj][l] = static_cast<float>(v.real());
        G.ri[fj][l] = static_cast<float>(v.imag());
        G.first[fj][l] = half == 0 ? -1 : 0;
      }
    }
    G.has_b[l] = hb ? 1 : 0;
    G.tmpl[l] = size_;
    size_ += need;
    ++slots_;
    return true;
  }

  // Detection tests of every template at one candidate: pass[t] = 1 when
  // T = |C|^2 / (sigma2 sum w^2) >= t_min and |C|^2 >= rho_min sum w^2/v sum v |y|^2,
  // with C and the sums accumulated exactly as correlate() does.
  //
  // C is first evaluated in single precision, four aircraft per vector, the
  // preamble and address terms shared by an aircraft's two templates. Its
  // error is below about 50 u (u = 2^-24) times U = sum over the terms of the
  // larger |re| + |im| of the two halves (|rotation| = 1); the bound used is
  // 1e-5 U, and the sums of w^2 and v |y|^2 (positive terms) are taken
  // within 1e-4. sum w^2 / v is not summed in single precision: it is
  // sum w^2 plus terms w (kEdge - w) >= 0 from samples covered by less than
  // kEdge, and dq (the larger of a bit's two halves, summed) bounds those
  // for every template; dq is 0 unless an interval end lies within kEdge of
  // a sample boundary. A template is decided from this only when every value
  // inside those bounds gives the same answer; otherwise correlate() decides
  // it. So pass[] equals screen_exact() for every input.
  void screen(const CandidateSums& cs, double sigma2, double t_min, double rho_min, std::uint8_t* pass) {
    double U = 0.0, big = 0.0, dq = 0.0;
    for (int q = 0; q < 4; ++q) {
      fp_re_[q] = static_cast<float>(cs.hp_re[q]);
      fp_im_[q] = static_cast<float>(cs.hp_im[q]);
      fp_w_[q] = static_cast<float>(cs.wp[q]);
      fp_e_[q] = static_cast<float>(cs.ep[q]);
      dq += std::max(0.0, cs.qp[q] - cs.wp[q]);
      U += std::fabs(cs.hp_re[q]) + std::fabs(cs.hp_im[q]);
      big = std::max(big, cs.ep[q]);
    }
    for (int i = 0; i < 32; ++i) {
      double m = 0.0, d = 0.0;
      for (int h = 0; h < 2; ++h) {
        fb_re_[h][i] = static_cast<float>(cs.hb_re[h][i]);
        fb_im_[h][i] = static_cast<float>(cs.hb_im[h][i]);
        fb_w_[h][i] = static_cast<float>(cs.wb[h][i]);
        fb_e_[h][i] = static_cast<float>(cs.eb[h][i]);
        d = std::max(d, cs.qb[h][i] - cs.wb[h][i]);
        m = std::max(m, std::fabs(cs.hb_re[h][i]) + std::fabs(cs.hb_im[h][i]));
        big = std::max(big, cs.eb[h][i]);
      }
      U += m;
      dq += d;
    }
    // Values whose squares or sums could leave float's range (or NaN): exact.
    const bool fast = U < 1e15 && big < 1e30 && U == U && big == big;
    if (!fast) {
      for (std::size_t t = 0; t < size_; ++t) pass[t] = exact_pass(cs, t, sigma2, t_min, rho_min);
      return;
    }
    const double eabs = 1e-5 * U;
    const std::size_t ng = (slots_ + kLanes - 1) / kLanes;
    for (std::size_t g = 0; g < ng; ++g) {
      const Group& G = groups_[g];
      Acc acc{};
      for (int q = 0; q < 4; ++q) {
        const V tr = splat(fp_re_[q]), ti = splat(fp_im_[q]);
        acc.cr += tr * G.rr[q] - ti * G.ri[q];
        acc.ci += tr * G.ri[q] + ti * G.rr[q];
        acc.w2 += splat(fp_w_[q]);
        acc.e2 += splat(fp_e_[q]);
      }
      for (int i = 8; i < 32; ++i) term(G, i - 4, i, acc);
      Acc a = acc;
      for (int i = 0; i < 8; ++i) term(G, 28 + i, i, a);
      Acc b = acc;
      for (int i = 0; i < 8; ++i) term(G, 36 + i, i, b);
      const std::size_t lanes = std::min(kLanes, slots_ - g * kLanes);
      for (std::size_t l = 0; l < lanes; ++l) {
        const std::size_t t = G.tmpl[l];
        pass[t] = decide(cs, t, a, l, eabs, dq, sigma2, t_min, rho_min);
        if (G.has_b[l]) pass[t + 1] = decide(cs, t + 1, b, l, eabs, dq, sigma2, t_min, rho_min);
      }
    }
  }

  // Reference: every template by correlate().
  void screen_exact(const CandidateSums& cs, double sigma2, double t_min, double rho_min, std::uint8_t* pass) const {
    for (std::size_t t = 0; t < size_; ++t) {
      cf c;
      double w2, e2, wq;
      correlate(cs, t, c, w2, e2, wq);
      pass[t] = detection_passes(std::norm(c), w2, wq, e2, sigma2, t_min, rho_min) ? 1 : 0;
    }
  }

  // Coherent correlation of template t at the candidate: C = sum over the
  // preamble pulses and the header's bit halves of (interval sum) x rotation,
  // with sum w^2, sum v |y|^2 and sum w^2 / v of those intervals.
  void correlate(const CandidateSums& cs, std::size_t t, cf& c, double& w2, double& e2, double& wq) const {
    const Exact& X = exact_[t];
    c = cf{};
    w2 = e2 = wq = 0.0;
    for (int j = 0; j < kTerms; ++j) {
      double hr, hi, w, e, l;
      if (j < 4) {
        hr = cs.hp_re[j], hi = cs.hp_im[j], w = cs.wp[j], e = cs.ep[j], l = cs.qp[j];
      } else {
        const int h = X.half[j], i = j - 4;
        hr = cs.hb_re[h][i], hi = cs.hb_im[h][i], w = cs.wb[h][i], e = cs.eb[h][i], l = cs.qb[h][i];
      }
      c += cf(hr, hi) * cf(X.rr[j], X.ri[j]);
      w2 += w;
      e2 += e;
      wq += l;
    }
  }

 private:
  // 16-byte vectors: one NEON / SSE register, and no ABI warning for wider
  // vectors on x86-64 without AVX.
  static constexpr std::size_t kLanes = 4;
  static constexpr int kFloatTerms = 44;
  using V = float __attribute__((vector_size(16)));
  using M = std::int32_t __attribute__((vector_size(16)));
  struct Group {
    V rr[kFloatTerms], ri[kFloatTerms];
    M first[kFloatTerms];  // lane uses the first half of the bit (bit value 1): all ones
    std::size_t tmpl[kLanes] = {};
    std::uint8_t has_b[kLanes] = {};
  };
  struct Exact {
    double rr[kTerms], ri[kTerms];
    std::uint8_t half[kTerms];
  };
  struct Acc {
    V cr, ci, w2, e2;
  };
  static V splat(float x) { return V{x, x, x, x}; }
  static V select(M m, float a, float b) {
    const M ma = __builtin_bit_cast(M, splat(a)), mb = __builtin_bit_cast(M, splat(b));
    return __builtin_bit_cast(V, (ma & m) | (mb & ~m));
  }
  // Adds data bit i through float term fj.
  void term(const Group& G, int fj, int i, Acc& a) const {
    const M m = G.first[fj];
    const V tr = select(m, fb_re_[0][i], fb_re_[1][i]);
    const V ti = select(m, fb_im_[0][i], fb_im_[1][i]);
    a.cr += tr * G.rr[fj] - ti * G.ri[fj];
    a.ci += tr * G.ri[fj] + ti * G.rr[fj];
    a.w2 += select(m, fb_w_[0][i], fb_w_[1][i]);
    a.e2 += select(m, fb_e_[0][i], fb_e_[1][i]);
  }
  std::uint8_t decide(const CandidateSums& cs, std::size_t t, const Acc& a, std::size_t l, double eabs, double dq,
                      double sigma2, double t_min, double rho_min) {
    constexpr double kLo = 1.0 - 1e-4, kHi = 1.0 + 1e-4;
    const double re = static_cast<double>(a.cr[l]), im = static_cast<double>(a.ci[l]);
    const double mag = std::sqrt(re * re + im * im);
    const double hi = mag + eabs, lo = std::max(0.0, mag - eabs);
    const double tw = t_min * sigma2 * static_cast<double>(a.w2[l]);
    const double w2 = static_cast<double>(a.w2[l]), e2 = static_cast<double>(a.e2[l]);
    const double rw_lo = rho_min * w2 * e2, rw_hi = rho_min * (w2 + dq) * e2;  // sum w^2 / v in [w2, w2 + dq]
    if (hi * hi < tw * kLo || hi * hi < rw_lo * kLo) return 0;
    if (lo * lo > tw * kHi && lo * lo > rw_hi * kHi) return 1;
    return exact_pass(cs, t, sigma2, t_min, rho_min);
  }
  std::uint8_t exact_pass(const CandidateSums& cs, std::size_t t, double sigma2, double t_min, double rho_min) {
    ++exact_checks_;
    cf c;
    double w2, e2, wq;
    correlate(cs, t, c, w2, e2, wq);
    return detection_passes(std::norm(c), w2, wq, e2, sigma2, t_min, rho_min) ? 1 : 0;
  }

  std::size_t cap_ = 0, size_ = 0, slots_ = 0;
  std::uint64_t exact_checks_ = 0;
  std::vector<Exact> exact_;
  std::vector<Group> groups_;
  std::vector<std::uint8_t> headers_;
  float fp_re_[4], fp_im_[4], fp_w_[4], fp_e_[4];
  float fb_re_[2][32], fb_im_[2][32], fb_w_[2][32], fb_e_[2][32];
};

// Acceptance test of a decided frame for one aircraft: format, address, and
// the CRC (DF17: syndrome 0; DF11: syndrome = an accepted interrogator code).
inline bool passes(const std::uint8_t* b, int df, std::uint32_t icao, const std::bitset<80>& iids) {
  if ((b[0] >> 3) != df) return false;
  const std::uint32_t addr = (std::uint32_t{b[1]} << 16) | (std::uint32_t{b[2]} << 8) | b[3];
  if (addr != icao) return false;
  const std::uint32_t syn = adsb::modes::crc24_syndrome(b, df == 17 ? 14 : 7);
  return df == 17 ? syn == 0 : (syn < 80 && iids[syn]);
}

// Syndrome of a 112-bit (s112) or 56-bit (s56) frame holding only bit i. The
// syndrome is linear in the bits, so flipping bit i changes it by s[i].
struct BitSyndromes {
  std::uint32_t s112[112] = {}, s56[56] = {};
  BitSyndromes() noexcept {
    for (int i = 0; i < 112; ++i) {
      std::uint8_t f[14] = {};
      f[i / 8] = static_cast<std::uint8_t>(0x80u >> (i % 8));
      s112[i] = adsb::modes::crc24_syndrome(f, 14);
      if (i < 56) s56[i] = adsb::modes::crc24_syndrome(f, 7);
    }
  }
};
inline const BitSyndromes& bit_syndromes() {
  static const BitSyndromes t;
  return t;
}

// passes() with the frame's syndrome given.
inline bool passes_with(const std::uint8_t* b, std::uint32_t syn, int df, std::uint32_t icao,
                        const std::bitset<80>& iids) {
  if ((b[0] >> 3) != df) return false;
  const std::uint32_t addr = (std::uint32_t{b[1]} << 16) | (std::uint32_t{b[2]} << 8) | b[3];
  if (addr != icao) return false;
  return df == 17 ? syn == 0 : (syn < 80 && iids[syn]);
}

// Chase decoding: flip one, then two, of the `pool_size` least reliable bits
// in [first, nbits) (pool_size <= 112). Leaves b passing and returns true, or
// restores b.
inline bool chase(std::uint8_t* b, const double* rel, int nbits, int first, int df, std::uint32_t icao,
                  const std::bitset<80>& iids, int pool_size) {
  // The pool least reliable bits, most unreliable first (ties: lower index first).
  const int pool = std::min(pool_size, nbits - first);
  if (pool <= 0) return false;
  int idx[112];
  int cnt = 0;
  for (int i = first; i < nbits; ++i) {
    if (cnt == pool && !(rel[i] < rel[idx[cnt - 1]])) continue;
    int k = cnt < pool ? cnt++ : cnt - 1;
    while (k > 0 && rel[i] < rel[idx[k - 1]]) {
      idx[k] = idx[k - 1];
      --k;
    }
    idx[k] = i;
  }
  const std::uint32_t* bs = nbits == 112 ? bit_syndromes().s112 : bit_syndromes().s56;
  const std::uint32_t syn0 = adsb::modes::crc24_syndrome(b, static_cast<std::size_t>(nbits / 8));
  for (int i = 0; i < pool; ++i) {
    set_bit(b, idx[i], !bit_of(b, idx[i]));
    const std::uint32_t syn1 = syn0 ^ bs[idx[i]];
    if (passes_with(b, syn1, df, icao, iids)) return true;
    for (int k = i + 1; k < pool; ++k) {
      set_bit(b, idx[k], !bit_of(b, idx[k]));
      if (passes_with(b, syn1 ^ bs[idx[k]], df, icao, iids)) return true;
      set_bit(b, idx[k], !bit_of(b, idx[k]));
    }
    set_bit(b, idx[i], !bit_of(b, idx[i]));
  }
  return false;
}

// Lowest acceptance level of decided bits (`bytes`, reliabilities `rel`):
// 0 strict, 1 strict + Chase, 2 header forced to `hdr`, 3 forced + Chase;
// -1 none. The accepted frame goes to `out`.
inline int accept_level(const std::uint8_t* bytes, const double* rel, const std::uint8_t* hdr, int df,
                        std::uint32_t icao, const std::bitset<80>& iids, int chase_pool, std::uint8_t* out) {
  const int nbits = df == 17 ? 112 : 56;
  std::memcpy(out, bytes, 14);
  if (passes(out, df, icao, iids)) return 0;
  if (chase_pool > 0 && chase(out, rel, nbits, 0, df, icao, iids, chase_pool)) return 1;
  std::memcpy(out, bytes, 14);
  std::memcpy(out, hdr, 4);
  if (passes(out, df, icao, iids)) return 2;
  if (chase_pool > 0 && chase(out, rel, nbits, 32, df, icao, iids, chase_pool)) return 3;
  return -1;
}

struct DecodeOptions {
  double t_min = 20.0, rho_min = 0.5;
  int chase_pool = 6;
};

struct Decoded {
  std::uint8_t bytes[14] = {};
  int df = 0, nbits = 0, level = -1;
  double s = 0.0;       // refined start (same coordinates as s0)
  double amp = 0.0;     // |C| / sum w^2 at the refined start
  double t_stat = 0.0, rho2 = 0.0;
  double min_rel = 0.0;  // smallest bit reliability / amp
};

// Decodes one candidate reply of a known aircraft from samples already mixed
// down by the aircraft's carrier.
class Decoder {
 public:
  Decoder() = default;

  // Prepares a sample buffer (prefix sums for the fast start search). Call
  // once per buffer; decode() then reads `in` until the next prepare().
  void prepare(const Samples& in) {
    in_ = in;
    if (fr_.size() < in.n + 1) {
      // Sized once in the tool (reserve()); grows only if a larger buffer comes.
      fr_.resize(in.n + 1);
      fi_.resize(in.n + 1);
    }
    // Both hold at least n + 1 values now; the explicit check only tells
    // GCC 14 (-Wnull-dereference) that data() is not null.
    double* const fr = fr_.data();
    double* const fi = fi_.data();
    if (fr == nullptr || fi == nullptr) return;
    double r = 0.0, i = 0.0, sabs = 0.0;
    fr[0] = fi[0] = 0.0;
    for (std::size_t k = 0; k < in.n; ++k) {
      r += in.y[k].real();
      i += in.y[k].imag();
      fr[k + 1] = r;
      fi[k + 1] = i;
      sabs += std::fabs(in.y[k].real()) + std::fabs(in.y[k].imag());
    }
    // Bound on |approximate - exact| pattern sum (see refine()): rounding of
    // the prefix sums (about 70 end points) and of the interval weights is
    // below 300 * 2^-53 * n * sabs, far inside this. NaN or inf input makes
    // err_ NaN, and refine() then evaluates every step exactly.
    err_ = (1e-8 + 1e-12 * static_cast<double>(in.n)) * sabs + 1e-300;
  }
  void reserve(std::size_t n) {
    fr_.resize(n + 1);
    fi_.resize(n + 1);
  }

  // s0: candidate start; hdr: the aircraft's 4 header bytes for format df
  // (17 or 11). Returns true with out.level >= 0 when a level accepts.
  // Returns false when the refined start fails the detection tests or no
  // level accepts (out.level == -1, other fields filled when they were reached).
  bool decode(double s0, int df, const std::uint8_t* hdr, std::uint32_t icao, const std::bitset<80>& iids,
              double sigma2, const DecodeOptions& o, Decoded& out) {
    const int nbits = df == 17 ? 112 : 56;
    out = Decoded{};
    out.df = df;
    out.nbits = nbits;
    const double s = refine(s0, hdr);
    // Interval sums at s, shared by the detection test, both decisions and
    // the refit; C and the sums accumulate in pattern_sum()'s order.
    double w2 = 0, e2 = 0, wq = 0;
    cf c{};
    for (int q = 0; q < 4; ++q) {
      double u0, u1;
      preamble_us(q, u0, u1);
      p_[q] = interval_sum(in_, s, u0, u1, &w2, &e2, &wq);
      c += p_[q];
    }
    for (int i = 0; i < 32; ++i) {
      const int sel = bit_of(hdr, i) ? 0 : 1;
      for (int h = 0; h < 2; ++h) {
        double u0, u1;
        half_us(i, h, u0, u1);
        if (h == sel) {
          hb_[h][i] = interval_sum(in_, s, u0, u1, &w2, &e2, &wq);
          c += hb_[h][i];
        } else {
          hb_[h][i] = interval_sum(in_, s, u0, u1);
        }
      }
    }
    const double t_stat = std::norm(c) / (sigma2 * w2);
    const double rho2 = std::norm(c) / (wq * e2);
    out.s = s;
    out.t_stat = t_stat;
    out.rho2 = rho2;
    if (rho2 < o.rho_min || t_stat < o.t_min) return false;
    for (int i = 32; i < nbits; ++i) {
      for (int h = 0; h < 2; ++h) {
        double u0, u1;
        half_us(i, h, u0, u1);
        hb_[h][i] = interval_sum(in_, s, u0, u1);
      }
    }
    cf phase = c / std::abs(c);
    std::uint8_t bytes[14] = {};
    double rel[112];
    // First decision at frequency offset 0: every rotation is polar(1, -0.0)
    // = (1, -0).
    for (int i = 0; i < nbits; ++i) rot_[i] = cf(1.0, -0.0);
    decide(phase, nbits, bytes, rel);
    // Decision-directed refit: phase from all pulses, frequency from the two halves.
    {
      std::uint8_t ref[14];
      std::memcpy(ref, bytes, 14);
      std::memcpy(ref, hdr, 4);
      cf first{}, second{};
      for (int i = 0; i < nbits; ++i) (i < nbits / 2 ? first : second) += hb_[bit_of(ref, i) ? 0 : 1][i];
      for (int q = 0; q < 4; ++q) first += p_[q];
      const double dt_us = static_cast<double>(nbits) / 2.0;
      double dphi = std::arg(second * std::conj(first)) / dt_us;  // rad per us
      // Limit to +-2 kHz around the aircraft's carrier.
      dphi = std::clamp(dphi, -2.0 * kPi * 2e3 * 1e-6, 2.0 * kPi * 2e3 * 1e-6);
      // Rotations at the end of every bit's first half (decide()); a first
      // half's own rotation in the sum below is the same value.
      for (int i = 0; i < nbits; ++i) {
        double a0, a1;
        half_us(i, 0, a0, a1);
        rot_[i] = std::polar(1.0, -dphi * (a1 - 4.0));
      }
      // Phase at 4 us (reference of decide()).
      cf tot{};
      for (int i = 0; i < nbits; ++i) {
        const int half = bit_of(ref, i) ? 0 : 1;
        double u0, u1;
        half_us(i, half, u0, u1);
        tot += cmul(hb_[half][i], half == 0 ? rot_[i] : std::polar(1.0, -dphi * (u1 - 4.0)));
      }
      for (int q = 0; q < 4; ++q) {
        double u0, u1;
        preamble_us(q, u0, u1);
        tot += p_[q] * std::polar(1.0, -dphi * (u1 - 4.0));
      }
      if (std::abs(tot) > 0) phase = tot / std::abs(tot);
      decide(phase, nbits, bytes, rel);
    }
    out.level = accept_level(bytes, rel, hdr, df, icao, iids, o.chase_pool, out.bytes);
    out.amp = std::abs(c) / w2;
    double mr = 1e300;
    for (int i = 0; i < nbits; ++i) mr = std::min(mr, rel[i]);
    out.min_rel = mr / (out.amp > 0 ? out.amp : 1.0);
    return out.level >= 0;
  }

  // Start refinement: the start in [s0 - 0.5, s0 + 0.5] (0.05-sample steps)
  // maximising |pattern sum| of preamble + header; the first such step on
  // ties. Steps are screened with prefix sums (error below err_), and only
  // those that can still be the maximum are evaluated exactly, so the result
  // equals an exact search over all 21 steps.
  double refine(double s0, const std::uint8_t* hdr) const {
    // Pattern sum = sum over pulse intervals of I(end) - I(start), I = integral
    // of the samples (integral()); touching intervals share an end point,
    // which cancels.
    double off[2 * kTerms];
    double sgn[2 * kTerms];
    int ne = 0;
    double prev_end = -1.0;
    for (int j = 0; j < kTerms; ++j) {
      double u0, u1;
      if (j < 4) preamble_us(j, u0, u1);
      else half_us(j - 4, bit_of(hdr, j - 4) ? 0 : 1, u0, u1);
      if (ne > 0 && u0 == prev_end) {
        off[ne - 1] = u1 * in_.spu - static_cast<double>(kJ0);  // extend the previous interval
      } else {
        off[ne] = u0 * in_.spu - static_cast<double>(kJ0);
        sgn[ne++] = -1.0;
        off[ne] = u1 * in_.spu - static_cast<double>(kJ0);
        sgn[ne++] = 1.0;
      }
      prev_end = u1;
    }
    // Every end point of every step inside the buffer: no clamping needed.
    const bool inside = s0 - 0.5 + off[0] + 0.5 >= 1.0 && s0 + 0.5 + off[ne - 1] + 0.5 < static_cast<double>(in_.n) - 1.0;
    double approx[21];
    double vmax = -1.0;
    for (int k = -10; k <= 10; ++k) {
      const double t = s0 + 0.05 * k;
      double re = 0.0, im = 0.0;
      if (inside) {
        for (int e = 0; e < ne; ++e) {
          const double x = t + off[e] + 0.5;
          const double xi = std::floor(x);
          const auto i = static_cast<std::size_t>(xi);
          const double frac = x - xi;
          re += sgn[e] * (fr_[i] + frac * in_.y[i].real());
          im += sgn[e] * (fi_[i] + frac * in_.y[i].imag());
        }
      } else {
        for (int e = 0; e < ne; ++e) {
          double r, q;
          integral(t + off[e], r, q);
          re += sgn[e] * r;
          im += sgn[e] * q;
        }
      }
      const double v = std::sqrt(re * re + im * im);
      approx[k + 10] = v;
      vmax = std::max(vmax, v);
    }
    double best = -1, s = s0;
    for (int k = -10; k <= 10; ++k) {
      if (approx[k + 10] < vmax - 2.0 * err_) continue;
      const double t = s0 + 0.05 * k;
      const double v = std::abs(pattern_sum(in_, t, hdr, 32));
      if (v > best) {
        best = v;
        s = t;
      }
    }
    return s;
  }

  // Exact search over all 21 steps (reference for refine()).
  double refine_exact(double s0, const std::uint8_t* hdr) const {
    double best = -1, s = s0;
    for (int k = -10; k <= 10; ++k) {
      const double t = s0 + 0.05 * k;
      const double v = std::abs(pattern_sum(in_, t, hdr, 32));
      if (v > best) {
        best = v;
        s = t;
      }
    }
    return s;
  }

 private:
  Samples in_;
  std::vector<double> fr_, fi_;  // prefix sums of the samples
  double err_ = 0.0;
  cf p_[4];
  cf hb_[2][112];
  cf rot_[112];

  // Integral of the piecewise-constant samples from -0.5 to x (index units).
  void integral(double x, double& re, double& im) const {
    const double xi = std::floor(x + 0.5);
    if (xi < 0) {
      re = im = 0.0;
      return;
    }
    const auto i = static_cast<std::size_t>(xi);
    if (i >= in_.n) {
      re = fr_[in_.n];
      im = fi_[in_.n];
      return;
    }
    const double frac = x + 0.5 - xi;
    re = fr_[i] + frac * in_.y[i].real();
    im = fi_[i] + frac * in_.y[i].imag();
  }
  // Bit i = sign of Re(conj(phase) rot_[i] (first half - second half)), with
  // rot_[i] = polar(1, -dphi (end of first half - 4 us)).
  void decide(cf phase, int nbits, std::uint8_t* bytes, double* rel) const {
    for (int i = 0; i < nbits; ++i) {
      const cf d = hb_[0][i] - hb_[1][i];
      const cf rot = cmul(std::conj(phase), rot_[i]);
      const double v = cmul(d, rot).real();
      set_bit(bytes, i, v > 0 ? 1 : 0);
      rel[i] = std::fabs(v);
    }
  }
};

}  // namespace adsb::demod::coherent
