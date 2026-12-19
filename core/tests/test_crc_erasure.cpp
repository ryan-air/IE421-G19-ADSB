#include "adsb/modes/crc_erasure.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <cstring>

#include "adsb/common/rng.hpp"
#include "adsb/modes/crc24.hpp"

namespace {

using adsb::modes::SyndromeTable;
using adsb::modes::solve_erasures;

// A random DF17 with a correct CRC.
void random_df17(adsb::Rng& rng, std::uint8_t f[14]) {
  for (int i = 0; i < 11; ++i) f[i] = static_cast<std::uint8_t>(rng.next() & 0xFFu);
  f[0] = 0x8D;
  const std::uint32_t crc = adsb::modes::crc24(f, 11);
  f[11] = static_cast<std::uint8_t>(crc >> 16);
  f[12] = static_cast<std::uint8_t>(crc >> 8);
  f[13] = static_cast<std::uint8_t>(crc);
}

int bit(const std::uint8_t* f, int i) { return (f[i / 8] >> (7 - i % 8)) & 1; }
void clear(std::uint8_t* f, int i) { f[i / 8] = static_cast<std::uint8_t>(f[i / 8] & ~(0x80u >> (i % 8))); }
void flip(std::uint8_t* f, int i) { f[i / 8] = static_cast<std::uint8_t>(f[i / 8] ^ (0x80u >> (i % 8))); }

// n distinct random positions in [5, 112).
void positions(adsb::Rng& rng, int n, int* pos) {
  for (int u = 0; u < n; ++u) {
    bool again = true;
    while (again) {
      pos[u] = 5 + static_cast<int>(rng.next() % 107);
      again = false;
      for (int v = 0; v < u; ++v) again = again || pos[v] == pos[u];
    }
  }
}

TEST(CrcErasure, SyndromeTableIsTheCrcOfSingleBits) {
  const SyndromeTable t;
  std::uint8_t f[14] = {};
  f[13] = 0x01;  // the last parity bit alone: syndrome 1
  EXPECT_EQ(t.bit[111], adsb::modes::crc24_syndrome(f, 14));
  EXPECT_EQ(t.bit[111], 1u);
  for (int i = 0; i < 112; ++i) EXPECT_NE(t.bit[i], 0u) << i;
}

TEST(CrcErasure, ErasedBitsAreRecovered) {
  const SyndromeTable t;
  adsb::Rng rng(42);
  int recovered = 0, refused = 0;
  for (int trial = 0; trial < 2000; ++trial) {
    std::uint8_t f[14], g[14];
    random_df17(rng, f);
    const int n = 1 + static_cast<int>(rng.next() % 16);
    int pos[32];
    positions(rng, n, pos);
    std::memcpy(g, f, 14);
    for (int u = 0; u < n; ++u) clear(g, pos[u]);
    std::uint32_t sol = 0;
    if (!solve_erasures(t, pos, n, adsb::modes::crc24_syndrome(g, 14), &sol)) {
      ++refused;  // possible only when the erased syndromes are dependent
      continue;
    }
    for (int u = 0; u < n; ++u) ASSERT_EQ(static_cast<int>(sol >> u & 1u), bit(f, pos[u])) << trial;
    ++recovered;
  }
  // Up to 16 random positions are almost always independent; near 24 a
  // random set is often dependent (then refused, never solved wrongly).
  EXPECT_GT(recovered, 1980);
  EXPECT_LT(refused, 20);
}

TEST(CrcErasure, MoreThanTwentyFourErasuresAreNeverUnique) {
  const SyndromeTable t;
  adsb::Rng rng(7);
  int pos[32];
  positions(rng, 25, pos);
  std::uint32_t sol = 0;
  EXPECT_FALSE(solve_erasures(t, pos, 25, 0, &sol));
  EXPECT_FALSE(solve_erasures(t, pos, 33, 0, &sol));
  EXPECT_FALSE(solve_erasures(t, pos, -1, 0, &sol));
}

TEST(CrcErasure, ADependentSetIsRefusedEvenWhenConsistent) {
  // The generator polynomial 0x1FFF409 (25 bits, 16 ones) placed at the end
  // of the frame is a codeword: the syndromes of its 16 one-bits sum to 0,
  // so those 16 erasures have two solutions (all zero, or the codeword).
  const SyndromeTable t;
  int pos[16];
  int n = 0;
  for (int i = 0; i < 25; ++i)
    if (0x1FFF409u >> (24 - i) & 1u) pos[n++] = 87 + i;
  ASSERT_EQ(n, 16);
  std::uint32_t sum = 0;
  for (int u = 0; u < n; ++u) sum ^= t.bit[pos[u]];
  ASSERT_EQ(sum, 0u);
  std::uint32_t sol = 0;
  EXPECT_FALSE(solve_erasures(t, pos, n, 0, &sol));
  EXPECT_TRUE(solve_erasures(t, pos, n - 1, 0, &sol));  // one fewer: independent
  EXPECT_EQ(sol, 0u);
}

TEST(CrcErasure, AWrongDecidedBitIsUsuallyCaught) {
  // With n erasures, 24 - n parity checks remain: a wrong bit outside the
  // erased set makes the system inconsistent unless its syndrome lies in
  // the span of the erased ones (about 2^(n-24) of the time).
  const SyndromeTable t;
  adsb::Rng rng(9);
  int caught = 0;
  const int trials = 2000;
  for (int trial = 0; trial < trials; ++trial) {
    std::uint8_t f[14];
    random_df17(rng, f);
    int pos[13];
    positions(rng, 13, pos);  // 12 erased + 1 wrong
    flip(f, pos[12]);
    for (int u = 0; u < 12; ++u) clear(f, pos[u]);
    std::uint32_t sol = 0;
    if (!solve_erasures(t, pos, 12, adsb::modes::crc24_syndrome(f, 14), &sol)) ++caught;
  }
  EXPECT_GE(caught, trials - 5);  // expected misses ~ trials / 4096
}

TEST(CrcErasure, NoErasuresChecksTheFrame) {
  const SyndromeTable t;
  adsb::Rng rng(3);
  std::uint8_t f[14];
  random_df17(rng, f);
  std::uint32_t sol = 1;
  EXPECT_TRUE(solve_erasures(t, nullptr, 0, adsb::modes::crc24_syndrome(f, 14), &sol));
  EXPECT_EQ(sol, 0u);
  flip(f, 40);
  EXPECT_FALSE(solve_erasures(t, nullptr, 0, adsb::modes::crc24_syndrome(f, 14), &sol));
}

}  // namespace
