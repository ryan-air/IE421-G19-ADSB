// Carrier-aided detection pieces (adsb/demod/coherent.hpp, used by adsb-coherent).
#include "adsb/demod/coherent.hpp"

#include <gtest/gtest.h>

#include <algorithm>
#include <bitset>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <vector>

#include "adsb/common/rng.hpp"
#include "adsb/modes/crc24.hpp"

namespace {

namespace coh = adsb::demod::coherent;
using coh::cf;

constexpr double kFs = 2.4e6;
constexpr double kSpu = kFs / 1e6;

double gauss(adsb::Rng& r) {
  const double u1 = 1.0 - r.uniform(), u2 = r.uniform();
  return std::sqrt(-2.0 * std::log(u1)) * std::cos(2.0 * coh::kPi * u2);
}

// Complex white noise of power sigma2 (E|z|^2).
std::vector<cf> noise(std::size_t n, double sigma2, std::uint64_t seed) {
  adsb::Rng r(seed);
  std::vector<cf> y(n);
  const double sd = std::sqrt(sigma2 / 2.0);
  for (auto& v : y) v = cf(sd * gauss(r), sd * gauss(r));
  return y;
}

void finish_crc(std::uint8_t* b, int len, std::uint32_t code = 0) {
  const std::uint32_t crc = adsb::modes::crc24(b, static_cast<std::size_t>(len - 3)) ^ code;
  b[len - 3] = static_cast<std::uint8_t>(crc >> 16);
  b[len - 2] = static_cast<std::uint8_t>(crc >> 8);
  b[len - 1] = static_cast<std::uint8_t>(crc);
}

void df17(std::uint32_t icao, std::uint64_t payload, std::uint8_t* b) {
  coh::header_bytes(17, 5, icao, b);
  for (int k = 0; k < 7; ++k) b[4 + k] = static_cast<std::uint8_t>(payload >> (8 * k));
  finish_crc(b, 14);
}

// Adds an ideal reply (bytes b, nbits) starting at s (Samples coordinates:
// index = s - kJ0 + t * spu) with amplitude amp, carrier f_hz and phase phi.
void plant(std::vector<cf>& y, double s, const std::uint8_t* b, int nbits, double amp, double f_hz, double phi) {
  const double p = s - static_cast<double>(coh::kJ0);
  auto add = [&](double u0, double u1) {
    const double a = p + u0 * kSpu, e = p + u1 * kSpu;
    for (auto k = static_cast<std::int64_t>(std::floor(a - 0.5)); k <= static_cast<std::int64_t>(std::ceil(e + 0.5));
         ++k) {
      const double kd = static_cast<double>(k);
      const double w = coh::overlap(kd - 0.5, kd + 0.5, a, e);
      if (w <= 0 || k < 0 || k >= static_cast<std::int64_t>(y.size())) continue;
      y[static_cast<std::size_t>(k)] += amp * w * std::polar(1.0, phi + 2 * coh::kPi * f_hz * (kd - p) / kFs);
    }
  };
  for (int q = 0; q < 4; ++q) {
    double u0, u1;
    coh::preamble_us(q, u0, u1);
    add(u0, u1);
  }
  for (int i = 0; i < nbits; ++i) {
    double u0, u1;
    coh::half_us(i, coh::bit_of(b, i) ? 0 : 1, u0, u1);
    add(u0, u1);
  }
}

// Mixed down by f_hz (y[k] e^{-j 2 pi f k / fs}).
std::vector<cf> mix(const std::vector<cf>& y, double f_hz) {
  std::vector<cf> out(y.size());
  for (std::size_t k = 0; k < y.size(); ++k) {
    out[k] = y[k] * std::polar(1.0, -2.0 * coh::kPi * f_hz * static_cast<double>(k) / kFs);
  }
  return out;
}

struct Scene {
  std::vector<cf> y;
  std::uint8_t frame[14];
  double s = 40.3;
  double f = 61.7e3;
  double sigma2 = 1e-4;
};

// A DF17 at a per-sample SNR of snr_db in noise.
Scene scene(double snr_db, std::uint64_t seed, std::uint32_t icao = 0xA1B2C3) {
  Scene sc;
  sc.y = noise(600, sc.sigma2, seed);
  df17(icao, 0x1122334455667788ull ^ seed, sc.frame);
  plant(sc.y, sc.s, sc.frame, 112, std::sqrt(sc.sigma2 * std::pow(10.0, snr_db / 10.0)), sc.f, 0.7);
  return sc;
}

bool screen_one(const Scene& sc, const std::uint8_t* hdr, double f_hz, double t_min = 20.0, double rho_min = 0.5) {
  coh::HeaderBank bank(2);
  coh::Rotations r;
  r.set(f_hz);
  EXPECT_TRUE(bank.add(hdr, nullptr, r));
  coh::CandidateSums cs;
  cs.compute(coh::Samples{sc.y.data(), sc.y.size(), kSpu}, sc.s);
  std::uint8_t pass[2] = {};
  bank.screen(cs, sc.sigma2, t_min, rho_min, pass);
  return pass[0] != 0;
}

coh::Decoded decode_one(const Scene& sc, const std::uint8_t* hdr, std::uint32_t icao, double f_hz, double s0,
                        const std::bitset<80>& iids = std::bitset<80>(1)) {
  const std::vector<cf> m = mix(sc.y, f_hz);
  coh::Decoder dec;
  dec.prepare(coh::Samples{m.data(), m.size(), kSpu});
  coh::Decoded d;
  dec.decode(s0, (hdr[0] >> 3), hdr, icao, iids, sc.sigma2, coh::DecodeOptions{}, d);
  return d;
}

TEST(Coherent, PlantedReplyAtItsCarrierIsDetectedAndDecodedStrictly) {
  for (const double snr : {16.0, 11.0}) {
    int strict = 0, accepted = 0;
    for (std::uint64_t seed = 1; seed <= 20; ++seed) {
      const Scene sc = scene(snr, seed);
      std::uint8_t hdr[4];
      coh::header_bytes(17, 5, 0xA1B2C3, hdr);
      EXPECT_TRUE(screen_one(sc, hdr, sc.f)) << seed;
      // Start off by 0.3 samples: the refinement finds it again.
      const coh::Decoded d = decode_one(sc, hdr, 0xA1B2C3, sc.f, sc.s + 0.3);
      EXPECT_NEAR(d.s, sc.s, 0.051) << seed;
      EXPECT_GT(d.t_stat, 20.0);
      EXPECT_GT(d.rho2, 0.5);
      EXPECT_LE(d.rho2, 1.0 + 1e-12);  // Cauchy-Schwarz
      if (d.level >= 0) {
        ++accepted;
        EXPECT_EQ(std::memcmp(d.bytes, sc.frame, 14), 0) << snr << " " << seed;
      }
      strict += d.level == 0 ? 1 : 0;
    }
    if (snr > 15) {
      EXPECT_EQ(strict, 20);
    }
    EXPECT_GE(accepted, snr > 15 ? 20 : 15) << snr;
    EXPECT_GT(strict, 5) << snr;
  }
}

TEST(Coherent, WrongCarrierIsRejected) {
  for (std::uint64_t seed = 1; seed <= 20; ++seed) {
    const Scene sc = scene(15.0, seed);
    std::uint8_t hdr[4];
    coh::header_bytes(17, 5, 0xA1B2C3, hdr);
    ASSERT_TRUE(screen_one(sc, hdr, sc.f));
    // 150 kHz off: the header (40 us) turns through six cycles.
    EXPECT_FALSE(screen_one(sc, hdr, sc.f + 150e3)) << seed;
    EXPECT_FALSE(screen_one(sc, hdr, sc.f - 150e3)) << seed;
    EXPECT_LT(decode_one(sc, hdr, 0xA1B2C3, sc.f + 150e3, sc.s).level, 0) << seed;
  }
}

TEST(Coherent, FakeAddressIsNeverAcceptedStrictly) {
  // A strong reply of one aircraft, searched with other addresses, and pure
  // noise: no level-0 acceptance (that needs a CRC-valid frame of the address).
  int strict = 0;
  adsb::Rng r(99);
  for (std::uint64_t seed = 1; seed <= 200; ++seed) {
    Scene sc = scene(seed % 2 ? 20.0 : -100.0, seed);
    const auto fake = static_cast<std::uint32_t>(r.next() & 0xFFFFFF);
    if (fake == 0xA1B2C3) continue;
    std::uint8_t hdr[4];
    coh::header_bytes(17, 5, fake, hdr);
    const coh::Decoded d = decode_one(sc, hdr, fake, sc.f, sc.s);
    strict += d.level == 0 ? 1 : 0;
    // A one-bit-different address is still not the planted one.
    std::uint8_t near[4];
    coh::header_bytes(17, 5, 0xA1B2C3 ^ 0x000100, near);
    strict += decode_one(sc, near, 0xA1B2C3 ^ 0x000100, sc.f, sc.s).level == 0 ? 1 : 0;
  }
  EXPECT_EQ(strict, 0);
}

TEST(Coherent, Df11NeedsAnInterrogatorCodeThisAircraftUses) {
  std::uint8_t b[7];
  coh::header_bytes(11, 5, 0x4CA123, b);
  finish_crc(b, 7, 5);  // interrogator code 5
  std::bitset<80> zero_only(1), with5;
  with5.set(5);
  EXPECT_FALSE(coh::passes(b, 11, 0x4CA123, zero_only));
  EXPECT_TRUE(coh::passes(b, 11, 0x4CA123, with5));
  EXPECT_FALSE(coh::passes(b, 11, 0x4CA124, with5));  // other address
  EXPECT_FALSE(coh::passes(b, 17, 0x4CA123, with5));  // other format
  std::uint8_t big[7];
  std::memcpy(big, b, 7);
  finish_crc(big, 7, 80);  // syndrome 80: never an interrogator code
  std::bitset<80> all;
  all.set();
  EXPECT_FALSE(coh::passes(big, 11, 0x4CA123, all));

  // End to end: a planted DF11 with code 5 decodes at level 0 only with code 5 accepted.
  Scene sc;
  sc.y = noise(400, sc.sigma2, 7);
  plant(sc.y, sc.s, b, 56, std::sqrt(sc.sigma2 * 100.0), sc.f, 2.0);
  EXPECT_EQ(decode_one(sc, b, 0x4CA123, sc.f, sc.s, with5).level, 0);
  EXPECT_NE(decode_one(sc, b, 0x4CA123, sc.f, sc.s, zero_only).level, 0);
}

TEST(Coherent, AcceptanceLevelsAreOrdered) {
  std::uint8_t good[14];
  df17(0x3C4D5E, 0x0102030405060708ull, good);
  std::uint8_t hdr[4];
  std::memcpy(hdr, good, 4);
  const std::bitset<80> iids(1);
  double rel[112];
  for (int i = 0; i < 112; ++i) rel[i] = 1.0 + 0.01 * i;
  std::uint8_t out[14];

  EXPECT_EQ(coh::accept_level(good, rel, hdr, 17, 0x3C4D5E, iids, 6, out), 0);
  EXPECT_EQ(std::memcmp(out, good, 14), 0);

  // One payload bit wrong and the least reliable: Chase repairs it (level 1).
  std::uint8_t one[14];
  std::memcpy(one, good, 14);
  coh::set_bit(one, 70, !coh::bit_of(one, 70));
  double rel1[112];
  std::memcpy(rel1, rel, sizeof rel);
  rel1[70] = 0.01;
  EXPECT_EQ(coh::accept_level(one, rel1, hdr, 17, 0x3C4D5E, iids, 6, out), 1);
  EXPECT_EQ(std::memcmp(out, good, 14), 0);
  // ... but not when it is outside the Chase pool, nor with Chase off.
  EXPECT_EQ(coh::accept_level(one, rel, hdr, 17, 0x3C4D5E, iids, 6, out), -1);
  EXPECT_EQ(coh::accept_level(one, rel1, hdr, 17, 0x3C4D5E, iids, 0, out), -1);

  // Two address bits wrong (reliable ones): only forcing the header helps (level 2).
  std::uint8_t hb[14];
  std::memcpy(hb, good, 14);
  coh::set_bit(hb, 20, !coh::bit_of(hb, 20));
  coh::set_bit(hb, 9, !coh::bit_of(hb, 9));
  EXPECT_EQ(coh::accept_level(hb, rel, hdr, 17, 0x3C4D5E, iids, 6, out), 2);
  EXPECT_EQ(std::memcmp(out, good, 14), 0);

  // Header wrong and a weak payload bit wrong: level 3.
  coh::set_bit(hb, 70, !coh::bit_of(hb, 70));
  EXPECT_EQ(coh::accept_level(hb, rel1, hdr, 17, 0x3C4D5E, iids, 6, out), 3);
  EXPECT_EQ(std::memcmp(out, good, 14), 0);

  // The forced header is not searched by Chase: with the six least reliable
  // bits all in the header, the weak payload bit (seventh) is still found.
  double rel3[112];
  std::memcpy(rel3, rel1, sizeof rel1);
  for (int i : {1, 3, 9, 12, 20, 25}) rel3[i] = 0.001 * i;
  rel3[70] = 0.05;
  EXPECT_EQ(coh::accept_level(hb, rel3, hdr, 17, 0x3C4D5E, iids, 6, out), 3);
  EXPECT_EQ(std::memcmp(out, good, 14), 0);

  // Three payload bits wrong: nothing.
  std::uint8_t bad[14];
  std::memcpy(bad, good, 14);
  for (int i : {40, 60, 80}) coh::set_bit(bad, i, !coh::bit_of(bad, i));
  EXPECT_EQ(coh::accept_level(bad, rel, hdr, 17, 0x3C4D5E, iids, 6, out), -1);
}

// The original Chase search (partial sort, passes() after every flip).
bool chase_reference(std::uint8_t* b, const double* rel, int nbits, int first, int df, std::uint32_t icao,
                     const std::bitset<80>& iids, int pool_size) {
  std::vector<int> idx;
  for (int i = first; i < nbits; ++i) idx.push_back(i);
  const auto pool = static_cast<std::size_t>(std::min<int>(pool_size, static_cast<int>(idx.size())));
  std::partial_sort(idx.begin(), idx.begin() + static_cast<std::ptrdiff_t>(pool), idx.end(),
                    [&](int x, int z) { return rel[x] < rel[z]; });
  for (std::size_t i = 0; i < pool; ++i) {
    coh::set_bit(b, idx[i], !coh::bit_of(b, idx[i]));
    if (coh::passes(b, df, icao, iids)) return true;
    for (std::size_t k = i + 1; k < pool; ++k) {
      coh::set_bit(b, idx[k], !coh::bit_of(b, idx[k]));
      if (coh::passes(b, df, icao, iids)) return true;
      coh::set_bit(b, idx[k], !coh::bit_of(b, idx[k]));
    }
    coh::set_bit(b, idx[i], !coh::bit_of(b, idx[i]));
  }
  return false;
}

TEST(Coherent, ChaseMatchesTheDirectSearch) {
  adsb::Rng r(5);
  int found = 0;
  for (int trial = 0; trial < 4000; ++trial) {
    const bool long_frame = trial % 2 == 0;
    const int nbits = long_frame ? 112 : 56, df = long_frame ? 17 : 11;
    std::uint8_t b[14] = {};
    coh::header_bytes(df, 5, 0x123456, b);
    for (int k = 4; k < nbits / 8; ++k) b[k] = static_cast<std::uint8_t>(r.next());
    finish_crc(b, nbits / 8, long_frame ? 0 : static_cast<std::uint32_t>(r.below(3)));
    double rel[112];
    for (int i = 0; i < nbits; ++i) rel[i] = r.uniform();
    // Flip 0-3 random bits (sometimes among the least reliable).
    const int flips = static_cast<int>(r.below(4));
    for (int f = 0; f < flips; ++f) {
      const int i = static_cast<int>(r.below(static_cast<std::uint64_t>(nbits)));
      coh::set_bit(b, i, !coh::bit_of(b, i));
      if (r.chance(0.7)) rel[i] = 0.001 * r.uniform();
    }
    std::bitset<80> iids;
    iids.set(0);
    iids.set(1);
    const int first = r.chance(0.5) ? 0 : 32;
    const int pool = static_cast<int>(r.below(9));
    std::uint8_t a[14], c[14];
    std::memcpy(a, b, 14);
    std::memcpy(c, b, 14);
    const bool ra = coh::chase(a, rel, nbits, first, df, 0x123456, iids, pool);
    const bool rc = chase_reference(c, rel, nbits, first, df, 0x123456, iids, pool);
    ASSERT_EQ(ra, rc) << trial;
    ASSERT_EQ(std::memcmp(a, c, 14), 0) << trial;
    found += ra ? 1 : 0;
  }
  EXPECT_GT(found, 500);
}

TEST(Coherent, FastScreenEqualsTheExactOneEvenAtTheThreshold) {
  adsb::Rng r(11);
  std::uint64_t borderline = 0;
  for (int trial = 0; trial < 300; ++trial) {
    // Candidate: a reply of a random aircraft (or noise) at a random fractional start.
    Scene sc;
    sc.y = noise(500, sc.sigma2, 1000 + static_cast<std::uint64_t>(trial));
    sc.s = 30.0 + r.uniform();
    std::uint8_t fr[14];
    df17(static_cast<std::uint32_t>(r.next() & 0xFFFFFF), r.next(), fr);
    if (trial % 3) plant(sc.y, sc.s, fr, 112, std::sqrt(sc.sigma2) * r.uniform(0.5, 8.0), r.uniform(-2e5, 2e5), 1.0);
    // Every fifth: the buffer ends inside the header, so the two halves of
    // the last bits cover different lengths.
    if (trial % 5 == 4) {
      const double bits = 4.0 + static_cast<double>(r.below(28));
      sc.y.resize(static_cast<std::size_t>(sc.s + 8.0 + (8.0 + bits) * kSpu));
    }
    coh::CandidateSums cs;
    cs.compute(coh::Samples{sc.y.data(), sc.y.size(), kSpu}, sc.s);
    coh::HeaderBank bank(40);
    coh::Rotations rot;
    for (int a = 0; a < 19; ++a) {
      std::uint8_t h17[4], h11[4];
      const auto icao = a == 0 ? (std::uint32_t{fr[1]} << 16 | std::uint32_t{fr[2]} << 8 | fr[3])
                               : static_cast<std::uint32_t>(r.next() & 0xFFFFFF);
      coh::header_bytes(17, 5, icao, h17);
      coh::header_bytes(11, static_cast<int>(r.below(8)), icao, h11);
      rot.set(r.uniform(-2e5, 2e5));
      ASSERT_TRUE(bank.add(h17, a % 4 == 3 ? nullptr : h11, rot));
    }
    std::uint8_t h[4] = {0x88, 1, 2, 3}, h2[4] = {0x58, 9, 9, 9};
    EXPECT_FALSE(bank.add(h, h2, rot));  // different addresses
    // Thresholds right at one template's exact values, so the fast path has to defer.
    cf c;
    double w2, e2, wq;
    const std::size_t t0 = static_cast<std::size_t>(r.below(bank.size()));
    bank.correlate(cs, t0, c, w2, e2, wq);
    const double t_exact = std::norm(c) / (sc.sigma2 * w2), rho_exact = std::norm(c) / (wq * e2);
    EXPECT_LE(rho_exact, 1.0 + 1e-12);  // Cauchy-Schwarz
    const double tmins[] = {20.0, t_exact, std::nextafter(t_exact, 0.0), std::nextafter(t_exact, 1e300)};
    const double rhos[] = {0.5, rho_exact * (1 - 1e-12), rho_exact, 0.0};
    for (double tmin : tmins) {
      for (double rho : rhos) {
        std::uint8_t fast[40] = {}, exact[40] = {};
        const std::uint64_t before = bank.exact_checks();
        bank.screen(cs, sc.sigma2, tmin, rho, fast);
        borderline += bank.exact_checks() - before;
        bank.screen_exact(cs, sc.sigma2, tmin, rho, exact);
        for (std::size_t t = 0; t < bank.size(); ++t) ASSERT_EQ(fast[t], exact[t]) << trial << " " << t;
      }
    }
  }
  EXPECT_GT(borderline, 100u);  // the exact path was exercised
}

TEST(Coherent, FastScreenBoundHoldsWhenTheSumCancels) {
  // A very strong reply searched at wrong carriers: |C| is far below the sum
  // of the term magnitudes, so float rounding is large relative to |C|.
  adsb::Rng r(21);
  std::uint64_t borderline = 0;
  for (int trial = 0; trial < 200; ++trial) {
    Scene sc;
    sc.y = noise(500, sc.sigma2, 7000 + static_cast<std::uint64_t>(trial));
    sc.s = 30.0 + r.uniform();
    std::uint8_t fr[14];
    df17(0x777777, r.next(), fr);
    plant(sc.y, sc.s, fr, 112, std::sqrt(sc.sigma2) * 3e4, 10e3, 0.3);
    coh::CandidateSums cs;
    cs.compute(coh::Samples{sc.y.data(), sc.y.size(), kSpu}, sc.s);
    coh::HeaderBank bank(8);
    coh::Rotations rot;
    std::uint8_t h17[4], h11[4];
    coh::header_bytes(17, 5, 0x777777, h17);
    coh::header_bytes(11, 5, 0x777777, h11);
    for (int a = 0; a < 4; ++a) {
      rot.set(10e3 + r.uniform(60e3, 400e3) * (a % 2 ? 1 : -1));
      ASSERT_TRUE(bank.add(h17, h11, rot));
    }
    for (std::size_t t0 = 0; t0 < bank.size(); ++t0) {
      cf c;
      double w2, e2, wq;
      bank.correlate(cs, t0, c, w2, e2, wq);
      const double tmin = std::norm(c) / (sc.sigma2 * w2), rho = std::norm(c) / (wq * e2);
      for (const auto& [tm, rm] : {std::pair{tmin, 0.0}, std::pair{0.0, rho}, std::pair{std::nextafter(tmin, 1e300), 0.0},
                                   std::pair{0.0, std::nextafter(rho, 1e300)}}) {
        std::uint8_t fast[8] = {}, exact[8] = {};
        const std::uint64_t before = bank.exact_checks();
        bank.screen(cs, sc.sigma2, tm, rm, fast);
        borderline += bank.exact_checks() - before;
        bank.screen_exact(cs, sc.sigma2, tm, rm, exact);
        ASSERT_EQ(fast[t0], exact[t0]) << trial << " " << t0;
        for (std::size_t t = 0; t < bank.size(); ++t) ASSERT_EQ(fast[t], exact[t]);
      }
    }
  }
  EXPECT_GT(borderline, 1000u);
}

TEST(Coherent, FastScreenMarginsCoverNearlyCancellingSums) {
  // Huge terms that cancel almost exactly after rotation: float rounding is
  // then many times |C|, and only the error bound keeps the fast path right.
  adsb::Rng r(77);
  std::uint64_t borderline = 0;
  for (int trial = 0; trial < 300; ++trial) {
    std::uint8_t h[4];
    coh::header_bytes(17, 5, static_cast<std::uint32_t>(r.next() & 0xFFFFFF), h);
    coh::Rotations rot;
    rot.set(r.uniform(-2e5, 2e5));
    coh::CandidateSums cs{};
    const double X = r.uniform(1.0, 1e6), big_pre = trial % 2 ? 1e5 : 1.0;
    for (int q = 0; q < 4; ++q) {
      const cf v = (q % 2 ? -1.0 : 1.0) * X * big_pre * std::conj(rot.p[q]) + cf(r.uniform(-1, 1), r.uniform(-1, 1)) * 1e-3;
      cs.hp_re[q] = v.real();
      cs.hp_im[q] = v.imag();
      cs.wp[q] = 1.2;
      cs.ep[q] = std::norm(v);
      cs.qp[q] = 1.2;
    }
    for (int i = 0; i < 32; ++i) {
      for (int hh = 0; hh < 2; ++hh) {
        const cf v = (i % 2 ? -1.0 : 1.0) * X * std::conj(rot.b[hh][i]) + cf(r.uniform(-1, 1), r.uniform(-1, 1)) * 1e-3;
        cs.hb_re[hh][i] = v.real();
        cs.hb_im[hh][i] = v.imag();
        cs.wb[hh][i] = 1.0 + 0.4 * r.uniform();
        cs.eb[hh][i] = std::norm(v);
        cs.qb[hh][i] = 1.2 + 0.1 * r.uniform();
      }
    }
    coh::HeaderBank bank(1);
    ASSERT_TRUE(bank.add(h, nullptr, rot));
    cf c;
    double w2, e2, wq;
    bank.correlate(cs, 0, c, w2, e2, wq);
    const double sigma2 = 1e-6;
    const double tmin = std::norm(c) / (sigma2 * w2), rho = std::norm(c) / (wq * e2);
    for (const auto& [tm, rm] : {std::pair{tmin, 0.0}, std::pair{0.0, rho}, std::pair{std::nextafter(tmin, 1e300), 0.0},
                                 std::pair{0.0, std::nextafter(rho, 1e300)}, std::pair{tmin * 0.999, 0.0},
                                 std::pair{tmin * 1.001, 0.0}}) {
      std::uint8_t fast = 0, exact = 0;
      const std::uint64_t before = bank.exact_checks();
      bank.screen(cs, sigma2, tm, rm, &fast);
      borderline += bank.exact_checks() - before;
      bank.screen_exact(cs, sigma2, tm, rm, &exact);
      ASSERT_EQ(fast, exact) << trial << " " << tm << " " << rm;
    }
  }
  EXPECT_GT(borderline, 500u);
}

TEST(Coherent, RotationsTakeTheCarrierOff) {
  // A reply at carrier f: every interval sum times its rotation has the same phase.
  for (const double f : {-180e3, -20e3, 75e3, 210e3}) {
    Scene sc;
    sc.y.assign(500, cf{});
    std::uint8_t fr[14];
    df17(0x123123, 0xFFFFFFFFFFFFFFFFull, fr);  // first-half pulses on every payload bit
    plant(sc.y, sc.s, fr, 112, 1.0, f, 0.4);
    coh::CandidateSums cs;
    cs.compute(coh::Samples{sc.y.data(), sc.y.size(), kSpu}, sc.s);
    coh::Rotations rot;
    rot.set(f);
    const double ref = std::arg(cf(cs.hp_re[0], cs.hp_im[0]) * rot.p[0]);
    auto close = [&](cf v) { return std::abs(std::remainder(std::arg(v) - ref, 2 * coh::kPi)) < 0.25; };
    for (int q = 1; q < 4; ++q) EXPECT_TRUE(close(cf(cs.hp_re[q], cs.hp_im[q]) * rot.p[q])) << f << " " << q;
    for (int i = 0; i < 32; ++i) {
      const int hh = coh::bit_of(fr, i) ? 0 : 1;
      EXPECT_TRUE(close(cf(cs.hb_re[hh][i], cs.hb_im[hh][i]) * rot.b[hh][i])) << f << " " << i;
    }
  }
}

TEST(Coherent, DecodeStopsWhenTheRefinedStartFailsEitherTest) {
  const Scene sc = scene(16.0, 3);
  std::uint8_t hdr[4];
  coh::header_bytes(17, 5, 0xA1B2C3, hdr);
  const std::vector<cf> m = mix(sc.y, sc.f);
  coh::Decoder dec;
  dec.prepare(coh::Samples{m.data(), m.size(), kSpu});
  coh::Decoded d;
  coh::DecodeOptions o;
  ASSERT_TRUE(dec.decode(sc.s, 17, hdr, 0xA1B2C3, std::bitset<80>(1), sc.sigma2, o, d));
  EXPECT_EQ(d.level, 0);
  o.t_min = d.t_stat * 1.01;  // rho still passes
  EXPECT_FALSE(dec.decode(sc.s, 17, hdr, 0xA1B2C3, std::bitset<80>(1), sc.sigma2, o, d));
  EXPECT_EQ(d.level, -1);
  o.t_min = 20.0;
  o.rho_min = d.rho2 * 1.01;  // T still passes
  EXPECT_FALSE(dec.decode(sc.s, 17, hdr, 0xA1B2C3, std::bitset<80>(1), sc.sigma2, o, d));
  EXPECT_EQ(d.level, -1);
}

TEST(Coherent, SamplesBarelyTouchedFadeOutOfTheCorrelationTest) {
  // Constant samples of power 4; a 0.5 us pulse interval at start 1.49 is
  // [9.49, 10.69) in sample units (kJ0 offset 8, 2.4 MS/s): sample 9
  // ([8.5, 9.5)) covered by 0.01 (below kEdge: power weight 0.01 / kEdge),
  // sample 10 by 1, sample 11 by 0.19.
  std::vector<cf> y(40, cf(2.0, 0.0));
  const coh::Samples in{y.data(), y.size(), kSpu};
  double w2 = 0, e2 = 0, wq = 0;
  const cf v = coh::interval_sum(in, 1.49, 0.0, 0.5, &w2, &e2, &wq);
  EXPECT_NEAR(v.real(), 2.0 * 1.2, 1e-12);
  EXPECT_NEAR(w2, 0.01 * 0.01 + 1.0 + 0.19 * 0.19, 1e-12);
  EXPECT_NEAR(e2, 4.0 * (0.01 / 0.025) + 4.0 + 4.0, 1e-12);  // kEdge = 0.025
  EXPECT_NEAR(wq, 0.01 * 0.025 + 1.0 + 0.19 * 0.19, 1e-12);
  // At the boundary the barely touched sample adds nothing.
  w2 = e2 = wq = 0;
  coh::interval_sum(in, 1.5, 0.0, 0.5, &w2, &e2, &wq);
  EXPECT_NEAR(e2, 8.0, 1e-12);
  EXPECT_NEAR(wq, 1.0 + 0.2 * 0.2, 1e-12);
}

// The detection statistics computed straight from their definition (top of
// coherent.hpp), at carrier 0: C = sum w y, rho2 = |C|^2 / (sum w^2 / v *
// sum v |y|^2), v = min(1, w / 0.025), over the preamble and header pulses.
struct Stats {
  double t, rho2;
};
Stats reference_stats(const std::vector<cf>& y, double s, const std::uint8_t* hdr, double sigma2, double spu = kSpu) {
  cf c{};
  double w2 = 0, wq = 0, e2 = 0;
  auto add = [&](double u0, double u1) {
    const double a = s + 8.0 + u0 * spu, b = s + 8.0 + u1 * spu;
    for (std::size_t k = 0; k < y.size(); ++k) {
      const double kd = static_cast<double>(k);
      const double w = std::max(0.0, std::min(kd + 0.5, b) - std::max(kd - 0.5, a));
      if (w <= 0) continue;
      const double v = std::min(1.0, w / 0.025);
      c += w * y[k];
      w2 += w * w;
      wq += w * w / v;
      e2 += v * std::norm(y[k]);
    }
  };
  for (int q = 0; q < 4; ++q) {
    double u0, u1;
    coh::preamble_us(q, u0, u1);
    add(u0, u1);
  }
  for (int i = 0; i < 32; ++i) {
    double u0, u1;
    coh::half_us(i, coh::bit_of(hdr, i) ? 0 : 1, u0, u1);
    add(u0, u1);
  }
  return {std::norm(c) / (sigma2 * w2), std::norm(c) / (wq * e2)};
}

TEST(Coherent, DetectionTestsFollowTheirDefinition) {
  adsb::Rng r(5);
  int small_overlap = 0;
  for (int trial = 0; trial < 200; ++trial) {
    // The first 40 at 2 MS/s, where every pulse is one sample long, so every
    // interval end shares one phase: a strong reply with every barely touched
    // sample covered by kEdge / 2, where sum w^2 / v and sum w^2 differ most.
    const bool edge = trial < 40;
    const double spu = edge ? 2.0 : kSpu;
    Scene sc = scene(r.uniform(3.0, 20.0), 300 + static_cast<std::uint64_t>(trial));
    sc.y = mix(sc.y, sc.f);
    std::uint8_t hdr[4];
    coh::header_bytes(17, 5, 0xA1B2C3, hdr);
    // Starts where some interval end is within kEdge of a sample boundary.
    double s = 40.1 + 0.2 * static_cast<double>(r.below(5)) + r.uniform(-0.03, 0.03);
    if (edge) {
      s = 40.5 + static_cast<double>(r.below(3)) + (trial % 2 ? 0.0125 : -0.0125);
      // Ideal pulses (no noise but a little) starting at s.
      for (auto& v : sc.y) v *= 0.01;
      const double p = s + 8.0;
      auto pulse = [&](double u0, double u1) {
        for (std::size_t k = 0; k < sc.y.size(); ++k) {
          const double kd = static_cast<double>(k);
          const double w = std::max(0.0, std::min(kd + 0.5, p + u1 * spu) - std::max(kd - 0.5, p + u0 * spu));
          sc.y[k] += w * cf(0.6, -0.8);
        }
      };
      for (int q = 0; q < 4; ++q) {
        double u0, u1;
        coh::preamble_us(q, u0, u1);
        pulse(u0, u1);
      }
      for (int i = 0; i < 32; ++i) {
        double u0, u1;
        coh::half_us(i, coh::bit_of(hdr, i) ? 0 : 1, u0, u1);
        pulse(u0, u1);
      }
    } else {
      const double f = std::fabs(std::remainder(s + 8.0 - 0.5, 0.2));
      small_overlap += f < 0.025 ? 1 : 0;
    }
    const Stats ref = reference_stats(sc.y, s, hdr, sc.sigma2, spu);
    const coh::Samples in{sc.y.data(), sc.y.size(), spu};
    coh::CandidateSums cs;
    cs.compute(in, s);
    coh::HeaderBank bank(1);
    coh::Rotations rot;
    rot.set(0.0);
    ASSERT_TRUE(bank.add(hdr, nullptr, rot));
    for (const double k : {1.0 - 1e-9, 1.0 + 1e-9}) {
      std::uint8_t fast = 2, exact = 2;
      bank.screen(cs, sc.sigma2, 0.0, ref.rho2 * k, &fast);
      bank.screen_exact(cs, sc.sigma2, 0.0, ref.rho2 * k, &exact);
      EXPECT_EQ(exact, k < 1.0 ? 1 : 0) << trial;
      EXPECT_EQ(fast, exact) << trial;
      bank.screen_exact(cs, sc.sigma2, ref.t * k, 0.0, &exact);
      EXPECT_EQ(exact, k < 1.0 ? 1 : 0) << trial;
    }
    // The decoder's statistics at its refined start.
    coh::Decoder dec;
    dec.prepare(in);
    coh::Decoded d;
    coh::DecodeOptions o;
    o.t_min = 0.0;
    o.rho_min = 1e-9;
    dec.decode(s, 17, hdr, 0xA1B2C3, std::bitset<80>(1), sc.sigma2, o, d);
    const Stats at = reference_stats(sc.y, d.s, hdr, sc.sigma2, spu);
    EXPECT_NEAR(d.rho2, at.rho2, 1e-9 * at.rho2) << trial;
    EXPECT_NEAR(d.t_stat, at.t, 1e-9 * at.t) << trial;
  }
  EXPECT_GT(small_overlap, 80);
}

TEST(Coherent, DetectionTestsAreContinuousInTheStart) {
  // Starts where an interval end falls on a sample boundary (start + 8 +
  // 1.2 m = k + 0.5 at 2.4 MS/s), and starts 1e-12 samples away. A sample an
  // interval touches by 1e-12 must add next to nothing to the statistics; it
  // used to add its whole power to sum |y|^2, moving rho2 by about 1%, so the
  // accept decision depended on rounding in the start.
  const double starts[] = {40.0, 40.1, 40.3, 40.5, 40.7, 40.9, 41.2};
  int checked = 0;
  for (std::uint64_t seed = 1; seed <= 6; ++seed) {
    for (const double s0 : starts) {
      Scene sc = scene(12.0, seed);
      std::uint8_t hdr[4];
      coh::header_bytes(17, 5, 0xA1B2C3, hdr);
      const std::vector<cf> m = mix(sc.y, sc.f);
      const coh::Samples in{m.data(), m.size(), kSpu};
      coh::HeaderBank bank(2);
      coh::Rotations rot;
      rot.set(0.0);
      ASSERT_TRUE(bank.add(hdr, nullptr, rot));
      coh::Decoder dec;
      dec.prepare(in);
      for (const double d : {1e-12, -1e-12}) {
        // Screen: the same decision for every threshold on a fine grid.
        coh::CandidateSums ca, cb;
        ca.compute(in, s0);
        cb.compute(in, s0 + d);
        for (int g = 1; g < 1000; ++g) {
          const double rho_min = g / 1000.0;
          std::uint8_t pa = 0, pb = 0;
          bank.screen_exact(ca, sc.sigma2, 0.0, rho_min, &pa);
          bank.screen_exact(cb, sc.sigma2, 0.0, rho_min, &pb);
          ASSERT_EQ(pa, pb) << seed << " " << s0 << " " << d << " rho_min " << rho_min;
        }
        // Decoder: same refined step, statistics within rounding, same frame.
        coh::Decoded da, db;
        coh::DecodeOptions o;
        o.t_min = 0.0;
        o.rho_min = 1e-9;
        dec.decode(s0, 17, hdr, 0xA1B2C3, std::bitset<80>(1), sc.sigma2, o, da);
        dec.decode(s0 + d, 17, hdr, 0xA1B2C3, std::bitset<80>(1), sc.sigma2, o, db);
        ASSERT_NEAR(da.s, db.s, 1e-9) << seed << " " << s0;
        EXPECT_NEAR(da.rho2, db.rho2, 1e-9 * da.rho2) << seed << " " << s0 << " " << d;
        EXPECT_NEAR(da.t_stat, db.t_stat, 1e-9 * da.t_stat) << seed << " " << s0 << " " << d;
        EXPECT_EQ(da.level, db.level);
        EXPECT_EQ(std::memcmp(da.bytes, db.bytes, 14), 0);
        ++checked;
      }
    }
  }
  EXPECT_EQ(checked, 6 * 7 * 2);
}

TEST(Coherent, BankTemplatesKeepTheirOrderAndClearResets) {
  coh::HeaderBank bank(5);
  coh::Rotations rot;
  rot.set(1e3);
  std::uint8_t a17[4], a11[4], b17[4];
  coh::header_bytes(17, 5, 0x111111, a17);
  coh::header_bytes(11, 2, 0x111111, a11);
  coh::header_bytes(17, 6, 0x222222, b17);
  ASSERT_TRUE(bank.add(a17, a11, rot));
  ASSERT_TRUE(bank.add(b17, nullptr, rot));
  ASSERT_TRUE(bank.add(a17, a11, rot));
  EXPECT_EQ(bank.size(), 5u);
  EXPECT_FALSE(bank.add(b17, nullptr, rot));  // full
  EXPECT_EQ(std::memcmp(bank.header(1), a11, 4), 0);
  EXPECT_EQ(std::memcmp(bank.header(2), b17, 4), 0);
  EXPECT_EQ(std::memcmp(bank.header(4), a11, 4), 0);
  bank.clear();
  EXPECT_EQ(bank.size(), 0u);
  ASSERT_TRUE(bank.add(b17, nullptr, rot));
  EXPECT_EQ(std::memcmp(bank.header(0), b17, 4), 0);
}

TEST(Coherent, StartRefinementEqualsTheExactSearch) {
  adsb::Rng r(3);
  for (int trial = 0; trial < 400; ++trial) {
    Scene sc;
    sc.y = noise(420, sc.sigma2, 50 + static_cast<std::uint64_t>(trial));
    sc.s = 20.0 + 2.0 * r.uniform();
    std::uint8_t fr[14];
    df17(0xABCDEF, r.next(), fr);
    if (trial % 4) plant(sc.y, sc.s, fr, 112, std::sqrt(sc.sigma2) * r.uniform(1.0, 30.0), 0.0, r.uniform(0, 6));
    // Every fourth: a constant signal, where many steps tie.
    if (trial % 10 == 0) std::fill(sc.y.begin(), sc.y.end(), cf(0.25, -0.5));
    coh::Decoder dec;
    dec.prepare(coh::Samples{sc.y.data(), sc.y.size(), kSpu});
    const double s0 = sc.s + r.uniform(-0.4, 0.4);
    // Also starts so early or late that the search leaves the buffer.
    const double starts[] = {s0, -7.9, static_cast<double>(sc.y.size()) - 8.0 - 50.0};
    for (double st : starts) EXPECT_EQ(dec.refine(st, fr), dec.refine_exact(st, fr)) << trial << " " << st;
  }
}

}  // namespace
