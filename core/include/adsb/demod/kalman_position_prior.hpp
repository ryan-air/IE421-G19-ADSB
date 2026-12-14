#pragma once

#include <cmath>
#include <cstdint>
#include <numbers>
#include <optional>

#include "adsb/modes/cpr.hpp"
#include "adsb/modes/decoder.hpp"

namespace adsb::demod {

// Horizontal constant-velocity filter. The caller supplies accepted clean CPR
// positions and, optionally, clean TC19 ground velocity in meters per second.
// The two axes share a covariance because their noise models are identical.
class KalmanPositionPrior {
 public:
  enum class ForecastUncertainty { kWhiteAcceleration, kManeuver };

  struct Forecast {
    modes::LatLon position;
    double position_variance_m2;  // Per axis in the local metric frame.
  };

  struct Innovation {
    double east_m;
    double north_m;
    double forecast_variance_m2;
    double measurement_variance_m2;
    double squared;
  };

  // For a position candidate in the correct CPR ambiguity cell. Its base
  // measurement variance is separate from the propagated forecast variance.
  [[nodiscard]] std::optional<Innovation> innovation(modes::LatLon candidate, std::uint64_t now,
                                                     double rate) const noexcept {
    const auto predicted = forecast(now, rate);
    if (!predicted || now == state_.time) return std::nullopt;
    const double east = std::remainder(candidate.lon - predicted->position.lon, 360.0) * meters_per_lon_deg_;
    const double north = (candidate.lat - predicted->position.lat) * kMetersPerDegree;
    const double squared = (east * east + north * north) /
                           (predicted->position_variance_m2 + kCandidateMeasurementVariance);
    if (!std::isfinite(squared)) return std::nullopt;
    return Innovation{east, north, predicted->position_variance_m2, kCandidateMeasurementVariance, squared};
  }

  void observe_ground_velocity(const std::uint8_t* frame, std::uint64_t now, double rate) noexcept {
    modes::DecodedMsg msg;
    if (modes::decode(frame, 14, msg) != modes::DecodeStatus::kOk || msg.df != 17 || msg.tc != 19 ||
        (msg.subtype != 1 && msg.subtype != 2) || !msg.has(modes::kFieldGroundSpeed)) return;
    const double speed = static_cast<double>(msg.ground_speed_kt) * (1852.0 / 3600.0);
    if (speed != 0.0 && !msg.has(modes::kFieldTrack)) return;
    const double course = static_cast<double>(msg.track_deg) * kRadiansPerDegree;
    observe_velocity(speed * std::sin(course), speed * std::cos(course), now, rate);
  }

  void observe_position(modes::LatLon position, std::uint64_t now, double sample_rate_hz) noexcept {
    if (!valid_rate(sample_rate_hz) || !std::isfinite(position.lat) || !std::isfinite(position.lon) ||
        std::abs(position.lat) >= 90.0) return;
    if (initialized_ && (now < state_.time || now <= last_position_time_)) return;

    if (!recent(now, sample_rate_hz)) {
      anchor_ = position;
      meters_per_lon_deg_ = kMetersPerDegree * std::cos(anchor_.lat * kRadiansPerDegree);
      state_ = State{};
      state_.time = now;
      state_.position_variance = kPositionVariance;
      state_.velocity_variance = kInitialVelocityVariance;
      last_velocity_time_.reset();
      motion_ = {};
      initialized_ = true;
    } else {
      advance(state_, now, sample_rate_hz);
      const double east = std::remainder(position.lon - anchor_.lon, 360.0) * meters_per_lon_deg_;
      const double north = (position.lat - anchor_.lat) * kMetersPerDegree;
      correct(east - state_.east, north - state_.north, kPositionVariance, true);
    }
    last_position_time_ = now;
  }

  void observe_velocity(double east_m_s, double north_m_s, std::uint64_t now, double sample_rate_hz) noexcept {
    if (!std::isfinite(east_m_s) || !std::isfinite(north_m_s) || !valid_rate(sample_rate_hz) ||
        !recent(now, sample_rate_hz) || now < state_.time ||
        (last_velocity_time_ && now <= *last_velocity_time_)) return;
    advance(state_, now, sample_rate_hz);
    correct(east_m_s - state_.east_velocity, north_m_s - state_.north_velocity, kVelocityVariance, false);
    observe_motion(east_m_s, north_m_s, now, sample_rate_hz);
    last_velocity_time_ = now;
  }

  [[nodiscard]] std::optional<Forecast> forecast(std::uint64_t now, double sample_rate_hz,
      ForecastUncertainty uncertainty = ForecastUncertainty::kWhiteAcceleration) const noexcept {
    if (!valid_rate(sample_rate_hz) || !recent(now, sample_rate_hz) || now < state_.time) return std::nullopt;
    State prediction = state_;
    advance(prediction, now, sample_rate_hz);
    const modes::LatLon position{
        anchor_.lat + prediction.north / kMetersPerDegree,
        std::remainder(anchor_.lon + prediction.east / meters_per_lon_deg_, 360.0)};
    if (uncertainty == ForecastUncertainty::kManeuver) {
      prediction.position_variance += maneuver_position_variance(now, sample_rate_hz);
    }
    return Forecast{position, prediction.position_variance};
  }

