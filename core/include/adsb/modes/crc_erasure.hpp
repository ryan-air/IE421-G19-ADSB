#pragma once
// Filling erased bits of a Mode S frame from its CRC.
//
// The 24-bit syndrome is linear over GF(2) in the frame's bits, so with the
// erased bits set to 0, the erased values e_u must satisfy
//   sum_u e_u * syndrome(bit pos[u] alone) = syndrome(frame).
// solve_erasures() finds them by Gaussian elimination. It succeeds only when
// the solution is unique (the erased bits' syndromes are independent) and
// the system is consistent; with n erased bits, 24 - n parity checks are
// left to catch wrong decided bits. Used by adsb-sic's erasure search.
#include <cstdint>
#include "adsb/modes/crc24.hpp"

namespace adsb::modes {

// Syndrome of a 112-bit frame holding only bit i (bit 0 = first bit sent).
struct SyndromeTable {
  std::uint32_t bit[112] = {};
  SyndromeTable() noexcept {
    for (int i = 0; i < 112; ++i) {
      std::uint8_t f[14] = {};
      f[i / 8] = static_cast<std::uint8_t>(0x80u >> (i % 8));
      bit[i] = crc24_syndrome(f, 14);
    }
  }
};

// Erased bit positions pos[0..n) (0 <= pos < 112, n <= 32), target = the
// syndrome of the frame with those bits 0. On success *out holds the
// values (bit u = value of pos[u]). False: no solution, or more than one.
[[nodiscard]] inline bool solve_erasures(const SyndromeTable& t, const int* pos, int n, std::uint32_t target,
                                         std::uint32_t* out) noexcept {
  if (n < 0 || n > 32) return false;
  std::uint32_t piv_v[24] = {}, piv_c[24] = {};  // reduced rows, indexed by their leading bit
  for (int u = 0; u < n; ++u) {
    std::uint32_t v = t.bit[pos[u]];
    std::uint32_t c = 1u << u;
    for (int b = 23; b >= 0 && v != 0; --b) {
      if ((v >> b & 1u) == 0) continue;
      if (piv_v[b] != 0) {
        v ^= piv_v[b];
        c ^= piv_c[b];
      } else {
        piv_v[b] = v;
        piv_c[b] = c;
        c = 0;
        break;
      }
    }
    if (c != 0) return false;  // this bit's syndrome depends on the others: not unique
  }
  std::uint32_t c = 0;
  for (int b = 23; b >= 0; --b) {
    if ((target >> b & 1u) == 0) continue;
    if (piv_v[b] == 0) return false;  // inconsistent
    target ^= piv_v[b];
    c ^= piv_c[b];
  }
  *out = c;
  return true;
}

}  // namespace adsb::modes
