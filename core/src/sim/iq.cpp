#include "adsb/sim/iq.hpp"

#include <algorithm>
#include <bit>
#include <cstdarg>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <unordered_map>

#include "adsb/common/portable_math.hpp"
#include "adsb/common/rng.hpp"
#include "adsb/modes/altitude.hpp"
#include "adsb/modes/crc24.hpp"
#include "adsb/modes/mode_ac.hpp"

namespace adsb::sim {

namespace {

constexpr double kC = 299'792'458.0;
constexpr double kDeg = pm::kPi / 180.0;
constexpr double kMeanEarthRadius = 6'371'000.0;
constexpr double kWgs84A = 6'378'137.0;
constexpr double kWgs84F = 1.0 / 298.257223563;
constexpr double kWgs84E2 = kWgs84F * (2.0 - kWgs84F);
constexpr double kKtToMps = 1852.0 / 3600.0;
constexpr double kFpmToMps = 0.3048 / 60.0;
constexpr double kFtToM = 0.3048;
constexpr double kGroundAntennaM = 3.0;  // transponder antenna of a taxiing aircraft

struct SampleClock {
  double initial_hz;
  double slope_hz_per_s;

  explicit SampleClock(const IqConfig& cfg)
      : initial_hz(cfg.sample_rate_hz * (1.0 + cfg.rx_ppm * 1e-6)),
        slope_hz_per_s(cfg.sample_rate_hz * (cfg.sample_clock_drift_ppm_per_s * 1e-6)) {}

  double sample_at(double time_s) const {
    return time_s * initial_hz + (0.5 * slope_hz_per_s * time_s) * time_s;
  }