 private:
  static constexpr double kMetersPerDegree = 60.0 * 1852.0;
  static constexpr double kRadiansPerDegree = std::numbers::pi / 180.0;
  static constexpr double kPositionTtlSeconds = 10.0;
  // Experimental defaults for the outage study. Fit to development captures
  // before using the covariance to admit any repairs.
  static constexpr double kPositionVariance = 12.0 * 12.0;  // m²
  static constexpr double kCandidateMeasurementVariance = 12.0 * 12.0;  // provisional m² for the repair score
  static constexpr double kVelocityVariance = 1.5 * 1.5;   // (m/s)²
  static constexpr double kInitialVelocityVariance = 100.0 * 100.0;
  static constexpr double kAccelerationSpectralDensity = 9.0;  // m²/s³
  static constexpr double kMinMotionIntervalSeconds = 0.25;
  static constexpr double kMaxMotionIntervalSeconds = 3.0;
  static constexpr double kMotionSmoothingSeconds = 1.0;
  static constexpr double kMaxManeuverAccelerationSquared = 15.0 * 15.0;  // (m/s²)²

  struct State {
    double east = 0.0;
    double north = 0.0;
    double east_velocity = 0.0;
    double north_velocity = 0.0;
    double position_variance = 0.0;
    double position_velocity_covariance = 0.0;
    double velocity_variance = 0.0;
    std::uint64_t time = 0;
  };

  struct Motion {
    double east_velocity = 0.0;
    double north_velocity = 0.0;
    double east_acceleration = 0.0;
    double north_acceleration = 0.0;
    std::optional<std::uint64_t> time;
  };

  static bool valid_rate(double rate) noexcept { return rate > 0.0 && std::isfinite(rate); }

  [[nodiscard]] bool recent(std::uint64_t now, double rate) const noexcept {
    return initialized_ && now >= last_position_time_ &&
           static_cast<double>(now - last_position_time_) / rate <= kPositionTtlSeconds;
  }

  static void advance(State& s, std::uint64_t now, double rate) noexcept {
    const double dt = static_cast<double>(now - s.time) / rate;
    const double dt2 = dt * dt;
    const double q = kAccelerationSpectralDensity;
    s.east += dt * s.east_velocity;
    s.north += dt * s.north_velocity;
    s.position_variance += 2.0 * dt * s.position_velocity_covariance + dt2 * s.velocity_variance +
                           q * dt2 * dt / 3.0;
    s.position_velocity_covariance += dt * s.velocity_variance + q * dt2 / 2.0;
    s.velocity_variance += q * dt;
    s.time = now;
  }

  void observe_motion(double east, double north, std::uint64_t now, double rate) noexcept {
    if (motion_.time) {
      const double dt = static_cast<double>(now - *motion_.time) / rate;
      if (dt < kMinMotionIntervalSeconds) return;
      if (dt <= kMaxMotionIntervalSeconds) {
        const double weight = -std::expm1(-dt / kMotionSmoothingSeconds);
        motion_.east_acceleration += weight * ((east - motion_.east_velocity) / dt - motion_.east_acceleration);
        motion_.north_acceleration += weight * ((north - motion_.north_velocity) / dt - motion_.north_acceleration);
      } else {
        motion_.east_acceleration = 0.0;
        motion_.north_acceleration = 0.0;
      }
    }
    motion_.east_velocity = east;
    motion_.north_velocity = north;
    motion_.time = now;
  }

  [[nodiscard]] double maneuver_position_variance(std::uint64_t now, double rate) const noexcept {
    if (!motion_.time || static_cast<double>(state_.time - *motion_.time) / rate > kMaxMotionIntervalSeconds) return 0.0;
    const double acceleration_squared = motion_.east_acceleration * motion_.east_acceleration +
                                        motion_.north_acceleration * motion_.north_acceleration;
    const double bounded = std::fmin(acceleration_squared, kMaxManeuverAccelerationSquared);
    const double dt = static_cast<double>(now - state_.time) / rate;
    const double dt2 = dt * dt;
    // Treat a persistent, unknown acceleration direction as isotropic. Each
    // axis gets half the measured acceleration power, propagated by dt²/2.
    return bounded * dt2 * dt2 / 8.0;
  }

  void correct(double east_residual, double north_residual, double measurement_variance,
               bool measures_position) noexcept {
    const double pp = state_.position_variance;
    const double pv = state_.position_velocity_covariance;
    const double vv = state_.velocity_variance;
    const double innovation_variance = (measures_position ? pp : vv) + measurement_variance;
    const double position_gain = (measures_position ? pp : pv) / innovation_variance;
    const double velocity_gain = (measures_position ? pv : vv) / innovation_variance;
    state_.east += position_gain * east_residual;
    state_.north += position_gain * north_residual;
    state_.east_velocity += velocity_gain * east_residual;
    state_.north_velocity += velocity_gain * north_residual;

    // Symmetric rank-one covariance update for a direct position or velocity measurement.
    const double retained = measurement_variance / innovation_variance;
    state_.position_velocity_covariance = pv * retained;
    if (measures_position) {
      state_.position_variance = pp * retained;
      state_.velocity_variance = vv - velocity_gain * pv;
    } else {
      state_.position_variance = pp - position_gain * pv;
      state_.velocity_variance = vv * retained;
    }
  }

  modes::LatLon anchor_{};
  double meters_per_lon_deg_ = 0.0;
  State state_{};
  Motion motion_{};
  std::uint64_t last_position_time_ = 0;
  std::optional<std::uint64_t> last_velocity_time_;
  bool initialized_ = false;
};

}  // namespace adsb::demod
