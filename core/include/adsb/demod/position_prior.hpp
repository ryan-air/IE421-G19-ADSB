#pragma once

// A clean-frame-only airborne CPR track for scoring candidate repairs. CPR
// fractions are not geographic coordinates: decode a complete candidate
// against a recent reference before comparing it with predicted position.

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <optional>

#include "adsb/modes/cpr.hpp"
#include "adsb/modes/decoder.hpp"

namespace adsb::demod {

class PositionPrior {
 public:
  // Called only for a CRC-clean, unmodified DF17 frame. A global even/odd
  // pair establishes the first reference; subsequent clean positions may
  // update it locally. Return the accepted CPR fix so predictor comparisons
  // can use exactly the same observations. Repaired frames must never call this.
  std::optional<modes::LatLon> observe(const std::uint8_t* frame, std::uint64_t now,
                                       double sample_rate_hz) noexcept {
    modes::DecodedMsg msg;
    if (modes::decode(frame, 14, msg) != modes::DecodeStatus::kOk ||
        !msg.has(modes::kFieldCpr) || msg.cpr_surface || !airborne_tc(msg.tc)) return std::nullopt;
    if (has_position_ && now <= position_time_) return std::nullopt;

    const auto age = [&](std::uint64_t t) {
      return now >= t ? static_cast<double>(now - t) / sample_rate_hz : 1e9;
    };
    const modes::CprFrame other = msg.cpr.odd ? even_ : odd_;
    const bool other_valid = msg.cpr.odd ? have_even_ : have_odd_;
    const std::uint64_t other_time = msg.cpr.odd ? even_time_ : odd_time_;
    std::optional<modes::LatLon> fix;
    if (other_valid && age(other_time) <= 10.0) {
      fix = msg.cpr.odd ? modes::cpr_global_airborne(other, msg.cpr, true)
                        : modes::cpr_global_airborne(msg.cpr, other, false);
    }
    if (!fix && has_position_ && age(position_time_) <= 10.0)
      fix = modes::cpr_local_airborne(msg.cpr, predict(now, sample_rate_hz));

    // A clean position may still be implausible (or the CPR pairing may be
    // wrong). Do not let it poison the prior, but retain its parity slot.
    if (fix) {
      const double dt = has_position_ ? age(position_time_) : 0.0;
      const double distance = has_position_ ? distance_nm(position_, *fix) : 0.0;
      if (!has_position_ || distance <= 0.5 + 700.0 * dt / 3600.0) {
        if (has_position_ && dt >= 0.2 && dt <= 10.0) {
          const double east = std::remainder(fix->lon - position_.lon, 360.0) * 60.0 *
                              std::cos(position_.lat * kRadians);
          const double north = (fix->lat - position_.lat) * 60.0;
          east_nm_s_ = east / dt;
          north_nm_s_ = north / dt;
          have_velocity_ = true;
        }
        position_ = *fix;
        position_time_ = now;
        has_position_ = true;
      } else {
        fix.reset();
      }
    }
    if (msg.cpr.odd) { odd_ = msg.cpr; odd_time_ = now; have_odd_ = true; }
    else { even_ = msg.cpr; even_time_ = now; have_even_ = true; }
    return fix;
  }

  [[nodiscard]] bool recent(std::uint64_t now, double sample_rate_hz) const noexcept {
    return has_position_ && now >= position_time_ &&
           static_cast<double>(now - position_time_) / sample_rate_hz <= 10.0;
  }

  struct Reference {
    modes::LatLon position;
    double age_s;
  };

  [[nodiscard]] std::optional<Reference> reference(std::uint64_t now, double sample_rate_hz) const noexcept {
    if (!recent(now, sample_rate_hz) || now == position_time_) return std::nullopt;
    return Reference{position_, static_cast<double>(now - position_time_) / sample_rate_hz};
  }

  [[nodiscard]] static std::optional<modes::LatLon> local_candidate(const std::uint8_t* frame,
                                                                    modes::LatLon reference) noexcept {
    modes::DecodedMsg msg;
    if (modes::decode(frame, 14, msg) != modes::DecodeStatus::kOk || msg.df != 17 ||
        !msg.has(modes::kFieldCpr) || msg.cpr_surface || !airborne_tc(msg.tc)) return std::nullopt;
    const auto position = modes::cpr_local_airborne(msg.cpr, reference);
    if (!(distance_nm(reference, position) <= 20.0)) return std::nullopt;
    return position;
  }

  // Read-only forecast for comparing predictors at the same timestamp.
  [[nodiscard]] std::optional<modes::LatLon> forecast(std::uint64_t now, double sample_rate_hz) const noexcept {
    if (!recent(now, sample_rate_hz)) return std::nullopt;
    return predict(now, sample_rate_hz);
  }

  // Negative log spatial likelihood up to a constant, for a CRC-valid
  // candidate. nullopt means it does not fit this established track. The
  // generous uncertainty allows turns and CPR quantization; this is a
  // ranking/gating heuristic, not a calibrated probability of correctness.
  [[nodiscard]] std::optional<double> penalty(const std::uint8_t* frame, std::uint64_t now,
                                               double sample_rate_hz) const noexcept {
    if (!recent(now, sample_rate_hz)) return std::nullopt;
    modes::DecodedMsg msg;
    if (modes::decode(frame, 14, msg) != modes::DecodeStatus::kOk ||
        !msg.has(modes::kFieldCpr) || msg.cpr_surface || !airborne_tc(msg.tc)) return std::nullopt;
    const double age = static_cast<double>(now - position_time_) / sample_rate_hz;
    const modes::LatLon expected = predict(now, sample_rate_hz);
    const modes::LatLon observed = modes::cpr_local_airborne(msg.cpr, expected);
    const double d = distance_nm(expected, observed);
    const double sigma = 0.5 + 0.08 * age;  // NM; grows with time since the last clean fix
    if (d > 4.0 * sigma || d > 20.0) return std::nullopt;
    return 0.5 * (d / sigma) * (d / sigma);
  }

 private:
  static constexpr double kRadians = 0.017453292519943295;
  static bool airborne_tc(std::uint8_t tc) noexcept {
    return (tc >= 9 && tc <= 18) || (tc >= 20 && tc <= 22);
  }
  static double distance_nm(modes::LatLon a, modes::LatLon b) noexcept {
    const double north = (b.lat - a.lat) * 60.0;
    const double east = std::remainder(b.lon - a.lon, 360.0) * 60.0 *
                        std::cos((a.lat + b.lat) * 0.5 * kRadians);
    return std::hypot(north, east);
  }
  modes::LatLon predict(std::uint64_t now, double sample_rate_hz) const noexcept {
    modes::LatLon p = position_;
    if (have_velocity_) {
      const double dt = static_cast<double>(now - position_time_) / sample_rate_hz;
      p.lat += north_nm_s_ * dt / 60.0;
      const double c = std::cos(position_.lat * kRadians);
      if (std::fabs(c) > 0.05) p.lon = std::remainder(p.lon + east_nm_s_ * dt / (60.0 * c), 360.0);
    }
    return p;
  }

  modes::CprFrame even_{}, odd_{};
  std::uint64_t even_time_ = 0, odd_time_ = 0, position_time_ = 0;
  modes::LatLon position_{};
  double east_nm_s_ = 0.0, north_nm_s_ = 0.0;
  bool have_even_ = false, have_odd_ = false, has_position_ = false, have_velocity_ = false;
};

}  // namespace adsb::demod