  // Stable inverse of sample_at, including when the drift is close to zero.
  double time_at(double sample) const {
    return 2.0 * sample / (initial_hz + std::sqrt(initial_hz * initial_hz + 2.0 * slope_hz_per_s * sample));
  }
};

struct Vec3 {
  double x = 0, y = 0, z = 0;
};
Vec3 operator-(Vec3 a, Vec3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
double dot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
double norm(Vec3 a) { return std::sqrt(dot(a, a)); }

Vec3 ecef(double lat_deg, double lon_deg, double alt_m) {
  double sl, cl, so, co;
  pm::sincos(lat_deg * kDeg, sl, cl);
  pm::sincos(lon_deg * kDeg, so, co);
  const double n = kWgs84A / std::sqrt(1.0 - kWgs84E2 * sl * sl);
  return {(n + alt_m) * cl * co, (n + alt_m) * cl * so, (n * (1.0 - kWgs84E2) + alt_m) * sl};
}

// East/north/up velocity at (lat, lon) in ECEF.
Vec3 enu_to_ecef(double lat_deg, double lon_deg, double e, double n, double u) {
  double sl, cl, so, co;
  pm::sincos(lat_deg * kDeg, sl, cl);
  pm::sincos(lon_deg * kDeg, so, co);
  return {-so * e - sl * co * n + cl * co * u, co * e - sl * so * n + cl * so * u, cl * n + sl * u};
}

double ground_distance(double lat1, double lon1, double lat2, double lon2) {
  const double s1 = pm::sin((lat2 - lat1) * kDeg / 2);
  const double s2 = pm::sin((lon2 - lon1) * kDeg / 2);
  const double h = std::min(1.0, s1 * s1 + pm::cos(lat1 * kDeg) * pm::cos(lat2 * kDeg) * s2 * s2);
  return 2.0 * kMeanEarthRadius * pm::atan2(std::sqrt(h), std::sqrt(1.0 - h));
}

// Derivative of the spherical ground distance above. Project local WGS-84
// motion towards the receiver, converting angular rates to the same sphere.
double ground_range_rate(const Site& site, const Emitter& e) {
  double st, ct, sr, cr, sd, cd;
  pm::sincos(e.lat * kDeg, st, ct);
  pm::sincos(site.lat * kDeg, sr, cr);
  pm::sincos((site.lon - e.lon) * kDeg, sd, cd);
  const double east = cr * sd;
  const double north = ct * sr - st * cr * cd;
  const double heading_norm = std::sqrt(east * east + north * north);
  if (heading_norm < 1e-12) return 0.0;
  const double w = 1.0 - kWgs84E2 * st * st;
  const double prime_vertical = kWgs84A / std::sqrt(w);
  const double meridian = prime_vertical * (1.0 - kWgs84E2) / w;
  return -kMeanEarthRadius / heading_norm *
         (east * e.vel_east_mps / (prime_vertical + e.alt_m) + north * e.vel_north_mps / (meridian + e.alt_m));
}

// Vertical half-wave dipole: 2.15 dBi at the horizon, null overhead.
double antenna_gain_db(AntennaPattern p, double elevation_rad) {
  if (p == AntennaPattern::kOmni) return 0.0;
  const double c = pm::cos(elevation_rad);
  if (c < 1e-3) return -40.0;
  const double f = pm::cos(pm::kPi / 2 * pm::sin(elevation_rad)) / c;
  return std::max(-40.0, pm::power_to_db(1.64 * f * f));
}

// A vertical quarter-wave monopole over a ground plane has the shape of
// one half of a vertical half-wave dipole. Normalize at the horizon so
// the configured transmitter power is the horizontal EIRP. For a finite
// fuselage, fade in the configured shadow loss across five degrees.
double tx_antenna_gain_db(const IqConfig& cfg, double from_h, double to_h, double distance, double re) {
  if (cfg.tx_antenna == TxAntenna::kOmni) return 0.0;
  const double elevation = pm::atan2(to_h - from_h - distance * distance / (2.0 * re), std::max(distance, 1e-3));
  const double blocked = cfg.tx_antenna == TxAntenna::kTop ? -elevation : elevation;
  const double shadow = std::clamp(blocked / (5.0 * kDeg), 0.0, 1.0) * cfg.tx_shadow_db;
  return antenna_gain_db(AntennaPattern::kDipole, elevation) - pm::power_to_db(1.64) - shadow;
}

double fspl_db(double range_m, double freq_hz) {
  return 20.0 * pm::log10(4.0 * pm::kPi * std::max(range_m, 1.0) * freq_hz / kC);
}

struct TerrainPoint {
  double lat, lon, alt_m;
};

struct TerrainEffect {
  double loss_db = 0.0;
  bool obstructed = false;
};

std::optional<TerrainEffect> terrain_effect(const TerrainGrid& grid, TerrainPoint a, TerrainPoint b,
                                            double distance, double earth_radius, double freq_hz,
                                            double flat_alt_m) {
  if (distance <= 0.0 || std::abs(a.lon - b.lon) > 180.0 ||
      !grid.elevation_m(a.lat, a.lon) || !grid.elevation_m(b.lat, b.lon)) return std::nullopt;
  // Sample at least twice per cell along either raster axis. This straight
  // geographic profile is a local approximation for a regional grid.
  const double span = std::max(std::abs(b.lat - a.lat), std::abs(b.lon - a.lon));
  const double cell = grid.cell_size_deg();
  const auto steps = static_cast<std::size_t>(std::max(2.0, std::ceil(2.0 * span / cell)));
  double worst = -1.0, flat_worst = -1.0;
  auto sample = [&](double t) {
    if (!(t > 0.0 && t < 1.0)) return true;
    const auto elevation = grid.elevation_m(a.lat + t * (b.lat - a.lat), a.lon + t * (b.lon - a.lon));
    if (!elevation) return false;
    const double d1 = t * distance, d2 = (1.0 - t) * distance;
    const double bulge = d1 * d2 / (2.0 * earth_radius);
    const double ray_m = a.alt_m + t * (b.alt_m - a.alt_m) - bulge;
    const double scale = std::sqrt(2.0 * freq_hz * distance / (kC * d1 * d2));
    worst = std::max(worst, (*elevation - ray_m) * scale);
    flat_worst = std::max(flat_worst, (flat_alt_m - ray_m) * scale);
    return true;
  };
  for (std::size_t i = 1; i < steps; ++i) {
    if (!sample(static_cast<double>(i) / static_cast<double>(steps))) return std::nullopt;
  }
  // Catch narrow ridge crests at the grid's interpolation breakpoints even
  // when no regularly spaced sample lands on a cell centre.
  auto sample_centres = [&](double from, double to, double lower_edge) {
    const double first = (from - lower_edge) / cell - 0.5;
    const double last = (to - lower_edge) / cell - 0.5;
    for (double i = std::floor(std::min(first, last)) + 1.0; i < std::max(first, last); i += 1.0) {
      if (!sample((i - first) / (last - first))) return false;
    }
    return true;
  };
  if (!sample_centres(a.lat, b.lat, grid.south_deg()) || !sample_centres(a.lon, b.lon, grid.west_deg())) {
    return std::nullopt;
  }
  // ITU-R P.526 single knife edge. Subtract the loss of the same profile
  // with level ground so Earth's curvature is not charged a second time.
  auto knife_edge_db = [](double v) {
    if (v <= -0.78) return 0.0;
    const double x = v - 0.1;
    return 6.9 + 20.0 * pm::log10(std::sqrt(1.0 + x * x) + x);
  };
  return TerrainEffect{std::max(0.0, knife_edge_db(worst) - knife_edge_db(flat_worst)), worst > 0.0};
}

double frac(double x) { return x - std::floor(x); }

double gaussian(Rng& r) {
  // Box-Muller with portable functions.
  const double u1 = 1.0 - r.uniform();  // (0, 1]
  const double u2 = r.uniform();
  return std::sqrt(-2.0 * pm::log(u1)) * pm::cos(pm::kTwoPi * u2);
}

constexpr std::uint64_t kGolden = 0x9E3779B97F4A7C15ULL;

std::uint64_t mix(std::uint64_t a, std::uint64_t b) {
  std::uint64_t z = a ^ (b * kGolden);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}

struct Interval {
  double a, b;  // seconds after the preamble start
};

// Merged pulse intervals of a Mode S reply: preamble, then PPM bits. Built
// in integer half-microseconds so adjacent half-bits merge exactly.
int pulse_intervals(const std::uint8_t* bytes, int len, Interval* out) {
  int n = 0;
  int ia[4 + 112], ib[4 + 112];
  auto add = [&](int a, int b) {
    if (n > 0 && ib[n - 1] == a) {
      ib[n - 1] = b;  // adjacent half-bits form one wide pulse
    } else {
      ia[n] = a;
      ib[n] = b;
      ++n;
    }
  };
  add(0, 1);
  add(2, 3);
  add(7, 8);
  add(9, 10);
  const int bits = len * 8;
  for (int i = 0; i < bits; ++i) {
    const bool one = (bytes[i / 8] >> (7 - i % 8)) & 1;
    const int h = 16 + 2 * i;
    if (one) add(h, h + 1);
    else add(h + 1, h + 2);
  }
  for (int i = 0; i < n; ++i) out[i] = {ia[i] * 0.5e-6, ib[i] * 0.5e-6};
  return n;
}

double message_duration_s(const IqMessage& m) {
  if (m.mode_ac) return modes::mode_ac_duration_us(static_cast<std::uint16_t>(m.bytes[0] << 8 | m.bytes[1])) * 1e-6;
  return (8.0 + m.len * 8.0) * 1e-6;
}

// Pulses of a Mode A/C reply (code word in bytes[0..1]).
int mode_ac_intervals(const std::uint8_t* bytes, Interval* out) {
  const std::uint32_t mask = modes::mode_ac_pulses(static_cast<std::uint16_t>(bytes[0] << 8 | bytes[1]));
  int n = 0;
  for (int k = 0; k < modes::kModeAcSlots; ++k) {
    if (mask >> k & 1u) {
      const double a = k * modes::kModeAcSlotUs * 1e-6;
      out[n++] = {a, a + modes::kModeAcPulseUs * 1e-6};
    }
  }
  return n;
}

struct Fmt {
  std::string s;
  void add(const char* fmt, ...) __attribute__((format(printf, 2, 3))) {
    va_list ap;
    va_start(ap, fmt);
    va_list again;
    va_copy(again, ap);
    const int n = std::vsnprintf(nullptr, 0, fmt, ap);
    va_end(ap);
    if (n > 0) {
      const std::size_t at = s.size();
      s.resize(at + static_cast<std::size_t>(n) + 1);
      std::vsnprintf(s.data() + at, static_cast<std::size_t>(n) + 1, fmt, again);
      s.resize(at + static_cast<std::size_t>(n));
    }
    va_end(again);
  }
};

// Smooth-Earth (radius re) specular reflection between heights h_r and h_t
// above ground, ground distance d. The reflection point d1 (from the
// receiver) makes equal grazing angles: h_r' / d1 = h_t' / d2 with effective
// heights h' = h - d_i^2 / (2 re). g(d1) = h_r' d2 - h_t' d1 is positive at
// d1 = 0 and negative at d1 = d, so bisection finds it (a fixed-point
// iteration oscillates and diverges at long range). Returns false when the
// ground hides the reflection point.
struct Bounce {
  double delta_m;      // reflected minus direct path length
  double delta_rate_mps = 0.0;
  double divergence;   // spreading of the ray bundle off a convex surface
  double grazing_rad;
  double tx_distance_m;  // ground distance from the aircraft to the specular point
};
bool spherical_bounce(double h_r, double h_t, double d, double re, double d_rate, double h_t_rate, Bounce& out) {
  if (d < 1.0) return false;
  auto g = [&](double x) {
    const double y = d - x;
    return (h_r - x * x / (2.0 * re)) * y - (h_t - y * y / (2.0 * re)) * x;
  };
  double lo = 0.0, hi = d;
  for (int it = 0; it < 80; ++it) {
    const double mid = 0.5 * (lo + hi);
    if (g(mid) > 0) lo = mid;
    else hi = mid;
  }
  const double d1 = 0.5 * (lo + hi);
  const double d2 = d - d1;
  const double hr = h_r - d1 * d1 / (2.0 * re);
  const double ht = h_t - d2 * d2 / (2.0 * re);
  if (hr <= 0.0 || ht <= 0.0) return false;
  // Image method over the tangent plane at the reflection point, written so
  // it does not cancel at long range: R2 - R1 = 4 h_r' h_t' / (R1 + R2).
  const double r1 = std::sqrt(d * d + (ht - hr) * (ht - hr));
  const double r2 = std::sqrt(d * d + (ht + hr) * (ht + hr));
  out.delta_m = 4.0 * hr * ht / (r1 + r2);
  if (d_rate != 0.0 || h_t_rate != 0.0) {
    // Implicitly differentiate g(d1) = 0 with d2 = d - d1. The
    // specular point moves even though the reflecting surface is fixed.
    const double curvature = d1 * d2 / re;
    const double d1_rate = ((hr + curvature) * d_rate - d1 * h_t_rate) / (hr + ht + 2.0 * curvature);
    const double d2_rate = d_rate - d1_rate;
    const double hr_rate = -d1 * d1_rate / re;
    const double ht_rate = h_t_rate - d2 * d2_rate / re;
    const double r1_rate = (d * d_rate + (ht - hr) * (ht_rate - hr_rate)) / r1;
    const double r2_rate = (d * d_rate + (ht + hr) * (ht_rate + hr_rate)) / r2;
    // Differentiate the stable path-difference expression, rather than
    // subtracting the rates of two nearly equal long paths.
    out.delta_rate_mps =
        (4.0 * (hr_rate * ht + hr * ht_rate) - out.delta_m * (r1_rate + r2_rate)) / (r1 + r2);
  }
  out.divergence = 1.0 / std::sqrt(1.0 + 2.0 * d1 * d2 / (re * (hr + ht)));
  out.grazing_rad = pm::atan2(hr + ht, d);
  out.tx_distance_m = d2;
  return true;
}

struct ModeAcReply {
  Transmission tr;   // len 2, bytes = code word; state of the aircraft at tx_ns
  char mode = 'A';
};

// Mode A/C replies to simulated SSR radars (IqConfig::modeac_*). Radar r
// rotates with period P_r (4.5-12 s) and a beam b degrees wide, so it
// illuminates an aircraft for P_r b / 360 s once per turn, at a phase that
// depends on the aircraft's bearing (drawn per aircraft and radar). While
// the beam is on it, interrogations come at the radar's PRF (with a 2%
// stagger), chosen so that the mean reply rate is modeac_rate_hz per
// aircraft over all radars. The aircraft's state at a reply is that of its
// nearest Mode S transmission, dead-reckoned by its velocity.
std::vector<ModeAcReply> plan_mode_ac(const SynthConfig& synth, const SynthOutput& traffic, const IqConfig& cfg) {
  std::vector<ModeAcReply> out;
  const int radars = std::max(1, cfg.modeac_radars);
  const double eff = cfg.modeac_reply_efficiency;
  const double beam = cfg.modeac_beam_deg;
  const double prf = cfg.modeac_rate_hz * 360.0 / (radars * beam * eff);
  const double duration = std::max(0.0, synth.duration_s);

  std::unordered_map<std::uint32_t, std::vector<std::size_t>> by_icao;
  for (std::size_t i = 0; i < traffic.transmissions.size(); ++i) by_icao[traffic.transmissions[i].icao].push_back(i);
  for (auto& [icao, v] : by_icao) {
    std::stable_sort(v.begin(), v.end(), [&](std::size_t a, std::size_t b) {
      return traffic.transmissions[a].tx_ns < traffic.transmissions[b].tx_ns;
    });
  }
  std::vector<double> period(static_cast<std::size_t>(radars));
  for (int r = 0; r < radars; ++r) {
    Rng rr(mix(cfg.seed, std::uint64_t{0xAC0000000000} + static_cast<std::uint64_t>(r)));
    period[static_cast<std::size_t>(r)] = rr.uniform(4.5, 12.0);
  }

  for (const AircraftInfo& a : traffic.aircraft) {
    const auto found = by_icao.find(a.icao);
    if (found == by_icao.end()) continue;
    const std::vector<std::size_t>& txs = found->second;
    Rng ar(mix(cfg.seed, std::uint64_t{0xAC5D000000000000} + a.icao));
    const bool spi = ar.chance(cfg.modeac_spi_share);
    for (int r = 0; r < radars; ++r) {
      Rng rr(mix(cfg.seed, mix(std::uint64_t{0xACAC000000000000} + static_cast<std::uint64_t>(r), a.icao)));
      const double p = period[static_cast<std::size_t>(r)];
      const double dwell = p * beam / 360.0;
      const double phase = rr.uniform(0.0, p);
      for (double scan = phase - p; scan < duration; scan += p) {
        for (int k = 0;; ++k) {
          if (k / prf >= dwell) break;
          const double t = scan + (k + rr.uniform(-0.02, 0.02)) / prf;
          const bool answered = rr.chance(eff);
          const bool mode_c = rr.chance(cfg.modeac_mode_c_share);
          if (!answered || t < 0.0 || t >= duration) continue;
          const auto tx_ns = synth.start_rx_ns + static_cast<std::uint64_t>(std::llround(t * 1e9));
          // Nearest Mode S transmission of the aircraft.
          const auto pos = std::lower_bound(txs.begin(), txs.end(), tx_ns, [&](std::size_t i, std::uint64_t v) {
            return traffic.transmissions[i].tx_ns < v;
          });
          std::size_t near = pos == txs.end() ? txs.back() : *pos;
          if (pos != txs.begin() && pos != txs.end()) {
            const std::size_t prev = *(pos - 1);
            if (tx_ns - traffic.transmissions[prev].tx_ns < traffic.transmissions[near].tx_ns - tx_ns) near = prev;
          }
          const Transmission& ref = traffic.transmissions[near];
          if (ref.on_ground) continue;  // squat switch: no Mode A/C on the ground
          const double dt = (static_cast<double>(tx_ns) - static_cast<double>(ref.tx_ns)) * 1e-9;
          if (dt > 10.0 || dt < -10.0) continue;
          ModeAcReply rep;
          rep.mode = mode_c ? 'C' : 'A';
          Transmission& tr = rep.tr;
          tr = ref;
          tr.tx_ns = tx_ns;
          double st, ct;
          pm::sincos(ref.track_deg * kDeg, st, ct);
          const double v = ref.ground_speed_kt * kKtToMps * dt;
          tr.lat = ref.lat + v * ct / kMeanEarthRadius / kDeg;
          tr.lon = ref.lon + v * st / (kMeanEarthRadius * std::max(1e-6, pm::cos(ref.lat * kDeg))) / kDeg;
          tr.alt_ft = ref.alt_ft + ref.vertical_rate_fpm * dt / 60.0;
          std::uint16_t code = 0;
          if (mode_c) {
            // Pressure altitude to the nearest 100 ft; none (only the
            // framing pulses) out of the code's range.
            const double hundreds = std::floor((tr.alt_ft + 50.0) / 100.0);
            code = hundreds >= -12.0 && hundreds <= 1267.0
                       ? modes::feet_to_gillham(static_cast<std::int32_t>(hundreds) * 100).value_or(0)
                       : 0;
          } else {
            code = static_cast<std::uint16_t>((a.squawk & 0x7777u) | (spi ? modes::kModeAcSpiBit : 0u));
          }
          tr.len = 2;
          std::memset(tr.bytes, 0, sizeof tr.bytes);
          tr.bytes[0] = static_cast<std::uint8_t>(code >> 8);
          tr.bytes[1] = static_cast<std::uint8_t>(code & 0xFF);
          out.push_back(rep);
        }
      }
    }
  }
  return out;
}

}  // namespace

const char* iq_format_name(IqFormat f) noexcept {
  switch (f) {
    case IqFormat::kCu8: return "cu8";
    case IqFormat::kCs8: return "cs8";
    case IqFormat::kCs16: return "cs16";
    case IqFormat::kCf32: return "cf32";
  }
  return "?";
}

const char* sigmf_datatype(IqFormat f) noexcept {
  switch (f) {
    case IqFormat::kCu8: return "cu8";
    case IqFormat::kCs8: return "ci8";
    case IqFormat::kCs16: return "ci16_le";
    case IqFormat::kCf32: return "cf32_le";
  }
  return "?";
}

std::size_t iq_bytes_per_sample(IqFormat f) noexcept {
  switch (f) {
    case IqFormat::kCu8:
    case IqFormat::kCs8: return 2;
    case IqFormat::kCs16: return 4;
    case IqFormat::kCf32: return 8;
  }
  return 0;
}

std::optional<IqFormat> parse_iq_format(std::string_view s) noexcept {
  if (s == "cu8" || s == "uc8") return IqFormat::kCu8;
  if (s == "cs8" || s == "ci8" || s == "sc8") return IqFormat::kCs8;
  if (s == "cs16" || s == "ci16" || s == "sc16") return IqFormat::kCs16;
  if (s == "cf32" || s == "fc32") return IqFormat::kCf32;
  return std::nullopt;
}

bool validate_iq_config(const IqConfig& c, std::string* why) {
  char buf[160];
  auto check = [&](bool ok, const char* what) {
    if (!ok && why) *why = what;
    return ok;
  };
  auto in = [&](double v, double lo, double hi, const char* name) {
    if (std::isfinite(v) && v >= lo && v <= hi) return true;
    std::snprintf(buf, sizeof buf, "%s must be in [%g, %g] (got %g)", name, lo, hi, v);
    if (why) *why = buf;
    return false;
  };
  if (!in(c.sample_rate_hz, 1e5, 1e9, "sample rate") || !in(c.center_hz, 1e6, 1e11, "center frequency") ||
      !check(c.oversample >= 1 && c.oversample <= 64, "oversample must be in [1, 64]") ||
      !in(c.antenna_height_m, 0, 1000, "antenna height") || !in(c.cable_loss_db, 0, 100, "cable loss") ||
      !in(c.noise_figure_db, 0, 50, "noise figure") || !in(c.full_scale_dbm, -200, 50, "full scale") ||
      !in(c.rx_ppm, -1000, 1000, "ppm") || !in(c.lo_drift_ppm_per_s, -1, 1, "LO drift") ||
      !in(c.sample_clock_drift_ppm_per_s, -25, 25, "sample clock drift") ||
      !in(c.dc_i, -1, 1, "DC offset I") || !in(c.dc_q, -1, 1, "DC offset Q") ||
      !in(c.iq_gain_imbalance, -0.5, 0.5, "IQ gain imbalance") || !in(c.iq_phase_deg, -45, 45, "IQ phase") ||
      !in(c.tx_power_min_dbm, -50, 90, "tx power min") || !in(c.tx_power_max_dbm, c.tx_power_min_dbm, 90, "tx power max") ||
      !in(c.tx_offset_sd_hz, 0, 1e6, "tx offset spread") || !in(c.tx_drift_sd_hz_per_s, 0, 1e4, "tx drift spread") ||
      !in(c.tx_jitter_sd_hz, 0, 1e5, "tx jitter") || !in(c.tx_shadow_db, 0, 60, "tx shadow loss") ||
      !in(c.rise_us, 1e-3, 1, "rise time") ||
      !in(c.fall_us, 1e-3, 1, "fall time") || !in(c.k_factor, 0.1, 100, "k-factor") ||
      !in(c.diffraction_db_per_km, 0, 100, "diffraction") || !in(c.ground_reflection, 0, 1, "ground reflection") ||
      !in(c.min_snr_db, -100, 100, "min SNR") || !in(c.tail_s, 0, 3600, "tail") ||
      !check(c.reflectors.size() <= static_cast<std::size_t>(kMaxIqPaths - 2), "at most 6 reflectors") ||
      !in(c.modeac_rate_hz, 0, 1000, "Mode A/C rate") ||
      !check(c.modeac_radars >= 1 && c.modeac_radars <= 64, "Mode A/C radars must be in [1, 64]") ||
      !in(c.modeac_beam_deg, 0.1, 360, "Mode A/C beam width") ||
      !in(c.modeac_mode_c_share, 0, 1, "Mode C share") ||
      !in(c.modeac_reply_efficiency, 0.01, 1, "Mode A/C reply efficiency") ||
      !in(c.modeac_spi_share, 0, 1, "SPI share") ||
      !in(c.tx_offset_tail_share, 0, 1, "tx offset tail share") ||
      !in(c.tx_offset_tail_min_hz, -1e6, 1e6, "tx offset tail min") ||
      !in(c.tx_offset_tail_max_hz, c.tx_offset_tail_min_hz, 1e6, "tx offset tail max") ||
      !in(c.pulse_amp_jitter, 0, 0.5, "pulse amplitude jitter") ||
      !in(c.pulse_phase_jitter_rad, 0, 3.2, "pulse phase jitter") ||
      !in(c.pulse_phase_wander_rad, 0, 1, "pulse phase wander") ||
      !in(c.pulse_wander_share, 0, 1, "pulse wander share") ||
      !in(c.pulse_edge_sigma_us, 0, 0.3, "pulse edge sigma") ||
      !in(c.pulse_width_error_us, -0.2, 0.2, "pulse width error") ||
      !in(c.pulse_droop_per_us, -0.5, 0.5, "pulse droop") ||
      !in(c.pulse_chirp_rad, -3.2, 3.2, "pulse chirp") ||
      !in(c.pulse_chirp_us, 0.01, 2, "pulse chirp time constant") ||
      !in(c.pulse_edge_sigma_sd_us, 0, 0.05, "pulse edge sigma spread") ||
      !in(c.pulse_width_error_sd_us, 0, 0.05, "pulse width error spread") ||
      !in(c.pulse_droop_sd_per_us, 0, 0.2, "pulse droop spread") ||
      !in(c.pulse_chirp_sd_rad, 0, 1, "pulse chirp spread") ||
      !check(c.diffuse_echoes >= 0 && c.diffuse_echoes <= kMaxDiffuseEchoes, "diffuse echoes must be in [0, 64]") ||
      !in(c.diffuse_power_db, -60, 0, "diffuse power") ||
      !in(c.diffuse_decay_us, 0.05, 20, "diffuse decay") ||
      !in(c.diffuse_min_delay_us, 0, 20, "diffuse minimum delay") ||
      !in(c.diffuse_doppler_hz, 0, 1e4, "diffuse Doppler spread") ||
      !in(c.modeac_fruit_hz, 0, 1e5, "Mode A/C fruit rate") ||
      !in(c.modeac_fruit_snr_min_db, -30, 80, "Mode A/C fruit SNR min") ||
      !in(c.modeac_fruit_snr_max_db, c.modeac_fruit_snr_min_db, 80, "Mode A/C fruit SNR max") ||
      !in(c.modeac_fruit_slope, 0, 4, "Mode A/C fruit SNR slope") ||
      !in(c.modes_fruit_hz, 0, 1e5, "Mode S fruit rate") ||
      !in(c.modes_fruit_snr_min_db, -30, 80, "Mode S fruit SNR min") ||
      !in(c.modes_fruit_snr_max_db, c.modes_fruit_snr_min_db, 80, "Mode S fruit SNR max") ||
      !in(c.modes_fruit_slope, 0, 4, "Mode S fruit SNR slope")) {
    return false;
  }
  for (const Reflector& r : c.reflectors) {
    if (!in(r.lat, -90, 90, "reflector latitude") || !in(r.lon, -180, 180, "reflector longitude") ||
        !in(r.alt_m, -500, 20000, "reflector altitude") || !in(r.loss_db, 0, 200, "reflector loss")) {
      return false;
    }
  }
  return true;
}

LinkResult compute_link(const Site& site, const Emitter& e, const IqConfig& cfg) {
  LinkResult r;
  const double h_r = std::max(site.antenna_height_m, 0.5);
  const double h_t = std::max(e.alt_m - site.ground_alt_m, 0.5);
  const Vec3 rx = ecef(site.lat, site.lon, site.ground_alt_m + h_r);
  const Vec3 tx = ecef(e.lat, e.lon, e.alt_m);
  const Vec3 los = tx - rx;
  r.range_m = norm(los);
  r.ground_distance_m = ground_distance(site.lat, site.lon, e.lat, e.lon);
  const Vec3 v = enu_to_ecef(e.lat, e.lon, e.vel_east_mps, e.vel_north_mps, e.vel_up_mps);
  r.range_rate_mps = r.range_m > 0 ? dot(v, los) / r.range_m : 0.0;

  // Effective-Earth geometry: rays bend with the k-factor, which is the same
  // as straight rays over an Earth of radius k R.
  const double re = cfg.k_factor * kMeanEarthRadius;
  const double d = r.ground_distance_m;
  const double el = pm::atan2(h_t - h_r - d * d / (2.0 * re), std::max(d, 1e-3));
  r.elevation_deg = el / kDeg;
  r.horizon_m = std::sqrt(2.0 * re * h_t) + std::sqrt(2.0 * re * h_r);
  const double beyond_km = std::max(0.0, d - r.horizon_m) / 1000.0;

  const double f_tx = cfg.center_hz + e.carrier_offset_hz;
  r.antenna_gain_db = antenna_gain_db(cfg.antenna, el);
  r.tx_antenna_gain_db = tx_antenna_gain_db(cfg, h_t, h_r, d, re);
  r.path_loss_db = fspl_db(r.range_m, f_tx) + cfg.diffraction_db_per_km * beyond_km;
  r.power_dbm = e.power_dbm + r.antenna_gain_db + r.tx_antenna_gain_db - r.path_loss_db - cfg.cable_loss_db;

  const double f_lo = cfg.center_hz * (1.0 + cfg.rx_ppm * 1e-6);
  // A copy delayed by tau, mixed down by the LO, is x(t - tau) times
  // exp(-j 2 pi f_lo tau): the envelope (and its baseband rotation) is
  // delayed, and the carrier adds a phase from the LO frequency.
  auto delay_phase = [&](double extra_m) { return pm::kPi - pm::kTwoPi * frac(extra_m * f_lo / kC); };
  auto baseband = [&](double rdot) {
    const double rd = cfg.doppler ? rdot : 0.0;
    return f_tx * (1.0 - rd / kC) - f_lo;
  };
  r.doppler_hz = cfg.doppler ? -f_tx * r.range_rate_mps / kC : 0.0;
  r.baseband_hz = baseband(r.range_rate_mps);

  const TerrainPoint receiver{site.lat, site.lon, site.ground_alt_m + h_r};
  const TerrainPoint transmitter{e.lat, e.lon, e.alt_m};
  auto terrain_on = [&](TerrainPoint a, TerrainPoint b, double distance) -> std::optional<TerrainEffect> {
    if (!cfg.terrain) return std::nullopt;
    return terrain_effect(*cfg.terrain, a, b, distance, re, f_tx, site.ground_alt_m);
  };
  const auto terrain = terrain_on(receiver, transmitter, d);
  const double clear_amp = std::sqrt(pm::db_to_power(r.power_dbm - cfg.full_scale_dbm));
  if (terrain) {
    r.terrain_loss_db = terrain->loss_db;
    r.path_loss_db += terrain->loss_db;
    r.power_dbm -= terrain->loss_db;
  }
  const double amp = terrain && terrain->loss_db > 0.0
                         ? std::sqrt(pm::db_to_power(r.power_dbm - cfg.full_scale_dbm))
                         : clear_amp;
  r.paths[r.n_paths++] = {0.0, amp, 0.0, r.baseband_hz};

  // Two-ray ground bounce over the same effective (k R) Earth as the horizon:
  // specular point, path difference and divergence factor. None beyond the
  // horizon (the ground hides the reflection point). Suppress this smooth
  // surface approximation when terrain blocks even the direct ray.
  if ((!terrain || !terrain->obstructed) && cfg.ground_reflection > 0 && d <= r.horizon_m) {
    const bool own_doppler = cfg.doppler && cfg.ground_bounce_doppler;
    const double d_rate = own_doppler ? ground_range_rate(site, e) : 0.0;
    const double h_t_rate = own_doppler && e.alt_m - site.ground_alt_m > 0.5 ? e.vel_up_mps : 0.0;
    Bounce b;
    if (spherical_bounce(h_r, h_t, d, re, d_rate, h_t_rate, b)) {
      const double rx_gain_delta = antenna_gain_db(cfg.antenna, -b.grazing_rad) - r.antenna_gain_db;
      const double tx_gain_delta = tx_antenna_gain_db(cfg, h_t, 0.0, b.tx_distance_m, re) - r.tx_antenna_gain_db;
      const double g = std::sqrt(pm::db_to_power(rx_gain_delta + tx_gain_delta));
      r.paths[r.n_paths++] = {b.delta_m / kC, clear_amp * cfg.ground_reflection * b.divergence * g,
                              delay_phase(b.delta_m), baseband(r.range_rate_mps + b.delta_rate_mps)};
      r.has_ground_reflection = true;
    }
  }

  for (const Reflector& refl : cfg.reflectors) {
    if (r.n_paths >= kMaxIqPaths) break;
    const Vec3 p = ecef(refl.lat, refl.lon, refl.alt_m);
    const Vec3 leg1 = tx - p;
    const Vec3 leg2 = p - rx;
    const double l1 = norm(leg1), l2 = norm(leg2);
    const double total = l1 + l2;
    // Elevation of the reflector seen from the receiver.
    const double dr = ground_distance(site.lat, site.lon, refl.lat, refl.lon);
    const double h_p = std::max(refl.alt_m - site.ground_alt_m, 0.5);
    const double el_r = pm::atan2(h_p - h_r - dr * dr / (2.0 * re), std::max(dr, 1e-3));
    // Each leg loses the same diffraction per km beyond its own horizon.
    const double dt = ground_distance(e.lat, e.lon, refl.lat, refl.lon);
    const double beyond1 = std::max(0.0, dt - std::sqrt(2.0 * re * h_t) - std::sqrt(2.0 * re * h_p));
    const double beyond2 = std::max(0.0, dr - std::sqrt(2.0 * re * h_r) - std::sqrt(2.0 * re * h_p));
    const double tx_gain = tx_antenna_gain_db(cfg, h_t, h_p, dt, re);
    double p_dbm = e.power_dbm + antenna_gain_db(cfg.antenna, el_r) + tx_gain - fspl_db(total, f_tx) -
                   refl.loss_db - cfg.diffraction_db_per_km * (beyond1 + beyond2) / 1000.0 - cfg.cable_loss_db;
    const TerrainPoint reflector{refl.lat, refl.lon, refl.alt_m};
    if (const auto leg = terrain_on(transmitter, reflector, dt)) p_dbm -= leg->loss_db;
    if (const auto leg = terrain_on(reflector, receiver, dr)) p_dbm -= leg->loss_db;
    const double rdot_leg = l1 > 0 ? dot(v, leg1) / l1 : 0.0;  // the reflector does not move
    r.paths[r.n_paths++] = {(total - r.range_m) / kC, std::sqrt(pm::db_to_power(p_dbm - cfg.full_scale_dbm)),
                            delay_phase(total - r.range_m), baseband(rdot_leg)};
  }
  return r;
}

bool pulse_shape_on(const IqConfig& c) noexcept {
  return c.pulse_edge_sigma_us > 0.0 || c.pulse_width_error_us != 0.0 || c.pulse_droop_per_us != 0.0 ||
         c.pulse_chirp_rad != 0.0 || c.pulse_edge_sigma_sd_us > 0.0 || c.pulse_width_error_sd_us > 0.0 ||
         c.pulse_droop_sd_per_us > 0.0 || c.pulse_chirp_sd_rad > 0.0;
}

namespace {

// Bounds of the per-aircraft draws: the plan sizes every span for them.
double max_edge_sigma_us(const IqConfig& c) {
  return std::min(0.3, c.pulse_edge_sigma_us + 4.0 * c.pulse_edge_sigma_sd_us);
}
double max_width_error_us(const IqConfig& c) {
  return std::min(0.2, c.pulse_width_error_us + 4.0 * c.pulse_width_error_sd_us);
}

}  // namespace

IqPulseShape pulse_shape_of(const IqConfig& c, const IqMessage& m) {
  IqPulseShape s{c.pulse_edge_sigma_us, c.pulse_width_error_us, c.pulse_droop_per_us, c.pulse_chirp_rad,
                 c.pulse_chirp_us};
  if (c.pulse_edge_sigma_sd_us > 0.0 || c.pulse_width_error_sd_us > 0.0 || c.pulse_droop_sd_per_us > 0.0 ||
      c.pulse_chirp_sd_rad > 0.0) {
    // Per aircraft (per reply for fruit, which has no lasting identity).
    // Four draws whatever is on, so turning one spread on does not move
    // the others.
    Rng r(mix(c.seed, 0x5A9E5A9E00000000ULL + (m.fruit ? mix(m.icao, m.tx_ns) : m.icao)));
    const double ds = gaussian(r);
    const double dw = gaussian(r);
    const double dd = gaussian(r);
    const double dc = gaussian(r);
    if (c.pulse_edge_sigma_sd_us > 0.0) {
      s.edge_sigma_us = std::clamp(s.edge_sigma_us + c.pulse_edge_sigma_sd_us * ds, 0.01, max_edge_sigma_us(c));
    }
    if (c.pulse_width_error_sd_us > 0.0) {
      s.width_error_us = std::clamp(s.width_error_us + c.pulse_width_error_sd_us * dw, -0.2, max_width_error_us(c));
    }
    s.droop_per_us = std::clamp(s.droop_per_us + c.pulse_droop_sd_per_us * dd, -0.9, 0.9);
    s.chirp_rad += c.pulse_chirp_sd_rad * dc;
  }
  return s;
}

int diffuse_paths(const IqConfig& c, const IqMessage& m, IqPath* out) {
  const int n = std::clamp(c.diffuse_echoes, 0, kMaxDiffuseEchoes);
  if (n == 0) return 0;
  // Per message: the scatterers' phases change as the aircraft moves.
  Rng r(mix(c.seed, mix((m.mode_ac ? 0xD1FFAC0000000000ULL : 0xD1FF000000000000ULL) +
                            (m.fruit ? 0x0100000000ULL : 0) + m.icao,
                        m.tx_ns)));
  const IqPath& d = m.link.paths[0];
  const double scale = d.amplitude * std::sqrt(pm::db_to_power(c.diffuse_power_db) / (2.0 * n));
  const double cut = 1.0 - pm::exp(-5.0);  // delays cut at 5 means
  for (int k = 0; k < n; ++k) {
    const double u = r.uniform();
    const double delay_us = c.diffuse_min_delay_us - c.diffuse_decay_us * pm::log(1.0 - u * cut);
    const double gi = gaussian(r);
    const double gq = gaussian(r);
    const double dop = (2.0 * r.uniform() - 1.0) * c.diffuse_doppler_hz;
    out[k] = {d.delay_s + delay_us * 1e-6, scale * std::sqrt(gi * gi + gq * gq), d.phase_rad + pm::atan2(gq, gi),
              d.freq_hz + dop};
  }
  return n;
}

IqPlan plan_iq(const SynthConfig& synth, const SynthOutput& traffic, const IqConfig& cfg,
               std::span<const IqTransmitter> fixed_transmitters) {
  IqPlan plan;
  const SampleClock clock(cfg);
  plan.noise_dbm = -174.0 + pm::power_to_db(cfg.sample_rate_hz) + cfg.noise_figure_db;
  plan.noise_sigma = std::sqrt(pm::db_to_power(plan.noise_dbm - cfg.full_scale_dbm) / 2.0);
  // At least the traffic's duration plus the tail; extended below so every
  // message ends inside the recording.
  plan.total_samples =
      static_cast<std::uint64_t>(std::ceil(clock.sample_at(std::max(0.0, synth.duration_s) + std::max(0.0, cfg.tail_s))));

  Site site{synth.receiver_lat, synth.receiver_lon, static_cast<double>(synth.receiver_alt_m),
            cfg.antenna_height_m};

  if (fixed_transmitters.empty()) {
    for (const AircraftInfo& a : traffic.aircraft) {
      Rng r(mix(cfg.seed, 0x7700000000ULL + a.icao));
      IqTransmitter t;
      t.icao = a.icao;
      t.category = a.category;
      t.power_dbm = r.uniform(cfg.tx_power_min_dbm, std::max(cfg.tx_power_min_dbm, cfg.tx_power_max_dbm));
      t.offset_hz = std::clamp(gaussian(r) * cfg.tx_offset_sd_hz, -1e6, 1e6);
      t.drift_hz_per_s = gaussian(r) * cfg.tx_drift_sd_hz_per_s;
      if (cfg.tx_offset_tail_share > 0.0) {
        Rng tail(mix(cfg.seed, 0x7A1100000000ULL + a.icao));
        if (tail.chance(cfg.tx_offset_tail_share)) {
          t.offset_hz = tail.uniform(cfg.tx_offset_tail_min_hz, cfg.tx_offset_tail_max_hz);
        }
      }
      plan.transmitters.push_back(t);
    }
  } else {
    plan.transmitters.assign(fixed_transmitters.begin(), fixed_transmitters.end());
  }
  std::unordered_map<std::uint32_t, std::size_t> by_icao;
  for (std::size_t i = 0; i < plan.transmitters.size(); ++i) {
    by_icao.emplace(plan.transmitters[i].icao, i);
  }

  double edge = std::max(cfg.rise_us, cfg.fall_us) * 1e-6;
  if (pulse_shape_on(cfg)) {
    // Gaussian edges reach 5 sigma out; a wider pulse ends later.
    edge += (5.0 * max_edge_sigma_us(cfg) + std::max(0.0, max_width_error_us(cfg))) * 1e-6;
  }
  // Plans one message (Mode S, or Mode A/C when mode_ac is 'A' or 'C').
  auto place = [&](const Transmission& tr, char mode_ac) {
    const auto it = by_icao.find(tr.icao);
    if (it == by_icao.end()) return;
    const IqTransmitter& xmit = plan.transmitters[it->second];
    // Per-message draws depend on the message itself, not its index, so a
    // message renders the same whatever other traffic there is. Mode A/C
    // replies draw from their own stream.
    Rng mr(mix(cfg.seed, mix((mode_ac ? 0xAC51000000000000ULL : 0x5100000000000000ULL) + tr.icao, tr.tx_ns)));

    const double t = static_cast<double>(tr.tx_ns - synth.start_rx_ns) * 1e-9;
    Emitter e;
    e.lat = tr.lat;
    e.lon = tr.lon;
    e.alt_m = tr.on_ground ? synth.receiver_alt_m + kGroundAntennaM : tr.alt_ft * kFtToM;
    if (tr.on_ground && cfg.terrain) {
      e.alt_m = cfg.terrain->elevation_m(e.lat, e.lon).value_or(synth.receiver_alt_m) + kGroundAntennaM;
    }
    double st, ct;
    pm::sincos(tr.track_deg * kDeg, st, ct);
    e.vel_east_mps = tr.ground_speed_kt * kKtToMps * st;
    e.vel_north_mps = tr.ground_speed_kt * kKtToMps * ct;
    e.vel_up_mps = tr.on_ground ? 0.0 : tr.vertical_rate_fpm * kFpmToMps;
    e.power_dbm = xmit.power_dbm;
    e.carrier_offset_hz = xmit.offset_hz + xmit.drift_hz_per_s * t + gaussian(mr) * cfg.tx_jitter_sd_hz;
    const double phase0 = pm::kTwoPi * mr.uniform();

    IqMessage m;
    m.link = compute_link(site, e, cfg);
    if (m.link.terrain_loss_db) {
      ++plan.stats.terrain_covered;
      if (*m.link.terrain_loss_db > 0.0) ++plan.stats.terrain_attenuated;
    }
    if (cfg.lo_drift_ppm_per_s != 0.0) {
      // The LO is higher by center * drift * t: every path's baseband is lower.
      const double shift = cfg.center_hz * cfg.lo_drift_ppm_per_s * 1e-6 * t;
      m.link.baseband_hz -= shift;
      for (int p = 0; p < m.link.n_paths; ++p) m.link.paths[p].freq_hz -= shift;
    }
    if (m.link.ground_distance_m > m.link.horizon_m) ++plan.stats.beyond_horizon;
    m.snr_db = m.link.power_dbm - plan.noise_dbm;
    // Skipped only if every path is weak (an echo can outlive the direct path).
    double strongest = 0.0;
    for (int p = 0; p < m.link.n_paths; ++p) strongest = std::max(strongest, m.link.paths[p].amplitude);
    const double strongest_snr_db =
        strongest > 0 ? pm::power_to_db(strongest * strongest) + cfg.full_scale_dbm - plan.noise_dbm : -999.0;
    if (strongest_snr_db < cfg.min_snr_db) {
      ++plan.stats.too_weak;
      if (mode_ac) ++plan.stats.modeac_too_weak;
      return;
    }
    m.tx_ns = tr.tx_ns;
    m.icao = tr.icao;
    m.len = tr.len;
    m.mode_ac = mode_ac;
    std::memcpy(m.bytes, tr.bytes, tr.len);
    m.lat = tr.lat;
    m.lon = tr.lon;
    m.alt_ft = tr.alt_ft;
    m.tx_offset_hz = e.carrier_offset_hz;
    m.phase0 = phase0;
    m.arrival_s = t + m.link.range_m / kC;
    const double sample_rate_ratio = 1.0 + (cfg.rx_ppm + cfg.sample_clock_drift_ppm_per_s * m.arrival_s) * 1e-6;
    m.observed_hz = m.link.baseband_hz / sample_rate_ratio;
    m.sample_pos = clock.sample_at(m.arrival_s);
    double max_delay = 0.0;
    for (int p = 0; p < m.link.n_paths; ++p) max_delay = std::max(max_delay, m.link.paths[p].delay_s);
    m.first_sample = static_cast<std::int64_t>(std::floor(clock.sample_at(m.arrival_s - edge))) - 1;
    m.last_sample = static_cast<std::int64_t>(
                        std::ceil(clock.sample_at(m.arrival_s + max_delay + message_duration_s(m) + edge))) + 1;
    m.first_sample = std::max<std::int64_t>(m.first_sample, 0);
    plan.total_samples = std::max(plan.total_samples, static_cast<std::uint64_t>(m.last_sample) + 1);
    if (mode_ac) ++plan.stats.modeac_replies;
    plan.messages.push_back(m);
  };
  for (std::size_t i = 0; i < traffic.transmissions.size(); ++i) {
    ++plan.stats.transmissions;
    place(traffic.transmissions[i], 0);
  }
  if (cfg.modeac_rate_hz > 0.0) {
    for (const ModeAcReply& r : plan_mode_ac(synth, traffic, cfg)) place(r.tr, r.mode);
  }
  // Fruit (IqConfig::modeac_fruit_*, modes_fruit_*): replies from emitters
  // outside the traffic, at Poisson times over the traffic's duration, one
  // path, no geometry (the SNR is drawn directly).
  const double duration = std::max(0.0, synth.duration_s);
  const double f_lo = cfg.center_hz * (1.0 + cfg.rx_ppm * 1e-6);
  auto fruit_snr = [](Rng& r, double lo, double hi, double slope) {
    // Density proportional to 10^(-slope SNR / 10) over [lo, hi] (slope 1:
    // emitters spread evenly over the area, power ~ 1/r^2, so N(> P) ~ 1/P;
    // slope 0: uniform in dB). Inverse CDF.
    const double u = r.uniform();
    if (slope <= 0.0 || hi <= lo) return lo + (hi - lo) * u;
    const double k = slope * pm::kLn10 / 10.0;  // per dB, natural log
    return lo - pm::log(1.0 - u * (1.0 - pm::exp(-k * (hi - lo)))) / k;
  };
  auto add_fruit = [&](double t, double snr, Rng& r, IqMessage& m) {
    const double offset = std::clamp(gaussian(r) * cfg.tx_offset_sd_hz, -1e6, 1e6);
    m.phase0 = pm::kTwoPi * r.uniform();
    m.tx_ns = synth.start_rx_ns + static_cast<std::uint64_t>(std::llround(t * 1e9));
    m.fruit = true;
    m.snr_db = snr;
    m.link.power_dbm = plan.noise_dbm + snr;
    m.link.baseband_hz = cfg.center_hz + offset - f_lo;
    if (cfg.lo_drift_ppm_per_s != 0.0) m.link.baseband_hz -= cfg.center_hz * cfg.lo_drift_ppm_per_s * 1e-6 * t;
    m.link.n_paths = 1;
    m.link.paths[0] = {0.0, std::sqrt(pm::db_to_power(m.link.power_dbm - cfg.full_scale_dbm)), 0.0,
                       m.link.baseband_hz};
    m.tx_offset_hz = offset;
    m.arrival_s = t;
    const double sample_rate_ratio = 1.0 + (cfg.rx_ppm + cfg.sample_clock_drift_ppm_per_s * t) * 1e-6;
    m.observed_hz = m.link.baseband_hz / sample_rate_ratio;
    m.sample_pos = clock.sample_at(t);
    m.first_sample = std::max<std::int64_t>(static_cast<std::int64_t>(std::floor(clock.sample_at(t - edge))) - 1, 0);
    m.last_sample = static_cast<std::int64_t>(std::ceil(clock.sample_at(t + message_duration_s(m) + edge))) + 1;
    plan.total_samples = std::max(plan.total_samples, static_cast<std::uint64_t>(m.last_sample) + 1);
    plan.messages.push_back(m);
  };
  if (cfg.modeac_fruit_hz > 0.0) {
    Rng fr(mix(cfg.seed, 0xF2017AC000000000ULL));
    for (double t = 0.0;;) {
      t += -pm::log(1.0 - fr.uniform()) / cfg.modeac_fruit_hz;
      if (t >= duration) break;
      const double snr = fruit_snr(fr, cfg.modeac_fruit_snr_min_db, cfg.modeac_fruit_snr_max_db, cfg.modeac_fruit_slope);
      const bool mode_c = fr.chance(0.5);
      const std::uint64_t pick = fr.next();
      std::uint16_t code = 0;
      if (mode_c) {
        // -1,000 ... 45,000 ft in 100 ft steps.
        const auto hundreds = static_cast<std::int32_t>(pick % 461u) - 10;
        code = modes::feet_to_gillham(hundreds * 100).value_or(0);
      } else {
        code = static_cast<std::uint16_t>(pick & 0x7777u);
      }
      IqMessage m;
      m.len = 2;
      m.mode_ac = mode_c ? 'C' : 'A';
      m.bytes[0] = static_cast<std::uint8_t>(code >> 8);
      m.bytes[1] = static_cast<std::uint8_t>(code & 0xFF);
      add_fruit(t, snr, fr, m);
      ++plan.stats.modeac_fruit;
    }
  }
  if (cfg.modes_fruit_hz > 0.0) {
    Rng fr(mix(cfg.seed, 0xF2017D5000000000ULL));
    for (double t = 0.0;;) {
      t += -pm::log(1.0 - fr.uniform()) / cfg.modes_fruit_hz;
      if (t >= duration) break;
      const double snr = fruit_snr(fr, cfg.modes_fruit_snr_min_db, cfg.modes_fruit_snr_max_db, cfg.modes_fruit_slope);
      // Format mix: DF0 35%, DF11 35%, DF4 15%, DF17 15%; random content
      // and address, parity right (AP formats overlay the address).
      const double which = fr.uniform();
      const int df = which < 0.35 ? 0 : which < 0.70 ? 11 : which < 0.85 ? 4 : 17;
      IqMessage m;
      m.len = df == 17 ? 14 : 7;
      const auto icao = static_cast<std::uint32_t>(fr.below(0xFFFFFFu) + 1u);
      for (int b = 0; b < m.len - 3; ++b) m.bytes[b] = static_cast<std::uint8_t>(fr.next() >> 56);
      m.bytes[0] = static_cast<std::uint8_t>(static_cast<unsigned>(df) << 3 | (m.bytes[0] & 0x07u));
      if (df == 11 || df == 17) {
        m.bytes[0] = static_cast<std::uint8_t>(static_cast<unsigned>(df) << 3 | 5u);  // CA 5: airborne
        m.bytes[1] = static_cast<std::uint8_t>(icao >> 16);
        m.bytes[2] = static_cast<std::uint8_t>(icao >> 8);
        m.bytes[3] = static_cast<std::uint8_t>(icao);
      }
      std::uint32_t parity = modes::crc24(m.bytes, static_cast<std::size_t>(m.len - 3));
      if (df == 0 || df == 4) parity ^= icao;
      m.bytes[m.len - 3] = static_cast<std::uint8_t>(parity >> 16);
      m.bytes[m.len - 2] = static_cast<std::uint8_t>(parity >> 8);
      m.bytes[m.len - 1] = static_cast<std::uint8_t>(parity);
      m.icao = icao;
      add_fruit(t, snr, fr, m);
      ++plan.stats.modes_fruit;
    }
  }

  std::stable_sort(plan.messages.begin(), plan.messages.end(),
                   [](const IqMessage& a, const IqMessage& b) { return a.first_sample < b.first_sample; });

  // Collisions: any overlap of two rendered spans.
  for (std::size_t i = 0; i < plan.messages.size(); ++i) {
    IqMessage& a = plan.messages[i];
    for (std::size_t j = i + 1; j < plan.messages.size() && plan.messages[j].first_sample <= a.last_sample; ++j) {
      IqMessage& b = plan.messages[j];
      a.collided = b.collided = true;
      a.interferer_db = std::max(a.interferer_db, b.snr_db - a.snr_db);
      b.interferer_db = std::max(b.interferer_db, a.snr_db - b.snr_db);
    }
  }
  if (cfg.diffuse_echoes > 0) {
    // The diffuse copies render past each span (delays cut at 5 means).
    const double max_delay_s =
        (cfg.diffuse_min_delay_us + 5.0 * cfg.diffuse_decay_us) * 1e-6;
    plan.diffuse_tail_samples =
        static_cast<std::int64_t>(std::ceil(max_delay_s * cfg.sample_rate_hz * (1.0 + 1e-3))) + 2;
  }
  for (const IqMessage& m : plan.messages) {
    if (m.collided) ++plan.stats.collided;
    plan.max_span_samples =
        std::max(plan.max_span_samples, m.last_sample + plan.diffuse_tail_samples - m.first_sample + 1);
    plan.total_samples =
        std::max(plan.total_samples, static_cast<std::uint64_t>(m.last_sample + plan.diffuse_tail_samples) + 1);
  }
  plan.stats.rendered = plan.messages.size();
  return plan;
}

std::size_t render_iq_chunk(const IqPlan& plan, const IqConfig& cfg, std::uint64_t chunk, float* out) {
  const std::uint64_t n0 = chunk * kIqChunkSamples;
  if (n0 >= plan.total_samples) return 0;
  const std::size_t n = static_cast<std::size_t>(std::min<std::uint64_t>(kIqChunkSamples, plan.total_samples - n0));

  thread_local std::vector<double> acc;
  acc.assign(2 * n, 0.0);

  const SampleClock clock(cfg);
  const double dt = 1.0 / clock.initial_hz;
  const int k_over = std::clamp(cfg.oversample, 1, 64);
  const double dsub = dt / k_over;
  const double rise = std::max(cfg.rise_us, 1e-3) * 1e-6;
  const double fall = std::max(cfg.fall_us, 1e-3) * 1e-6;

  // Messages whose span can reach this chunk: they start at most
  // max_span_samples before it.
  const auto lo = static_cast<std::int64_t>(n0) - plan.max_span_samples;
  auto it = std::lower_bound(plan.messages.begin(), plan.messages.end(), lo,
                             [](const IqMessage& m, std::int64_t v) { return m.first_sample < v; });
  const auto end_sample = static_cast<std::int64_t>(n0 + n) - 1;
  Interval pulses[4 + 112];
  double gain_r[4 + 112], gain_i[4 + 112];
  const bool jitter =
      cfg.pulse_amp_jitter > 0.0 || cfg.pulse_phase_jitter_rad > 0.0 || cfg.pulse_phase_wander_rad > 0.0;
  const bool shaped = pulse_shape_on(cfg);
  IqPath paths[kMaxIqPaths + kMaxDiffuseEchoes];
  for (; it != plan.messages.end() && it->first_sample <= end_sample; ++it) {
    const IqMessage& m = *it;
    if (m.last_sample + plan.diffuse_tail_samples < static_cast<std::int64_t>(n0)) continue;
    const int np = m.mode_ac ? mode_ac_intervals(m.bytes, pulses) : pulse_intervals(m.bytes, m.len, pulses);
    // Per-pulse transmitter gains (IqConfig::pulse_*): drawn from the
    // message's own stream, so every chunk a message touches gets the same
    // ones. Three draws per pulse whatever is on, so turning one part on
    // does not change the others.
    if (jitter) {
      Rng jr(mix(cfg.seed, mix((m.mode_ac ? 0x9F15EAC000000000ULL : 0x9F15E00000000000ULL) + m.icao, m.tx_ns)));
      // Only a share of the transponders wander (decided per aircraft; per
      // reply for fruit, which has no lasting identity).
      double wander = cfg.pulse_phase_wander_rad;
      if (wander > 0.0 && cfg.pulse_wander_share < 1.0) {
        Rng wr(mix(cfg.seed, 0x9F15A11C00000000ULL + (m.fruit ? mix(m.icao, m.tx_ns) : m.icao)));
        if (!wr.chance(cfg.pulse_wander_share)) wander = 0.0;
      }
      double walk = 0.0;
      for (int q = 0; q < np; ++q) {
        const double da = gaussian(jr);
        const double dp = gaussian(jr);
        const double dw = gaussian(jr);
        if (q > 0) {
          const double gap_us = 0.5e6 * ((pulses[q].a + pulses[q].b) - (pulses[q - 1].a + pulses[q - 1].b));
          walk += wander * std::sqrt(gap_us) * dw;
        }
        const double g = std::max(0.0, 1.0 + cfg.pulse_amp_jitter * da);
        double sn, cs;
        pm::sincos(cfg.pulse_phase_jitter_rad * dp + walk, sn, cs);
        gain_r[q] = g * cs;
        gain_i[q] = g * sn;
      }
    }
    // Within-pulse shape (IqConfig::pulse_edge_sigma_us etc.).
    IqPulseShape shape;
    double reach = 0.0, inv_edge = 0.0, widen = 0.0, droop = 0.0, chirp_s = 1.0;
    if (shaped) {
      shape = pulse_shape_of(cfg, m);
      widen = shape.width_error_us * 1e-6;
      droop = shape.droop_per_us * 1e6;
      chirp_s = shape.chirp_us * 1e-6;
      if (shape.edge_sigma_us > 0.0) {
        reach = 5.0 * shape.edge_sigma_us * 1e-6;
        inv_edge = 1.0 / (std::sqrt(2.0) * shape.edge_sigma_us * 1e-6);
      } else {
        reach = std::max(rise, fall) / 2;
      }
    }
    // Paths: the link's, then the diffuse copies (rendered past the span).
    const int n_direct = m.link.n_paths;
    for (int p = 0; p < n_direct; ++p) paths[p] = m.link.paths[p];
    const int n_all = n_direct + diffuse_paths(cfg, m, paths + n_direct);
    const std::int64_t s_begin = std::max<std::int64_t>(m.first_sample, static_cast<std::int64_t>(n0));
    for (int p = 0; p < n_all; ++p) {
      const IqPath& path = paths[p];
      const std::int64_t s_end =
          std::min<std::int64_t>(m.last_sample + (p < n_direct ? 0 : plan.diffuse_tail_samples), end_sample);
      const double ta = m.arrival_s + path.delay_s;
      // Time of the first point, relative to this path's preamble start.
      double trel = static_cast<double>(s_begin) * dt - dt / 2 + dsub / 2 - ta;
      double pr, pi;  // carrier phasor
      pm::sincos(m.phase0 + path.phase_rad + pm::kTwoPi * path.freq_hz * trel, pi, pr);
      double rr, ri;  // rotation per point
      pm::sincos(pm::kTwoPi * path.freq_hz * dsub, ri, rr);
      const double scale = path.amplitude / k_over;
      int q = 0;  // first pulse that has not ended yet
      for (std::int64_t s = s_begin; s <= s_end; ++s) {
        double step = dsub;
        if (clock.slope_hz_per_s != 0.0) {
          // Integrate over this sample's own aperture. Anchor the carrier
          // at its first sub-sample so chunk boundaries cannot move it.
          const double index = static_cast<double>(s);
          const double left = clock.time_at(index - 0.5);
          step = (clock.time_at(index + 0.5) - left) / k_over;
          trel = left - ta + step / 2;
          pm::sincos(m.phase0 + path.phase_rad + pm::kTwoPi * path.freq_hz * trel, pi, pr);
          pm::sincos(pm::kTwoPi * path.freq_hz * step, ri, rr);
        }
        double si = 0.0, sq = 0.0;
        for (int k = 0; k < k_over; ++k) {
          if (shaped) {
            // Every pulse within reach: Gaussian edges overlap neighbours.
            while (q < np && trel > pulses[q].b + widen + reach) ++q;
            double er = 0.0, ei = 0.0;
            for (int u = q; u < np && pulses[u].a - reach <= trel; ++u) {
              const double a = pulses[u].a;
              const double b = pulses[u].b + widen;
              double env;
              if (inv_edge > 0.0) {
                env = trel - a > reach && b - trel > reach
                          ? 1.0
                          : 0.5 * (pm::erf((trel - a) * inv_edge) - pm::erf((trel - b) * inv_edge));
              } else {
                env = std::clamp(std::min((trel - a) / rise + 0.5, (b - trel) / fall + 0.5), 0.0, 1.0);
              }
              if (env <= 0.0) continue;
              const double since = std::max(trel - a, 0.0);
              env *= std::max(0.0, 1.0 - droop * since);
              double cr = env, ci = 0.0;
              if (shape.chirp_rad != 0.0) {
                double sn, cs;
                pm::sincos(shape.chirp_rad * pm::exp(-since / chirp_s), sn, cs);
                cr = env * cs;
                ci = env * sn;
              }
              if (jitter) {
                const double jr = cr * gain_r[u] - ci * gain_i[u];
                ci = cr * gain_i[u] + ci * gain_r[u];
                cr = jr;
              }
              er += cr;
              ei += ci;
            }
            si += er * pr - ei * pi;
            sq += er * pi + ei * pr;
          } else {
            while (q < np && trel > pulses[q].b + fall / 2) ++q;
            if (q < np) {
              const double up = (trel - pulses[q].a) / rise + 0.5;
              const double down = (pulses[q].b - trel) / fall + 0.5;
              const double env = std::clamp(std::min(up, down), 0.0, 1.0);
              if (jitter) {
                const double er = env * gain_r[q];
                const double ei = env * gain_i[q];
                si += er * pr - ei * pi;
                sq += er * pi + ei * pr;
              } else {
                si += env * pr;
                sq += env * pi;
              }
            }
          }
          const double nr = pr * rr - pi * ri;
          pi = pr * ri + pi * rr;
          pr = nr;
          trel += step;
        }
        const auto idx = static_cast<std::size_t>(s - static_cast<std::int64_t>(n0));
        acc[2 * idx] += si * scale;
        acc[2 * idx + 1] += sq * scale;
      }
    }
  }

  if (cfg.noise) {
    Rng r(mix(cfg.seed, 0x40000000000000ULL + chunk));
    for (std::size_t i = 0; i < n; ++i) {
      // One Box-Muller draw gives both components.
      const double u1 = 1.0 - r.uniform();
      const double u2 = r.uniform();
      const double rad = std::sqrt(-2.0 * pm::log(u1)) * plan.noise_sigma;
      double s, c;
      pm::sincos(pm::kTwoPi * u2, s, c);
      acc[2 * i] += rad * c;
      acc[2 * i + 1] += rad * s;
    }
  }

  // Analog impairments after the noise (the mixer sees the front end's noise).
  double sphi = 0.0, cphi = 1.0;
  pm::sincos(cfg.iq_phase_deg * kDeg, sphi, cphi);
  const double qgain = 1.0 + cfg.iq_gain_imbalance;
  for (std::size_t i = 0; i < n; ++i) {
    const double ii = acc[2 * i];
    const double qq = acc[2 * i + 1];
    out[2 * i] = static_cast<float>(ii + cfg.dc_i);
    out[2 * i + 1] = static_cast<float>(qgain * (qq * cphi + ii * sphi) + cfg.dc_q);
  }
  return n;
}

std::uint64_t quantize_iq(const float* iq, std::size_t n, IqFormat format, std::uint8_t* dst) {
  std::uint64_t clipped = 0;
  for (std::size_t i = 0; i < n; ++i) {
    const double x[2] = {static_cast<double>(iq[2 * i]), static_cast<double>(iq[2 * i + 1])};
    bool clip = false;
    for (std::size_t c = 0; c < 2; ++c) {
      double v = x[c];
      if (!(v == v)) v = 0.0;  // NaN cannot come from a validated config; never cast it
      if (v > 1.0 || v < -1.0 || x[c] != x[c]) clip = true;
      switch (format) {
        case IqFormat::kCu8: {
          const double y = std::clamp(std::floor(v * 127.5 + 128.0), 0.0, 255.0);
          dst[2 * i + c] = static_cast<std::uint8_t>(y);
          break;
        }
        case IqFormat::kCs8: {
          const double y = std::clamp(std::floor(v * 127.0 + 0.5), -128.0, 127.0);
          dst[2 * i + c] = static_cast<std::uint8_t>(static_cast<std::int8_t>(y));
          break;
        }
        case IqFormat::kCs16: {
          const double y = std::clamp(std::floor(v * 32767.0 + 0.5), -32768.0, 32767.0);
          const auto u = static_cast<std::uint16_t>(static_cast<std::int16_t>(y));
          dst[4 * i + 2 * c] = static_cast<std::uint8_t>(u & 0xFF);
          dst[4 * i + 2 * c + 1] = static_cast<std::uint8_t>(u >> 8);
          break;
        }
        case IqFormat::kCf32: {
          const auto u = std::bit_cast<std::uint32_t>(static_cast<float>(v));
          for (std::size_t b = 0; b < 4; ++b) dst[8 * i + 4 * c + b] = static_cast<std::uint8_t>(u >> (8 * b));
          break;
        }
      }
    }
    if (clip) ++clipped;
  }
  return clipped;
}

std::string sigmf_meta(const SynthConfig& synth, const IqConfig& cfg, const IqPlan& plan, bool scheduled) {
  Fmt j;
  j.s.reserve(512 + plan.messages.size() * 700);
  j.add("{\n  \"global\": {\n");
  j.add("    \"core:datatype\": \"%s\",\n", sigmf_datatype(cfg.format));
  const bool drifting = cfg.sample_clock_drift_ppm_per_s != 0.0;
  j.add(drifting ? "    \"core:sample_rate\": %.17g,\n" : "    \"core:sample_rate\": %.3f,\n", cfg.sample_rate_hz);
  j.add("    \"core:version\": \"1.0.0\",\n");
  j.add("    \"core:num_channels\": 1,\n");
  j.add("    \"core:recorder\": \"adsb-iqsynth\",\n");
  j.add("    \"core:hw\": \"synthetic 1090 MHz receiver\",\n");
  j.add("    \"core:description\": \"Synthetic Mode S / ADS-B scenario: %d aircraft, %.3f s. "
        "Generated; never transmit it over the air.\",\n",
        synth.aircraft, synth.duration_s);
  j.add("    \"core:extensions\": [{\"name\": \"adsb\", \"version\": \"0.1.0\", \"optional\": true}],\n");
  if (scheduled) j.add("    \"adsb:traffic_source\": \"schedule\",\n");
  j.add("    \"adsb:receiver\": {\"lat\": %.7f, \"lon\": %.7f, \"ground_alt_m\": %d, \"antenna_height_m\": %.2f, "
        "\"antenna\": \"%s\", \"cable_loss_db\": %.2f, \"noise_figure_db\": %.2f, \"full_scale_dbm\": %.2f, ",
        synth.receiver_lat, synth.receiver_lon, synth.receiver_alt_m, cfg.antenna_height_m,
        cfg.antenna == AntennaPattern::kDipole ? "vertical dipole" : "omni", cfg.cable_loss_db,
        cfg.noise_figure_db, cfg.full_scale_dbm);
  if (drifting) {
    j.add("\"ppm\": %.17g, \"sample_clock_drift_ppm_per_s\": %.17g, ", cfg.rx_ppm, cfg.sample_clock_drift_ppm_per_s);
  } else {
    j.add("\"ppm\": %.4f, ", cfg.rx_ppm);
  }
  j.add("\"lo_drift_ppm_per_s\": %.6f, \"dc_i\": %.5f, \"dc_q\": %.5f, \"iq_gain_imbalance\": %.5f, "
        "\"iq_phase_deg\": %.4f},\n", cfg.lo_drift_ppm_per_s, cfg.dc_i, cfg.dc_q, cfg.iq_gain_imbalance, cfg.iq_phase_deg);
  j.add("    \"adsb:noise\": {\"enabled\": %s, \"dbm\": %.3f, \"sigma_fs\": %.8f},\n", cfg.noise ? "true" : "false",
        plan.noise_dbm, plan.noise_sigma);
  j.add("    \"adsb:channel\": {\"doppler\": %s, \"k_factor\": %.6f, \"diffraction_db_per_km\": %.3f, "
        "\"ground_reflection\": %.3f, \"reflectors\": [",
        cfg.doppler ? "true" : "false", cfg.k_factor, cfg.diffraction_db_per_km, cfg.ground_reflection);
  for (std::size_t i = 0; i < cfg.reflectors.size(); ++i) {
    const Reflector& r = cfg.reflectors[i];
    j.add("%s{\"lat\": %.7f, \"lon\": %.7f, \"alt_m\": %.2f, \"loss_db\": %.2f}", i ? ", " : "", r.lat, r.lon,
          r.alt_m, r.loss_db);
  }
  j.add("]");
  if (cfg.ground_bounce_doppler) j.add(", \"ground_bounce_doppler\": true");
  j.add("},\n");
  if (cfg.tx_antenna != TxAntenna::kOmni) {
    j.add("    \"adsb:tx_antenna\": {\"mount\": \"%s\", \"shadow_db\": %.3f},\n",
          cfg.tx_antenna == TxAntenna::kTop ? "top" : "bottom", cfg.tx_shadow_db);
  }
  if (cfg.terrain) {
    j.add("    \"adsb:terrain\": {\"model\": \"single-knife-edge\", \"cell_size_deg\": %.17g, "
          "\"west_deg\": %.17g, \"south_deg\": %.17g, "
          "\"direct_covered\": %llu, \"direct_attenuated\": %llu},\n",
          cfg.terrain->cell_size_deg(), cfg.terrain->west_deg(), cfg.terrain->south_deg(),
          static_cast<unsigned long long>(plan.stats.terrain_covered),
          static_cast<unsigned long long>(plan.stats.terrain_attenuated));
  }
  if (!scheduled && synth.mix.enabled) {
    j.add("    \"adsb:traffic_mix\": %s,\n", traffic_mix_json(synth.mix).c_str());
  }
  j.add("    \"adsb:generator\": {\"seed\": %llu, ", static_cast<unsigned long long>(cfg.seed));
  if (!scheduled) {
    j.add("\"traffic_seed\": %llu, ", static_cast<unsigned long long>(synth.seed));
  }
  j.add("\"oversample\": %d, \"rise_us\": %.3f, \"fall_us\": %.3f, ", cfg.oversample, cfg.rise_us, cfg.fall_us);
  if (!scheduled) {
    j.add("\"tx_offset_sd_hz\": %.3f, \"tx_drift_sd_hz_per_s\": %.4f, ", cfg.tx_offset_sd_hz, cfg.tx_drift_sd_hz_per_s);
  }
  if (cfg.tx_offset_tail_share > 0.0) {
    j.add("\"tx_offset_tail\": {\"share\": %.4f, \"min_hz\": %.1f, \"max_hz\": %.1f}, ", cfg.tx_offset_tail_share,
          cfg.tx_offset_tail_min_hz, cfg.tx_offset_tail_max_hz);
  }
  if (cfg.pulse_amp_jitter > 0.0 || cfg.pulse_phase_jitter_rad > 0.0 || cfg.pulse_phase_wander_rad > 0.0) {
    j.add("\"pulse_amp_jitter\": %.4f, \"pulse_phase_jitter_rad\": %.4f, \"pulse_phase_wander_rad\": %.4f, "
          "\"pulse_wander_share\": %.4f, ",
          cfg.pulse_amp_jitter, cfg.pulse_phase_jitter_rad, cfg.pulse_phase_wander_rad, cfg.pulse_wander_share);
  }
  if (pulse_shape_on(cfg)) {
    j.add("\"pulse_shape\": {\"edge_sigma_us\": %.4f, \"width_error_us\": %.4f, \"droop_per_us\": %.4f, "
          "\"chirp_rad\": %.4f, \"chirp_us\": %.4f, \"edge_sigma_sd_us\": %.4f, \"width_error_sd_us\": %.4f, "
          "\"droop_sd_per_us\": %.4f, \"chirp_sd_rad\": %.4f}, ",
          cfg.pulse_edge_sigma_us, cfg.pulse_width_error_us, cfg.pulse_droop_per_us, cfg.pulse_chirp_rad,
          cfg.pulse_chirp_us, cfg.pulse_edge_sigma_sd_us, cfg.pulse_width_error_sd_us, cfg.pulse_droop_sd_per_us,
          cfg.pulse_chirp_sd_rad);
  }
  if (cfg.diffuse_echoes > 0) {
    j.add("\"diffuse_multipath\": {\"echoes\": %d, \"power_db\": %.2f, \"decay_us\": %.3f, \"min_delay_us\": %.3f, "
          "\"doppler_hz\": %.1f}, ",
          cfg.diffuse_echoes, cfg.diffuse_power_db, cfg.diffuse_decay_us, cfg.diffuse_min_delay_us,
          cfg.diffuse_doppler_hz);
  }
  j.add("\"tx_jitter_sd_hz\": %.3f, "
        "\"min_snr_db\": %.2f, \"tail_s\": %.3f, \"start_rx_ns\": %llu},\n",
        cfg.tx_jitter_sd_hz, cfg.min_snr_db, cfg.tail_s, static_cast<unsigned long long>(synth.start_rx_ns));
  j.add("    \"adsb:stats\": {\"transmissions\": %llu, \"rendered\": %llu, \"too_weak\": %llu, "
        "\"beyond_horizon\": %llu, \"collided\": %llu, \"samples\": %llu},\n",
        static_cast<unsigned long long>(plan.stats.transmissions),
        static_cast<unsigned long long>(plan.stats.rendered), static_cast<unsigned long long>(plan.stats.too_weak),
        static_cast<unsigned long long>(plan.stats.beyond_horizon),
        static_cast<unsigned long long>(plan.stats.collided),
        static_cast<unsigned long long>(plan.total_samples));
  if (cfg.modeac_rate_hz > 0.0) {
    j.add("    \"adsb:mode_ac\": {\"rate_hz\": %.4f, \"radars\": %d, \"beam_deg\": %.3f, \"mode_c_share\": %.4f, "
          "\"reply_efficiency\": %.4f, \"spi_share\": %.4f, \"replies\": %llu, \"too_weak\": %llu},\n",
          cfg.modeac_rate_hz, cfg.modeac_radars, cfg.modeac_beam_deg, cfg.modeac_mode_c_share,
          cfg.modeac_reply_efficiency, cfg.modeac_spi_share, static_cast<unsigned long long>(plan.stats.modeac_replies),
          static_cast<unsigned long long>(plan.stats.modeac_too_weak));
  }
  if (cfg.modeac_fruit_hz > 0.0) {
    j.add("    \"adsb:mode_ac_fruit\": {\"rate_hz\": %.3f, \"snr_min_db\": %.2f, \"snr_max_db\": %.2f, "
          "\"slope\": %.3f, \"replies\": %llu},\n",
          cfg.modeac_fruit_hz, cfg.modeac_fruit_snr_min_db, cfg.modeac_fruit_snr_max_db, cfg.modeac_fruit_slope,
          static_cast<unsigned long long>(plan.stats.modeac_fruit));
  }
  if (cfg.modes_fruit_hz > 0.0) {
    j.add("    \"adsb:mode_s_fruit\": {\"rate_hz\": %.3f, \"snr_min_db\": %.2f, \"snr_max_db\": %.2f, "
          "\"slope\": %.3f, \"replies\": %llu},\n",
          cfg.modes_fruit_hz, cfg.modes_fruit_snr_min_db, cfg.modes_fruit_snr_max_db, cfg.modes_fruit_slope,
          static_cast<unsigned long long>(plan.stats.modes_fruit));
  }
  j.add("    \"adsb:transmitters\": [");
  for (std::size_t i = 0; i < plan.transmitters.size(); ++i) {
    const IqTransmitter& t = plan.transmitters[i];
    j.add("%s\n      {\"icao\": \"%06X\", \"category\": \"%02X\", \"power_dbm\": %.2f, \"offset_hz\": %.3f, "
          "\"drift_hz_per_s\": %.5f}",
          i ? "," : "", t.icao, t.category, t.power_dbm, t.offset_hz, t.drift_hz_per_s);
  }
  j.add("\n    ]\n  },\n");
  j.add("  \"captures\": [{\"core:sample_start\": 0, \"core:frequency\": %.3f}],\n", cfg.center_hz);
  j.add("  \"annotations\": [");
  for (std::size_t i = 0; i < plan.messages.size(); ++i) {
    const IqMessage& m = plan.messages[i];
    char hex[29];
    for (int b = 0; b < m.len; ++b) std::snprintf(hex + 2 * b, 3, "%02X", m.bytes[b]);
    const int df = m.bytes[0] >> 3;
    const double f = cfg.center_hz + m.observed_hz;
    char label[8];
    if (m.mode_ac) std::snprintf(label, sizeof label, "MODE%c", m.mode_ac);
    else std::snprintf(label, sizeof label, "DF%d", df);
    j.add("%s\n    {\"core:sample_start\": %lld, \"core:sample_count\": %lld, \"core:freq_lower_edge\": %.1f, "
          "\"core:freq_upper_edge\": %.1f, \"core:label\": \"%s\", \"core:generator\": \"adsb-iqsynth\", ",
          i ? "," : "", static_cast<long long>(m.first_sample),
          static_cast<long long>(m.last_sample - m.first_sample + 1), f - 0.5e6, f + 0.5e6, label);
    if (m.mode_ac) {
      // Code word as readsb's Beast type '1' payload (adsb:hex), and what it says.
      const auto code = static_cast<std::uint16_t>(m.bytes[0] << 8 | m.bytes[1]);
      j.add("\"adsb:mode_ac\": \"%c\", \"adsb:spi\": %s, ", m.mode_ac,
            (code & modes::kModeAcSpiBit) ? "true" : "false");

      if (m.mode_ac == 'A') {
        j.add("\"adsb:squawk\": \"%04X\", ", code & 0x7777u);
      } else if (const auto ft = modes::gillham_to_feet(code)) {
        j.add("\"adsb:modec_alt_ft\": %d, ", static_cast<int>(*ft));
      } else {
        j.add("\"adsb:modec_alt_ft\": null, ");
      }
    }
    if (m.fruit) j.add("\"adsb:fruit\": true, ");
    j.add("\"adsb:hex\": \"%s\", \"adsb:icao\": \"%06X\", \"adsb:tx_ns\": %llu, \"adsb:sample_pos\": %.4f, ", hex,
          m.icao, static_cast<unsigned long long>(m.tx_ns), m.sample_pos);
    if (drifting) j.add("\"adsb:arrival_s\": %.12f, ", m.arrival_s);
    j.add("\"adsb:snr_db\": %.2f, \"adsb:power_dbm\": %.2f, \"adsb:range_m\": %.1f, \"adsb:elevation_deg\": %.3f, "
          "\"adsb:range_rate_mps\": %.3f, ",
          m.snr_db, m.link.power_dbm, m.link.range_m, m.link.elevation_deg, m.link.range_rate_mps);
    if (cfg.tx_antenna != TxAntenna::kOmni) {
      j.add("\"adsb:tx_antenna_gain_db\": %.3f, ", m.link.tx_antenna_gain_db);
    }
    j.add("\"adsb:tx_offset_hz\": %.3f, \"adsb:doppler_hz\": %.3f, \"adsb:observed_hz\": %.3f, "
          "\"adsb:paths\": %d, \"adsb:collided\": %s, ",
          m.tx_offset_hz, m.link.doppler_hz, m.observed_hz, m.link.n_paths, m.collided ? "true" : "false");
    if (cfg.terrain) {
      if (m.link.terrain_loss_db) j.add("\"adsb:terrain_loss_db\": %.3f, ", *m.link.terrain_loss_db);
      else j.add("\"adsb:terrain_loss_db\": null, ");
    }
    if (cfg.ground_bounce_doppler) {
      j.add("\"adsb:path_truth\": [");
      for (int p = 0; p < m.link.n_paths; ++p) {
        const IqPath& path = m.link.paths[p];
        const char* kind = p == 0 ? "direct" : (p == 1 && m.link.has_ground_reflection ? "ground" : "reflector");
        // The transmitter offset and receiver LO terms are common to all rays.
        const double doppler = m.link.doppler_hz + (path.freq_hz - m.link.paths[0].freq_hz);
        j.add("%s{\"kind\": \"%s\", \"delay_s\": %.12f, \"doppler_hz\": %.3f}",
              p == 0 ? "" : ", ", kind, path.delay_s, doppler);
      }
      j.add("], ");
    }
    if (m.collided) j.add("\"adsb:interferer_db\": %.2f, ", m.interferer_db);
    else j.add("\"adsb:interferer_db\": null, ");
    j.add("\"adsb:lat\": %.7f, \"adsb:lon\": %.7f, \"adsb:alt_ft\": %.1f}", m.lat, m.lon, m.alt_ft);
  }
  j.add("\n  ]\n}\n");
  return j.s;
}

}  // namespace adsb::sim
