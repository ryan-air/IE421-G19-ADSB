#pragma once

#include <algorithm>
#include <cmath>

namespace adsb::demod {

// Independent Gaussian approximation for the two integrated PPM half-chips.
// Under bit 1, their means are (noise + pulse, noise); bit 0 reverses them.
// Equal variances give log P(samples | 1) / P(samples | 0) below. The caller
// estimates chip variance from the preamble's quiet intervals and adds a
// signal-dependent floor for model error (multipath, timing and clipping).
[[nodiscard]] inline float channel_bit_log_odds(float first, float second,
                                                 float pulse, float chip_variance) noexcept {
  if (!(pulse > 0.0f) || !(chip_variance > 0.0f)) return 0.0f;
  return std::clamp(pulse * (first - second) / chip_variance, -32.0f, 32.0f);
}

// A prior of p that a stable field repeats gives log(p/(1-p)) in favour of
// the previous bit. Keeping it finite lets strong contrary RF evidence win.
[[nodiscard]] inline float bit_log_odds_with_prior(float channel_log_odds,
                                                    bool previous_bit,
                                                    float repeat_probability) noexcept {
  if (!(repeat_probability > 0.5f && repeat_probability < 1.0f)) return channel_log_odds;
  const float prior = std::log(repeat_probability / (1.0f - repeat_probability));
  return channel_log_odds + (previous_bit ? prior : -prior);
}

[[nodiscard]] inline float bit_probability_one(float log_odds) noexcept {
  return 1.0f / (1.0f + std::exp(-log_odds));
}

// Negative log-posterior difference between flipping a hard bit and keeping
// it. A negative cost means the posterior prefers the opposite bit.
[[nodiscard]] inline float bit_flip_cost(bool hard_bit, float posterior_log_odds) noexcept {
  return hard_bit ? posterior_log_odds : -posterior_log_odds;
}

}  // namespace adsb::demod
