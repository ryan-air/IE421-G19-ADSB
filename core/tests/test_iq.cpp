// Tests for the synthetic IQ scenario generator (sim/iq.hpp) and the
// portable math it relies on.

#include <gtest/gtest.h>

#include <cmath>
#include <complex>
#include <cstring>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "adsb/common/hash.hpp"
#include "adsb/common/portable_math.hpp"
#include "adsb/modes/altitude.hpp"
#include "adsb/modes/crc24.hpp"
#include "adsb/modes/encoder.hpp"
#include "adsb/sim/iq.hpp"
#include "adsb/sim/synth.hpp"

namespace {

using namespace adsb::sim;

constexpr double kC = 299'792'458.0;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

SynthConfig one_message_synth() {
  SynthConfig s;
  s.duration_s = 0.002;
  return s;
}

Transmission transmission(const SynthConfig& s, const adsb::modes::Frame& f, double north_deg, double alt_ft,
                          double t_s = 0.0002) {
  Transmission tr;
  tr.tx_ns = s.start_rx_ns + static_cast<std::uint64_t>(t_s * 1e9);
  tr.icao = 0xABCDEF;
  tr.len = f.len;
  std::memcpy(tr.bytes, f.bytes, f.len);
  tr.lat = s.receiver_lat + north_deg;
  tr.lon = s.receiver_lon;
  tr.alt_ft = alt_ft;
  tr.ground_speed_kt = 0;
  return tr;
}

SynthOutput traffic_of(std::vector<Transmission> txs) {
  SynthOutput out;
  for (const auto& t : txs) {
    bool known = false;
    for (const auto& a : out.aircraft) known = known || a.icao == t.icao;
    if (!known) {
      AircraftInfo a;
      a.icao = t.icao;
      out.aircraft.push_back(a);
    }
  }
  out.transmissions = std::move(txs);
  return out;
}

// A clean config: no noise, no multipath, omni antenna, no transmitter
// randomness unless a test sets it.
IqConfig clean_config(double rate = 2.4e6) {
  IqConfig c;
  c.sample_rate_hz = rate;
  c.noise = false;
  c.ground_reflection = 0.0;
  c.antenna = AntennaPattern::kOmni;
  c.tx_offset_sd_hz = 0.0;
  c.tx_drift_sd_hz_per_s = 0.0;
  c.tx_jitter_sd_hz = 0.0;
  c.full_scale_dbm = -40.0;  // nothing clips
  return c;
}

std::vector<float> render_all(const IqPlan& plan, const IqConfig& cfg) {
  std::vector<float> out(2 * plan.total_samples);
  std::vector<float> chunk(2 * kIqChunkSamples);
  for (std::uint64_t c = 0;; ++c) {
    const std::size_t n = render_iq_chunk(plan, cfg, c, chunk.data());
    if (n == 0) break;
    std::memcpy(out.data() + 2 * c * kIqChunkSamples, chunk.data(), 2 * n * sizeof(float));
  }
  return out;
}

double mag(const std::vector<float>& iq, double pos) {
  const auto i = static_cast<std::size_t>(std::floor(pos));
  const double f = pos - static_cast<double>(i);
  auto m = [&](std::size_t k) { return std::hypot(static_cast<double>(iq[2 * k]), static_cast<double>(iq[2 * k + 1])); };
  return m(i) * (1 - f) + m(i + 1) * f;
}

// Reference slicer: compares the energy of the two half-bits of every bit at
// the annotated position. Not a demodulator (it is told where the message
// is); it checks that the waveform carries the right bits.
std::vector<std::uint8_t> slice(const std::vector<float>& iq, double sample_pos, double fs, int len) {
  std::vector<std::uint8_t> out(static_cast<std::size_t>(len), 0);
  for (int b = 0; b < len * 8; ++b) {
    double e[2] = {0, 0};
    for (int h = 0; h < 2; ++h) {
      for (int k = 0; k < 5; ++k) {
        const double t_us = 8.0 + b + 0.5 * h + 0.1 + 0.3 * k / 4.0;
        e[h] += mag(iq, sample_pos + t_us * 1e-6 * fs);
      }
    }
    if (e[0] > e[1]) out[static_cast<std::size_t>(b / 8)] |= static_cast<std::uint8_t>(0x80 >> (b % 8));
  }
  return out;
}

std::vector<float> dequantize(const std::vector<std::uint8_t>& q, IqFormat f, std::size_t n) {
  std::vector<float> out(2 * n);
  for (std::size_t i = 0; i < 2 * n; ++i) {
    switch (f) {
      case IqFormat::kCu8: out[i] = static_cast<float>((q[i] - 127.5) / 127.5); break;
      case IqFormat::kCs8: out[i] = static_cast<float>(static_cast<std::int8_t>(q[i]) / 127.0); break;
      case IqFormat::kCs16: {
        const auto v = static_cast<std::int16_t>(q[2 * i] | (q[2 * i + 1] << 8));
        out[i] = static_cast<float>(v / 32767.0);
        break;
      }
      case IqFormat::kCf32: {
        std::uint32_t u = 0;
        for (int b = 0; b < 4; ++b) u |= std::uint32_t{q[4 * i + static_cast<std::size_t>(b)]} << (8 * b);
        float v;
        std::memcpy(&v, &u, 4);
        out[i] = v;
        break;
      }
    }
  }
  return out;
}

// Frequency from the phase advance between consecutive samples inside the
// pulses. Samples whose averaging window overlaps a pulse edge have a shifted
// phase centroid, so `inside` (fraction of the peak magnitude) selects how
// strictly they are excluded.
double estimate_hz(const std::vector<float>& iq, const IqMessage& m, double fs, double inside = 0.9) {
  double sr = 0, si = 0;
  const auto a = static_cast<std::size_t>(m.first_sample);
  const auto b = static_cast<std::size_t>(m.last_sample);
  double peak = 0;
  for (std::size_t i = a; i <= b; ++i) {
    peak = std::max(peak, std::hypot(static_cast<double>(iq[2 * i]), static_cast<double>(iq[2 * i + 1])));
  }
  for (std::size_t i = a; i < b; ++i) {
    const double i0 = static_cast<double>(iq[2 * i]), q0 = static_cast<double>(iq[2 * i + 1]);
    const double i1 = static_cast<double>(iq[2 * i + 2]), q1 = static_cast<double>(iq[2 * i + 3]);
    if (std::hypot(i0, q0) < inside * peak || std::hypot(i1, q1) < inside * peak) continue;
    // x1 * conj(x0)
    sr += i1 * i0 + q1 * q0;
    si += q1 * i0 - i1 * q0;
  }
  return std::atan2(si, sr) * fs / (2 * adsb::pm::kPi);
}

double pm_power_db(double amplitude) { return adsb::pm::power_to_db(amplitude * amplitude); }

adsb::modes::Frame df17() {
  const auto cpr = adsb::modes::cpr_encode(40.5, -88.3, false, false);
  return adsb::modes::encode_airborne_position(0xABCDEF, 30000, cpr);
}

// ---------------------------------------------------------------------------
// Portable math
// ---------------------------------------------------------------------------

TEST(PortableMath, MatchesLibmClosely) {
  for (double x = -1000.0; x <= 1000.0; x += 0.37) {
    double s, c;
    adsb::pm::sincos(x, s, c);
    EXPECT_NEAR(s, std::sin(x), 2e-15) << x;
    EXPECT_NEAR(c, std::cos(x), 2e-15) << x;
  }
  for (double x : {1e5 + 0.1, 6e5, 9.9e5}) EXPECT_NEAR(adsb::pm::sin(x), std::sin(x), 1e-10) << x;
  for (double x = 1e-300; x < 1e300; x *= 7.3) EXPECT_NEAR(adsb::pm::log(x) / std::log(x), 1.0, 4e-16) << x;
  EXPECT_DOUBLE_EQ(adsb::pm::log(1.0), 0.0);
  for (double x = -700; x <= 700; x += 0.731) EXPECT_NEAR(adsb::pm::exp(x) / std::exp(x), 1.0, 4e-15) << x;
  for (double x = -50; x <= 50; x += 0.0137) EXPECT_NEAR(adsb::pm::atan(x), std::atan(x), 4e-16 * 4) << x;
  for (double y : {-3.0, -0.5, 0.0, 0.7, 2.0}) {
    for (double x : {-2.0, -0.1, 0.0, 0.3, 4.0}) EXPECT_NEAR(adsb::pm::atan2(y, x), std::atan2(y, x), 1e-15);
  }
  EXPECT_NEAR(adsb::pm::power_to_db(adsb::pm::db_to_power(-73.25)), -73.25, 1e-12);
  for (double x = -6; x <= 6; x += 0.0071) EXPECT_NEAR(adsb::pm::erf(x), std::erf(x), 1.5e-7) << x;
  EXPECT_NEAR(adsb::pm::erf(0.0), 0.0, 1.5e-7);
  EXPECT_EQ(adsb::pm::erf(-0.3), -adsb::pm::erf(0.3));
}

// ---------------------------------------------------------------------------
// Link budget and geometry
// ---------------------------------------------------------------------------

TEST(IqLink, FreeSpaceLossAndPower) {
  IqConfig cfg = clean_config();
  Site site{40.0, -88.0, 200.0, 10.0};
  Emitter e;
  e.lat = 40.0 + 100'000.0 / 111'000.0;  // about 100 km north
  e.lon = -88.0;
  e.alt_m = 210.0;                      // level with the antenna (no bending check here)
  e.power_dbm = 54.0;
  cfg.diffraction_db_per_km = 0.0;
  const LinkResult r = compute_link(site, e, cfg);
  const double expected_fspl = 20.0 * std::log10(4.0 * M_PI * r.range_m * kModeSCarrierHz / kC);
  EXPECT_NEAR(r.path_loss_db, expected_fspl, 1e-9);
  EXPECT_NEAR(expected_fspl, 133.2, 0.2);  // textbook value at 100 km, 1090 MHz
  EXPECT_NEAR(r.power_dbm, 54.0 - expected_fspl - cfg.cable_loss_db, 1e-9);
  EXPECT_EQ(r.n_paths, 1);
  EXPECT_NEAR(r.paths[0].amplitude, std::sqrt(std::pow(10.0, (r.power_dbm - cfg.full_scale_dbm) / 10.0)), 1e-12);
}

TEST(IqLink, DipoleGainFallsOffOverhead) {
  IqConfig cfg = clean_config();
  cfg.antenna = AntennaPattern::kDipole;
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter horizon, overhead;
  horizon.lat = 40.5;
  horizon.lon = -88.0;
  horizon.alt_m = 10.0 + 55'000.0 * 55'000.0 / (2.0 * 4.0 / 3.0 * 6'371'000.0);  // ~ zero elevation
  overhead.lat = 40.0001;
  overhead.lon = -88.0;
  overhead.alt_m = 10'000.0;
  const LinkResult h = compute_link(site, horizon, cfg);
  const LinkResult o = compute_link(site, overhead, cfg);
  EXPECT_NEAR(h.elevation_deg, 0.0, 0.3);
  EXPECT_NEAR(h.antenna_gain_db, 2.15, 0.05);
  EXPECT_GT(o.elevation_deg, 85.0);
  EXPECT_LT(o.antenna_gain_db, -15.0);
}

TEST(IqLink, AircraftMountShadowsTheOppositeHemisphere) {
  IqConfig cfg = clean_config();
  const Site site{40.0, -88.0, 0.0, 10.0};
  Emitter aircraft;
  aircraft.lat = 40.1;
  aircraft.lon = -88.0;
  aircraft.alt_m = 3'000.0;
  const auto omni = compute_link(site, aircraft, cfg);

  cfg.tx_shadow_db = 20.0;
  cfg.tx_antenna = TxAntenna::kBottom;
  const auto bottom = compute_link(site, aircraft, cfg);
  cfg.tx_antenna = TxAntenna::kTop;
  const auto top = compute_link(site, aircraft, cfg);
  EXPECT_NEAR(bottom.power_dbm - top.power_dbm, 20.0, 1e-9);
  EXPECT_NEAR(bottom.paths[0].amplitude / top.paths[0].amplitude, 10.0, 1e-9);
  EXPECT_NEAR(bottom.power_dbm - omni.power_dbm, bottom.tx_antenna_gain_db, 1e-9);
  EXPECT_LT(bottom.tx_antenna_gain_db, 0.0);
  EXPECT_GT(bottom.tx_antenna_gain_db, -1.0);
  EXPECT_EQ(top.range_m, omni.range_m);
  EXPECT_EQ(top.baseband_hz, omni.baseband_hz);

  cfg.tx_antenna = TxAntenna::kBottom;
  aircraft.lat = site.lat;
  EXPECT_LT(compute_link(site, aircraft, cfg).tx_antenna_gain_db, -40.0);
}

TEST(IqLink, AircraftMountUsesEachPathsDepartureAngle) {
  IqConfig cfg = clean_config();
  cfg.ground_reflection = 0.5;
  cfg.tx_shadow_db = 20.0;
  const Site site{40.0, -88.0, 0.0, 1'000.0};
  Emitter aircraft;
  aircraft.lat = 40.05;
  aircraft.lon = -88.0;
  aircraft.alt_m = 100.0;
  cfg.reflectors.push_back({40.05, -87.96, 700.0, 8.0});

  cfg.tx_antenna = TxAntenna::kTop;
  const auto top = compute_link(site, aircraft, cfg);
  cfg.tx_antenna = TxAntenna::kBottom;
  const auto bottom = compute_link(site, aircraft, cfg);
  ASSERT_EQ(top.n_paths, 3);
  ASSERT_EQ(bottom.n_paths, 3);
  // The receiver and the fixed reflector are both above the aircraft.
  // The departure towards the ground specular point is below it.
  EXPECT_NEAR(top.paths[0].amplitude / bottom.paths[0].amplitude, 10.0, 1e-9);
  EXPECT_NEAR(top.paths[1].amplitude / bottom.paths[1].amplitude, 0.1, 1e-9);
  EXPECT_NEAR(top.paths[2].amplitude / bottom.paths[2].amplitude, 10.0, 1e-9);
  for (int i = 0; i < top.n_paths; ++i) {
    EXPECT_EQ(top.paths[i].delay_s, bottom.paths[i].delay_s);
    EXPECT_EQ(top.paths[i].freq_hz, bottom.paths[i].freq_hz);
  }
}

TEST(IqTerrain, ReadsNorthFirstGridAndInterpolatesCellCentres) {
  std::istringstream input("NCOLS 2\nNROWS 2\nXLLCENTER -1\nYLLCENTER 0\nCELLSIZE 1\n"
                           "NODATA_VALUE -9999\n30 -9999\n10 20\n");
  std::string why;
  const auto grid = TerrainGrid::read(input, why);
  ASSERT_TRUE(grid) << why;
  EXPECT_EQ(grid->elevation_m(0.0, -1.0), 10.0);
  EXPECT_EQ(grid->elevation_m(0.0, -0.5), 15.0);
  EXPECT_EQ(grid->elevation_m(0.5, -1.0), 20.0);
  EXPECT_EQ(grid->elevation_m(1.0, -1.0), 30.0);
  EXPECT_FALSE(grid->elevation_m(0.5, -0.5));
  EXPECT_FALSE(grid->elevation_m(0.0, -1.6));
}

TEST(IqTerrain, RejectsMalformedGrids) {
  const std::string header = "ncols 2 nrows 2 xllcorner 0 yllcorner 0 cellsize 1 ";
  for (const char* data : {"0 1 2", "0 1 2 3 4", "0 1 invalid 3", "0 1 30000 3"}) {
    std::istringstream input(header + data);
    std::string why;
    EXPECT_FALSE(TerrainGrid::read(input, why)) << data;
    EXPECT_FALSE(why.empty());
  }
}

TEST(IqTerrain, RidgeAddsKnifeEdgeLossAndShadowsSmoothGroundBounce) {
  const Site site{0.0, 0.0, 0.0, 10.0};
  Emitter aircraft;
  aircraft.lat = 0.08;
  aircraft.alt_m = 500.0;
  IqConfig cfg = clean_config();
  cfg.ground_reflection = 0.5;
  cfg.reflectors = {{0.07, 0.0, 600.0, 8.0}};
  const auto reference = compute_link(site, aircraft, cfg);
  ASSERT_EQ(reference.n_paths, 3);
  const std::string header = "ncols 2 nrows 9 xllcorner -0.005 yllcorner -0.005 cellsize 0.01 ";
  std::istringstream flat(header + "0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0");
  std::string why;
  cfg.terrain = TerrainGrid::read(flat, why);
  ASSERT_TRUE(cfg.terrain) << why;
  const auto flat_link = compute_link(site, aircraft, cfg);
  EXPECT_EQ(flat_link.terrain_loss_db, 0.0);
  EXPECT_DOUBLE_EQ(flat_link.power_dbm, reference.power_dbm);
  ASSERT_EQ(flat_link.n_paths, reference.n_paths);
  EXPECT_DOUBLE_EQ(flat_link.paths[1].amplitude, reference.paths[1].amplitude);
  EXPECT_DOUBLE_EQ(flat_link.paths[2].amplitude, reference.paths[2].amplitude);

  std::istringstream ridge(header + "0 0 0 0 0 0 0 0 400 400 0 0 0 0 0 0 0 0");
  cfg.terrain = TerrainGrid::read(ridge, why);
  ASSERT_TRUE(cfg.terrain) << why;
  const auto blocked = compute_link(site, aircraft, cfg);
  const double d = reference.ground_distance_m;
  const double bulge = d * d / (8.0 * cfg.k_factor * 6'371'000.0);
  const double v = (400.0 - (500.0 + 10.0) / 2.0 + bulge) * std::sqrt(8.0 * cfg.center_hz / (kC * d));
  const double expected = 6.9 + 20.0 * std::log10(std::hypot(1.0, v - 0.1) + v - 0.1);
  ASSERT_TRUE(blocked.terrain_loss_db);
  EXPECT_NEAR(*blocked.terrain_loss_db, expected, 1e-6);
  EXPECT_NEAR(reference.power_dbm - blocked.power_dbm, expected, 1e-6);
  EXPECT_DOUBLE_EQ(blocked.range_m, reference.range_m);
  EXPECT_DOUBLE_EQ(blocked.baseband_hz, reference.baseband_hz);
  ASSERT_EQ(blocked.n_paths, 2);
  EXPECT_DOUBLE_EQ(blocked.paths[1].delay_s, reference.paths[2].delay_s);
  EXPECT_LT(blocked.paths[1].amplitude, reference.paths[2].amplitude);

  aircraft.lat = 0.09;
  EXPECT_FALSE(compute_link(site, aircraft, cfg).terrain_loss_db);
}

TEST(IqTerrain, IncompleteProfileUsesTheExistingPropagationModel) {
  IqConfig cfg = clean_config();
  const Site site{0.0, 0.0, 0.0, 10.0};
  Emitter aircraft;
  aircraft.lat = 0.02;
  aircraft.alt_m = 100.0;
  const auto reference = compute_link(site, aircraft, cfg);
  std::istringstream input("ncols 2 nrows 3 xllcenter 0 yllcenter 0 cellsize 0.01 "
                           "0 0 -9999 -9999 0 0");
  std::string why;
  cfg.terrain = TerrainGrid::read(input, why);
  ASSERT_TRUE(cfg.terrain) << why;
  const auto incomplete = compute_link(site, aircraft, cfg);
  EXPECT_FALSE(incomplete.terrain_loss_db);
  EXPECT_DOUBLE_EQ(incomplete.power_dbm, reference.power_dbm);
}

TEST(IqTerrain, LocalProfileDoesNotTakeTheLongWayAroundTheAntimeridian) {
  IqConfig cfg = clean_config();
  const Site site{0.0, -179.0, 0.0, 10.0};
  Emitter aircraft;
  aircraft.lon = 179.0;
  aircraft.alt_m = 500.0;
  const auto reference = compute_link(site, aircraft, cfg);
  std::istringstream input("ncols 4 nrows 2 xllcorner -180 yllcorner -90 cellsize 90 "
                           "0 400 400 0 0 400 400 0");
  std::string why;
  cfg.terrain = TerrainGrid::read(input, why);
  ASSERT_TRUE(cfg.terrain) << why;
  const auto link = compute_link(site, aircraft, cfg);
  EXPECT_FALSE(link.terrain_loss_db);
  EXPECT_DOUBLE_EQ(link.power_dbm, reference.power_dbm);
}

TEST(IqLink, DopplerSignAndSize) {
  IqConfig cfg = clean_config();
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter e;
  e.lat = 41.0;  // 111 km north, flying south (towards the receiver) at 250 m/s
  e.lon = -88.0;
  e.alt_m = 3000.0;
  e.vel_north_mps = -250.0;
  const LinkResult r = compute_link(site, e, cfg);
  EXPECT_LT(r.range_rate_mps, -245.0);
  EXPECT_GT(r.range_rate_mps, -250.0);
  EXPECT_NEAR(r.doppler_hz, -kModeSCarrierHz * r.range_rate_mps / kC, 1e-9);
  EXPECT_NEAR(r.doppler_hz, 909.0, 10.0);  // approaching: higher frequency
  EXPECT_NEAR(r.baseband_hz, r.doppler_hz, 1e-6);

  e.vel_north_mps = 250.0;  // receding
  EXPECT_LT(compute_link(site, e, cfg).doppler_hz, -890.0);
  cfg.doppler = false;
  EXPECT_EQ(compute_link(site, e, cfg).doppler_hz, 0.0);
}

TEST(IqLink, ReceiverLoErrorShiftsTheBaseband) {
  IqConfig cfg = clean_config();
  cfg.rx_ppm = 2.0;
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter e;
  e.lat = 40.5;
  e.lon = -88.0;
  e.alt_m = 9000.0;
  e.carrier_offset_hz = 50'000.0;
  const LinkResult r = compute_link(site, e, cfg);
  EXPECT_NEAR(r.baseband_hz, 50'000.0 - 2.0 * 1090.0, 1e-3);
}

TEST(IqLink, RadioHorizonAddsDiffractionLoss) {
  IqConfig cfg = clean_config();
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter low;
  low.lat = 40.0 + 200'000.0 / 111'000.0;  // 200 km
  low.lon = -88.0;
  low.alt_m = 300.0;                       // 1,000 ft: horizon about 84 km
  const LinkResult r = compute_link(site, low, cfg);
  const double re = 4.0 / 3.0 * 6'371'000.0;
  EXPECT_NEAR(r.horizon_m, std::sqrt(2 * re * 300.0) + std::sqrt(2 * re * 10.0), 1.0);
  const double fspl = 20.0 * std::log10(4.0 * M_PI * r.range_m * kModeSCarrierHz / kC);
  const double beyond_km = (r.ground_distance_m - r.horizon_m) / 1000.0;
  EXPECT_GT(beyond_km, 100.0);
  EXPECT_NEAR(r.path_loss_db - fspl, beyond_km * cfg.diffraction_db_per_km, 1e-6);
  EXPECT_LT(r.elevation_deg, 0.0);  // below the geometric horizon

  // Ducting (large k) moves the horizon out.
  cfg.k_factor = 4.0;
  EXPECT_GT(compute_link(site, low, cfg).horizon_m, 2.0 * r.horizon_m * 0.8);
}

// Brute force: the reflection point on a circle of radius re that minimizes
// the path from the receiver (height hr) to the transmitter (height ht, at
// ground distance d), minus the direct path. Independent of the code's
// fixed-point iteration.
double brute_force_bounce(double hr, double ht, double d, double re, double* d1_out = nullptr) {
  const double theta = d / re;
  auto pt = [&](double ang, double h) { return std::pair<double, double>{(re + h) * std::sin(ang), (re + h) * std::cos(ang)}; };
  auto dist = [](std::pair<double, double> a, std::pair<double, double> b) {
    return std::hypot(a.first - b.first, a.second - b.second);
  };
  const auto r = pt(0, hr), t = pt(theta, ht);
  auto len = [&](double phi) { return dist(r, pt(phi, 0)) + dist(pt(phi, 0), t); };
  double lo = 0, hi = theta;
  for (int i = 0; i < 300; ++i) {
    const double m1 = lo + (hi - lo) / 3, m2 = hi - (hi - lo) / 3;
    if (len(m1) < len(m2)) hi = m2; else lo = m1;
  }
  if (d1_out) *d1_out = re * (lo + hi) / 2;
  return len((lo + hi) / 2) - dist(r, t);
}

TEST(IqLink, TwoRayGroundBounceOverTheEffectiveEarth) {
  IqConfig cfg = clean_config();
  cfg.ground_reflection = 0.5;
  cfg.rx_ppm = 3.0;
  const double re = 4.0 / 3.0 * 6'371'000.0;
  Site site{40.0, -88.0, 0.0, 10.0};
  for (double dist_km : {10.0, 100.0, 200.0}) {
    Emitter e;
    e.lat = 40.0 + dist_km * 1000.0 / 111'000.0;
    e.lon = -88.0;
    e.alt_m = 10'000.0;
    const LinkResult r = compute_link(site, e, cfg);
    ASSERT_EQ(r.n_paths, 2) << dist_km;
    const double want = brute_force_bounce(10.0, 10'000.0, r.ground_distance_m, re);
    EXPECT_NEAR(r.paths[1].delay_s * kC / want, 1.0, 0.01) << dist_km << " km: " << want;
    // Weaker than |Gamma| times the direct path: divergence off a convex Earth.
    const double ratio = r.paths[1].amplitude / r.paths[0].amplitude;
    EXPECT_LE(ratio, 0.5);
    EXPECT_GT(ratio, 0.5 * (dist_km < 50 ? 0.99 : 0.3));
    // Carrier phase of a copy delayed by tau, mixed by the LO: pi - 2 pi f_lo tau.
    const double f_lo = kModeSCarrierHz * (1 + 3e-6);
    const double cyc = r.paths[1].delay_s * f_lo;
    EXPECT_NEAR(r.paths[1].phase_rad, M_PI - 2 * M_PI * (cyc - std::floor(cyc)), 1e-6);
  }
  // 200 km, 10 km, 10 m: about 0.765 m (a flat-ground model says ~1 m).
  Emitter far;
  far.lat = 40.0 + 200.0 / 111.0;
  far.lon = -88.0;
  far.alt_m = 10'000.0;
  EXPECT_NEAR(compute_link(site, far, cfg).paths[1].delay_s * kC, 0.765, 0.02);
}

TEST(IqLink, GroundBounceDopplerFollowsTheReflectedPathLength) {
  IqConfig cfg = clean_config();
  cfg.ground_reflection = 0.5;
  cfg.ground_bounce_doppler = true;
  cfg.rx_ppm = 12.0;
  const Site site{0.005, 0.0, 0.0, 1'000.0};
  Emitter aircraft;
  aircraft.lon = 0.01;
  aircraft.alt_m = 500.0;
  aircraft.carrier_offset_hz = 130'000.0;
  constexpr double dt = 0.04;
  constexpr double equatorial = 6'378'137.0;
  constexpr double f = 1.0 / 298.257223563;
  constexpr double meridional = equatorial * (1.0 - f) * (1.0 - f);
  const double tx_hz = cfg.center_hz + aircraft.carrier_offset_hz;
  const double lo_hz = cfg.center_hz * (1.0 + cfg.rx_ppm * 1e-6);
  auto length_at = [&](double t) {
    Emitter shifted = aircraft;
    shifted.lon += t * aircraft.vel_east_mps / (equatorial + aircraft.alt_m) * 180.0 / M_PI;
    shifted.lat += t * aircraft.vel_north_mps / (meridional + aircraft.alt_m) * 180.0 / M_PI;
    shifted.alt_m += t * aircraft.vel_up_mps;
    const auto link = compute_link(site, shifted, cfg);
    EXPECT_TRUE(link.has_ground_reflection);
    return link.range_m + link.paths[1].delay_s * kC;
  };
  // A climbing aircraft approaches the high receiver but moves away
  // from its specular ground point. Check the derivative of the actual
  // simulated path, then repeat with horizontal and vertical motion mixed.
  aircraft.vel_up_mps = 30.0;
  const auto climb = compute_link(site, aircraft, cfg);
  ASSERT_TRUE(climb.has_ground_reflection);
  EXPECT_GT(climb.doppler_hz, 30.0);
  EXPECT_LT(climb.paths[1].freq_hz - (tx_hz - lo_hz), -30.0);
  for (double east : {0.0, -180.0, 180.0}) {
    aircraft.vel_east_mps = east;
    aircraft.vel_north_mps = east / 2.0;
    const auto link = compute_link(site, aircraft, cfg);
    // Cancel the leading finite-difference error without subtracting
    // metre-scale distances at unnecessarily small time steps.
    const double coarse_rate = (length_at(dt) - length_at(-dt)) / (2 * dt);
    const double fine_rate = (length_at(dt / 2) - length_at(-dt / 2)) / dt;
    const double measured_rate = (4 * fine_rate - coarse_rate) / 3;
    EXPECT_NEAR(link.paths[1].freq_hz, tx_hz * (1.0 - measured_rate / kC) - lo_hz, 1e-4);
  }
  cfg.ground_bounce_doppler = false;
  const auto legacy = compute_link(site, aircraft, cfg);
  EXPECT_EQ(legacy.paths[1].freq_hz, legacy.paths[0].freq_hz);
  cfg.ground_bounce_doppler = true;
  cfg.doppler = false;
  const auto disabled = compute_link(site, aircraft, cfg);
  EXPECT_EQ(disabled.paths[0].freq_hz, tx_hz - lo_hz);
  EXPECT_EQ(disabled.paths[1].freq_hz, tx_hz - lo_hz);
}

TEST(IqLink, GroundBounceSpreadsOffTheConvexEarth) {
  // A 1,500 m antenna (a mountain top) and an aircraft 250 km out: the
  // reflection point is far from both, and the divergence factor matters.
  IqConfig cfg = clean_config();
  cfg.ground_reflection = 0.5;
  cfg.antenna_height_m = 1500.0;
  const double re = 4.0 / 3.0 * 6'371'000.0;
  Site site{40.0, -88.0, 0.0, 1500.0};
  Emitter e;
  e.lat = 40.0 + 250.0 / 111.0;
  e.lon = -88.0;
  e.alt_m = 3000.0;
  const LinkResult r = compute_link(site, e, cfg);
  ASSERT_EQ(r.n_paths, 2);
  double d1 = 0;
  brute_force_bounce(1500.0, 3000.0, r.ground_distance_m, re, &d1);
  const double d2 = r.ground_distance_m - d1;
  const double hr = 1500.0 - d1 * d1 / (2 * re), ht = 3000.0 - d2 * d2 / (2 * re);
  const double divergence = 1.0 / std::sqrt(1.0 + 2.0 * d1 * d2 / (re * (hr + ht)));
  EXPECT_LT(divergence, 0.7);
  EXPECT_NEAR(r.paths[1].amplitude / r.paths[0].amplitude, 0.5 * divergence, 0.005);
}

TEST(IqLink, NoGroundBounceBeyondTheHorizon) {
  IqConfig cfg = clean_config();
  cfg.ground_reflection = 0.5;
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter low;
  low.lat = 40.0 + 200'000.0 / 111'000.0;
  low.lon = -88.0;
  low.alt_m = 300.0;
  const LinkResult r = compute_link(site, low, cfg);
  EXPECT_GT(r.ground_distance_m, r.horizon_m);
  EXPECT_EQ(r.n_paths, 1);
}

TEST(IqLink, FixedReflectorAddsADelayedEcho) {
  IqConfig cfg = clean_config();
  cfg.reflectors.push_back({40.0, -88.0 + 3000.0 / 85'000.0, 50.0, 6.0});  // ~3 km east
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter e;
  e.lat = 40.5;
  e.lon = -88.0;
  e.alt_m = 9000.0;
  const LinkResult r = compute_link(site, e, cfg);
  ASSERT_EQ(r.n_paths, 2);
  // Echo delay is the extra path length: a few microseconds here.
  EXPECT_GT(r.paths[1].delay_s, 1e-6);
  EXPECT_LT(r.paths[1].delay_s, 20e-6);
  EXPECT_LT(r.paths[1].amplitude, r.paths[0].amplitude);
}

TEST(IqLink, EchoHasTheDopplerOfItsOwnPath) {
  // Receiver at 40 N; aircraft at 40.5 N flying north at 250 m/s, towards a
  // reflector at 41.5 N: the direct path recedes, the echo's first leg closes.
  IqConfig cfg = clean_config();
  cfg.diffraction_db_per_km = 0.0;
  cfg.reflectors.push_back({41.5, -88.0, 3000.0, 6.0});
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter e;
  e.lat = 40.5;
  e.lon = -88.0;
  e.alt_m = 3000.0;
  e.vel_north_mps = 250.0;
  const LinkResult r = compute_link(site, e, cfg);
  ASSERT_EQ(r.n_paths, 2);
  EXPECT_NEAR(r.paths[0].freq_hz, -909.0, 15.0);
  EXPECT_NEAR(r.paths[1].freq_hz, 909.0, 15.0);
}

TEST(IqLink, EchoFromBeyondTheReflectorsHorizonIsAttenuated) {
  IqConfig cfg = clean_config();
  Site site{40.0, -88.0, 0.0, 10.0};
  Emitter e;  // 300 m up, 300 km from a 20 m reflector next to the receiver
  e.lat = 40.0 + 300.0 / 111.0;
  e.lon = -88.0;
  e.alt_m = 300.0;
  cfg.reflectors.push_back({40.0, -88.0 + 1.0 / 85.0, 20.0, 6.0});
  const double with = compute_link(site, e, cfg).paths[1].amplitude;
  cfg.diffraction_db_per_km = 0.0;
  const double without = compute_link(site, e, cfg).paths[1].amplitude;
  EXPECT_LT(20 * std::log10(with / without), -100.0);
}

TEST(IqLink, ConfigValidation) {
  std::string why;
  EXPECT_TRUE(validate_iq_config(IqConfig{}, &why)) << why;
  auto bad = [&](auto mutate) {
    IqConfig c;
    mutate(c);
    return !validate_iq_config(c, &why) && !why.empty();
  };
  EXPECT_TRUE(bad([](IqConfig& c) { c.full_scale_dbm = -5000; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.noise_figure_db = 1e300; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.tail_s = 1e14; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.sample_rate_hz = std::nan(""); }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.sample_clock_drift_ppm_per_s = 26; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.tx_power_max_dbm = c.tx_power_min_dbm - 1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.tx_shadow_db = -1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.reflectors.push_back({40, -88, 100, -3}); }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.reflectors.assign(7, Reflector{}); }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.oversample = 0; }));
}

// ---------------------------------------------------------------------------
// Waveform
// ---------------------------------------------------------------------------

class IqWaveform : public ::testing::TestWithParam<double> {};

TEST_P(IqWaveform, CarriesTheBitsInEveryFormat) {
  const double fs = GetParam();
  const SynthConfig syn = one_message_synth();
  const auto f = df17();
  const SynthOutput traffic = traffic_of({transmission(syn, f, 0.5, 30000)});
  IqConfig cfg = clean_config(fs);
  cfg.tx_offset_sd_hz = 300e3;  // a large carrier offset must not matter to magnitude slicing
  const IqPlan plan = plan_iq(syn, traffic, cfg);
  ASSERT_EQ(plan.messages.size(), 1u);
  const IqMessage& m = plan.messages[0];
  const auto iq = render_all(plan, cfg);
  EXPECT_EQ(slice(iq, m.sample_pos, fs, m.len), std::vector<std::uint8_t>(f.bytes, f.bytes + f.len));

  for (IqFormat fmt : {IqFormat::kCu8, IqFormat::kCs8, IqFormat::kCs16, IqFormat::kCf32}) {
    std::vector<std::uint8_t> q(plan.total_samples * iq_bytes_per_sample(fmt));
    EXPECT_EQ(quantize_iq(iq.data(), plan.total_samples, fmt, q.data()), 0u);
    const auto back = dequantize(q, fmt, plan.total_samples);
    EXPECT_EQ(slice(back, m.sample_pos, fs, m.len), std::vector<std::uint8_t>(f.bytes, f.bytes + f.len))
        << iq_format_name(fmt);
  }
}

INSTANTIATE_TEST_SUITE_P(Rates, IqWaveform, ::testing::Values(2.0e6, 2.4e6, 8.0e6, 12.0e6));

TEST(IqWaveform, PulseTimingAndAmplitude) {
  const double fs = 12e6;
  const SynthConfig syn = one_message_synth();
  const SynthOutput traffic = traffic_of({transmission(syn, df17(), 0.5, 30000)});
  const IqConfig cfg = clean_config(fs);
  const IqPlan plan = plan_iq(syn, traffic, cfg);
  const IqMessage& m = plan.messages[0];
  const auto iq = render_all(plan, cfg);
  const double a = m.link.paths[0].amplitude;
  // Preamble pulses at 0, 1, 3.5, 4.5 us; silence at 2, 3, 5.5-7.5 us.
  for (double t : {0.25, 1.25, 3.75, 4.75}) EXPECT_NEAR(mag(iq, m.sample_pos + t * 1e-6 * fs), a, a * 1e-3) << t;
  for (double t : {0.75, 2.0, 3.0, 5.5, 6.5, 7.5}) EXPECT_LT(mag(iq, m.sample_pos + t * 1e-6 * fs), a * 1e-6) << t;
  // Before and after the message: nothing.
  EXPECT_EQ(mag(iq, m.sample_pos - 5), 0.0);
  EXPECT_LT(mag(iq, m.sample_pos + 121e-6 * fs), a * 1e-6);
  // Arrival = transmit time + range / c.
  const double t_tx = 0.0002;
  EXPECT_NEAR(m.arrival_s, t_tx + m.link.range_m / kC, 1e-12);
  EXPECT_NEAR(m.sample_pos, m.arrival_s * fs, 1e-6);
}

TEST(IqWaveform, SamplingClockDriftMovesWaveformAndTruthTogether) {
  SynthConfig syn = one_message_synth();
  syn.duration_s = 0.21;
  const auto frame = df17();
  const SynthOutput traffic = traffic_of({transmission(syn, frame, 0.5, 30000, 0.2)});
  for (double drift : {-25.0, 25.0}) {
    IqConfig cfg = clean_config(8e6);
    cfg.rx_ppm = 20.0;
    cfg.sample_clock_drift_ppm_per_s = drift;
    const IqPlan plan = plan_iq(syn, traffic, cfg);
    ASSERT_EQ(plan.messages.size(), 1u);
    const auto to_index = [&](double seconds) {
      return cfg.sample_rate_hz * seconds * (1.0 + (cfg.rx_ppm + 0.5 * drift * seconds) * 1e-6);
    };
    const IqMessage& m = plan.messages[0];
    EXPECT_EQ(plan.total_samples, static_cast<std::uint64_t>(std::ceil(to_index(syn.duration_s))));
    EXPECT_NEAR(m.sample_pos, to_index(m.arrival_s), 1e-8);
    EXPECT_GT(std::abs(m.sample_pos - m.arrival_s * cfg.sample_rate_hz * (1.0 + cfg.rx_ppm * 1e-6)), 3.0);
    const std::string meta = sigmf_meta(syn, cfg, plan);
    EXPECT_NE(meta.find("\"sample_clock_drift_ppm_per_s\": " + std::to_string(static_cast<int>(drift))), std::string::npos);
    EXPECT_NE(meta.find("\"adsb:arrival_s\": "), std::string::npos);
    const auto iq = render_all(plan, cfg);
    const double amp = m.link.paths[0].amplitude;
    EXPECT_NEAR(mag(iq, to_index(m.arrival_s + 0.25e-6)), amp, amp * 0.01);
    EXPECT_LT(mag(iq, to_index(m.arrival_s + 0.75e-6)), amp * 1e-4);
    const double local_rate = cfg.sample_rate_hz * (1.0 + (cfg.rx_ppm + drift * m.arrival_s) * 1e-6);
    EXPECT_EQ(slice(iq, m.sample_pos, local_rate, m.len), std::vector<std::uint8_t>(frame.bytes, frame.bytes + frame.len));
  }
}

TEST(IqWaveform, CarrierFrequencyIsWhatTheTruthSays) {
  for (double ppm : {0.0, 25.0}) {
    for (double fs : {12e6, 2.4e6}) {
      const SynthConfig syn = one_message_synth();
      Transmission tr = transmission(syn, df17(), 0.7, 35000);
      tr.ground_speed_kt = 480;  // towards the receiver: Doppler about +800 Hz
      tr.track_deg = 180;
      const SynthOutput traffic = traffic_of({tr});
      IqConfig cfg = clean_config(fs);
      cfg.tx_offset_sd_hz = 200e3;
      cfg.rx_ppm = ppm;
      const IqPlan plan = plan_iq(syn, traffic, cfg);
      ASSERT_EQ(plan.messages.size(), 1u);
      const IqMessage& m = plan.messages[0];
      EXPECT_GT(m.link.doppler_hz, 700.0);
      EXPECT_NEAR(m.observed_hz, (m.tx_offset_hz + m.link.doppler_hz - ppm * 1090.0) / (1 + ppm * 1e-6), 1e-6);
      EXPECT_NEAR(m.sample_pos, m.arrival_s * fs * (1 + ppm * 1e-6), 1e-6);
      const auto iq = render_all(plan, cfg);
      if (fs > 10e6) {
        // Only samples entirely inside a pulse: the phase advance is exact.
        EXPECT_NEAR(estimate_hz(iq, m, fs, 0.9999), m.observed_hz, 0.01) << "ppm " << ppm;
      } else {
        // At 2.4 MS/s every pulse touches an edge; the naive estimate is
        // biased by a few percent of the offset (a real estimator fits the
        // pulse shape).
        EXPECT_NEAR(estimate_hz(iq, m, fs), m.observed_hz, 0.03 * std::fabs(m.observed_hz) + 50) << "ppm " << ppm;
      }
    }
  }
}

TEST(IqWaveform, NoiseHasTheConfiguredPower) {
  SynthConfig syn;
  syn.duration_s = 0.2;
  const SynthOutput traffic = traffic_of({});
  IqConfig cfg;
  cfg.noise = true;
  const IqPlan plan = plan_iq(syn, traffic, cfg);
  EXPECT_NEAR(plan.noise_dbm, -174.0 + 10 * std::log10(2.4e6) + 5.0, 1e-9);
  const auto iq = render_all(plan, cfg);
  double sum[2] = {}, sq[2] = {};
  for (std::size_t i = 0; i < plan.total_samples; ++i) {
    for (int c = 0; c < 2; ++c) {
      const double v = static_cast<double>(iq[2 * i + static_cast<std::size_t>(c)]);
      sum[c] += v;
      sq[c] += v * v;
    }
  }
  const double n = static_cast<double>(plan.total_samples);
  for (int c = 0; c < 2; ++c) {
    EXPECT_NEAR(sum[c] / n, 0.0, plan.noise_sigma * 0.01);
    EXPECT_NEAR(std::sqrt(sq[c] / n) / plan.noise_sigma, 1.0, 0.01);
  }
}

TEST(IqWaveform, DcOffsetAndImbalance) {
  const SynthConfig syn = one_message_synth();
  const SynthOutput traffic = traffic_of({transmission(syn, df17(), 0.5, 30000)});
  IqConfig cfg = clean_config();
  cfg.tx_offset_sd_hz = 150e3;  // the carrier rotates, so I and Q both vary
  const IqPlan plan = plan_iq(syn, traffic, cfg);
  const auto ideal = render_all(plan, cfg);
  cfg.dc_i = 0.01;
  cfg.dc_q = -0.02;
  cfg.iq_gain_imbalance = 0.1;
  cfg.iq_phase_deg = 5.0;
  const auto bent = render_all(plan, cfg);
  const double s5 = std::sin(5.0 * M_PI / 180), c5 = std::cos(5.0 * M_PI / 180);
  double energy = 0;
  for (std::size_t i = 0; i < plan.total_samples; ++i) {
    const double ii = static_cast<double>(ideal[2 * i]), qq = static_cast<double>(ideal[2 * i + 1]);
    energy += ii * ii;
    ASSERT_NEAR(static_cast<double>(bent[2 * i]), ii + 0.01, 1e-6) << i;
    ASSERT_NEAR(static_cast<double>(bent[2 * i + 1]), 1.1 * (qq * c5 + ii * s5) - 0.02, 1e-6) << i;
  }
  EXPECT_GT(energy, 1e-3);  // there was a signal to distort
}

TEST(IqWaveform, CollisionsAreFlaggedAndAdd) {
  const SynthConfig syn = one_message_synth();
  Transmission a = transmission(syn, df17(), 0.5, 30000, 0.0002);
  Transmission b = transmission(syn, df17(), 0.55, 20000, 0.0002 + 30e-6);  // another aircraft, overlapping
  b.icao = 0x123456;
  Transmission c = transmission(syn, df17(), 0.5, 30000, 0.0012);  // alone
  c.icao = 0x654321;
  IqConfig cfg = clean_config();
  cfg.tx_offset_sd_hz = 50e3;
  const IqPlan plan = plan_iq(syn, traffic_of({a, b, c}), cfg);
  ASSERT_EQ(plan.messages.size(), 3u);
  EXPECT_TRUE(plan.messages[0].collided);
  EXPECT_TRUE(plan.messages[1].collided);
  EXPECT_FALSE(plan.messages[2].collided);
  EXPECT_EQ(plan.stats.collided, 2u);
  const double diff = plan.messages[1].snr_db - plan.messages[0].snr_db;
  EXPECT_GT(std::fabs(diff), 0.1);
  EXPECT_NEAR(plan.messages[0].interferer_db, diff, 1e-9);
  EXPECT_NEAR(plan.messages[1].interferer_db, -diff, 1e-9);
  EXPECT_EQ(plan.messages[2].interferer_db, -999.0);
  // Overlapping replies add: the scene is the sum of each message alone.
  SynthConfig longer = syn;
  const auto both = render_all(plan, cfg);
  const auto only_a = render_all(plan_iq(longer, traffic_of({a}), cfg), cfg);
  const auto only_b = render_all(plan_iq(longer, traffic_of({b}), cfg), cfg);
  const auto only_c = render_all(plan_iq(longer, traffic_of({c}), cfg), cfg);
  ASSERT_EQ(only_a.size(), both.size());
  ASSERT_EQ(only_b.size(), both.size());
  ASSERT_EQ(only_c.size(), both.size());
  for (std::size_t i = 0; i < both.size(); ++i) {
    ASSERT_NEAR(static_cast<double>(both[i]),
                static_cast<double>(only_a[i]) + static_cast<double>(only_b[i]) + static_cast<double>(only_c[i]), 1e-6);
  }
}

TEST(IqWaveform, SpansThatJustTouchCollide) {
  // Move b until its span starts exactly where a's ends: still a collision.
  const SynthConfig syn = one_message_synth();
  IqConfig cfg = clean_config(2e6);
  const Transmission a = transmission(syn, df17(), 0.5, 30000, 0.0002);
  bool found = false;
  for (int step = 0; step < 4000 && !found; ++step) {
    Transmission b = transmission(syn, df17(), 0.5, 30000, 0.0002 + 100e-6 + step * 50e-9);
    b.icao = 0x123456;
    const IqPlan plan = plan_iq(syn, traffic_of({a, b}), cfg);
    ASSERT_EQ(plan.messages.size(), 2u);
    if (plan.messages[1].first_sample == plan.messages[0].last_sample) {
      found = true;
      EXPECT_TRUE(plan.messages[0].collided);
      EXPECT_TRUE(plan.messages[1].collided);
    }
  }
  EXPECT_TRUE(found);
}

TEST(IqWaveform, MessagesAcrossAChunkBoundaryAreIntact) {
  // The same stationary message twice, an exact number of samples apart:
  // once inside a chunk, once straddling the boundary at kIqChunkSamples.
  const double fs = 2e6;  // 500 ns per sample: whole-sample shifts are whole ns
  SynthConfig syn;
  syn.duration_s = 0.05;
  IqConfig cfg = clean_config(fs);
  const Transmission a = transmission(syn, df17(), 0.5, 30000, 0.002);
  const IqPlan solo = plan_iq(syn, traffic_of({a}), cfg);
  const std::int64_t mid = (solo.messages[0].first_sample + solo.messages[0].last_sample) / 2;
  const std::int64_t shift = static_cast<std::int64_t>(kIqChunkSamples) - mid;
  // Same aircraft (same transmitter power), later transmission.
  const Transmission b = transmission(syn, df17(), 0.5, 30000, 0.002 + static_cast<double>(shift) / fs);
  const IqPlan plan = plan_iq(syn, traffic_of({a, b}), cfg);
  ASSERT_EQ(plan.messages.size(), 2u);
  const IqMessage& ma = plan.messages[0];
  const IqMessage& mb = plan.messages[1];
  ASSERT_LT(mb.first_sample, static_cast<std::int64_t>(kIqChunkSamples));
  ASSERT_GT(mb.last_sample, static_cast<std::int64_t>(kIqChunkSamples));
  ASSERT_EQ(mb.first_sample - ma.first_sample, shift);
  const auto iq = render_all(plan, cfg);
  auto m = [&](std::int64_t i) {
    const auto k = static_cast<std::size_t>(i);
    return std::hypot(static_cast<double>(iq[2 * k]), static_cast<double>(iq[2 * k + 1]));
  };
  double peak = 0;
  for (std::int64_t i = ma.first_sample; i <= ma.last_sample; ++i) {
    peak = std::max(peak, m(i));
    ASSERT_NEAR(m(i + shift), m(i), 1e-6) << i;
  }
  EXPECT_GT(peak, 0.01);
}

TEST(IqWaveform, EveryChunkHasItsOwnNoise) {
  SynthConfig syn;
  syn.duration_s = 0.1;
  IqConfig cfg;
  const IqPlan plan = plan_iq(syn, traffic_of({}), cfg);
  const auto iq = render_all(plan, cfg);
  double dotp = 0, n0 = 0, n1 = 0;
  for (std::size_t i = 0; i < 2 * kIqChunkSamples; ++i) {
    const double x = static_cast<double>(iq[i]), y = static_cast<double>(iq[i + 2 * kIqChunkSamples]);
    dotp += x * y;
    n0 += x * x;
    n1 += y * y;
  }
  EXPECT_LT(std::fabs(dotp) / std::sqrt(n0 * n1), 0.02);
}

TEST(IqWaveform, TheRecordingHoldsEveryMessage) {
  // A far aircraft transmitting at the very end: propagation (~1 ms) pushes
  // the reply past the nominal duration; the recording is extended for it.
  SynthConfig syn;
  syn.duration_s = 0.01;
  IqConfig cfg = clean_config();
  const Transmission t = transmission(syn, df17(), 2.3, 40000, 0.0099);
  const IqPlan plan = plan_iq(syn, traffic_of({t}), cfg);
  ASSERT_EQ(plan.messages.size(), 1u);
  EXPECT_GT(plan.messages[0].arrival_s, syn.duration_s);
  EXPECT_LT(static_cast<std::uint64_t>(plan.messages[0].last_sample), plan.total_samples);
}

TEST(IqWaveform, BeyondTheHorizonIsCounted) {
  const SynthConfig syn = one_message_synth();
  IqConfig cfg = clean_config();
  cfg.min_snr_db = -100;
  const IqPlan plan = plan_iq(syn, traffic_of({transmission(syn, df17(), 2.0, 1000)}), cfg);
  EXPECT_EQ(plan.stats.beyond_horizon, 1u);
}

TEST(IqWaveform, WeakMessagesAreSkipped) {
  const SynthConfig syn = one_message_synth();
  IqConfig cfg;
  cfg.min_snr_db = 200.0;
  const IqPlan plan = plan_iq(syn, traffic_of({transmission(syn, df17(), 0.5, 30000)}), cfg);
  EXPECT_TRUE(plan.messages.empty());
  EXPECT_EQ(plan.stats.too_weak, 1u);
}

// ---------------------------------------------------------------------------
// ADC and output
// ---------------------------------------------------------------------------

TEST(IqQuantize, FormatsAndClipping) {
  const float in[] = {0.0f, 0.0f, 1.0f, -1.0f, 1.5f, -0.25f, 0.5f, -2.0f};
  std::uint8_t q[8 * 4];
  EXPECT_EQ(quantize_iq(in, 4, IqFormat::kCu8, q), 2u);
  const std::uint8_t cu8[] = {128, 128, 255, 0, 255, 96, 191, 0};
  EXPECT_EQ(std::vector<std::uint8_t>(q, q + 8), std::vector<std::uint8_t>(cu8, cu8 + 8));
  EXPECT_EQ(quantize_iq(in, 4, IqFormat::kCs8, q), 2u);
  EXPECT_EQ(static_cast<std::int8_t>(q[2]), 127);
  EXPECT_EQ(static_cast<std::int8_t>(q[3]), -127);
  EXPECT_EQ(static_cast<std::int8_t>(q[7]), -128);
  EXPECT_EQ(quantize_iq(in, 4, IqFormat::kCs16, q), 2u);
  EXPECT_EQ(q[4], 0xFF);  // 32767 little-endian
  EXPECT_EQ(q[5], 0x7F);
  EXPECT_EQ(quantize_iq(in, 4, IqFormat::kCf32, q), 2u);
  float v;
  std::memcpy(&v, q + 16, 4);  // little-endian hosts only, as everywhere we build
  EXPECT_EQ(v, 1.5f);
  EXPECT_EQ(parse_iq_format("cu8"), IqFormat::kCu8);
  EXPECT_EQ(parse_iq_format("sc16"), IqFormat::kCs16);
  EXPECT_FALSE(parse_iq_format("cu16"));
  EXPECT_STREQ(sigmf_datatype(IqFormat::kCs16), "ci16_le");
}

// ---------------------------------------------------------------------------
// Whole scenarios
// ---------------------------------------------------------------------------

SynthConfig scenario_synth() {
  SynthConfig s;
  s.aircraft = 40;
  s.duration_s = 0.5;
  s.seed = 421;
  s.keep_transmissions = true;
  return s;
}

TEST(IqScenario, KeepingTransmissionsChangesNothingElse) {
  SynthConfig s = scenario_synth();
  s.keep_transmissions = false;
  const SynthOutput a = generate(s);
  s.keep_transmissions = true;
  const SynthOutput b = generate(s);
  ASSERT_EQ(a.records.size(), b.records.size());
  for (std::size_t i = 0; i < a.records.size(); ++i) {
    const auto& x = a.records[i];
    const auto& y = b.records[i];
    ASSERT_EQ(x.rx_ns, y.rx_ns);
    ASSERT_EQ(x.radio_ts, y.radio_ts);
    ASSERT_EQ(x.line, y.line);
    ASSERT_EQ(x.len, y.len);
    ASSERT_EQ(0, std::memcmp(x.payload, y.payload, x.len));
  }
  EXPECT_TRUE(a.transmissions.empty());
  EXPECT_EQ(b.transmissions.size(), b.stats.transmitted);
  for (std::size_t i = 1; i < b.transmissions.size(); ++i) {
    EXPECT_LE(b.transmissions[i - 1].tx_ns, b.transmissions[i].tx_ns);
  }
}

TEST(IqScenario, ChunksAreIndependentOfRenderOrder) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  IqConfig cfg;
  cfg.ground_reflection = 0.4;
  const IqPlan plan = plan_iq(s, traffic, cfg);
  ASSERT_GT(plan.messages.size(), 100u);
  const auto forward = render_all(plan, cfg);
  // Render backwards: identical output (no state carried between chunks).
  std::vector<float> backward(forward.size());
  std::vector<float> chunk(2 * kIqChunkSamples);
  const std::uint64_t chunks = (plan.total_samples + kIqChunkSamples - 1) / kIqChunkSamples;
  for (std::uint64_t c = chunks; c-- > 0;) {
    const std::size_t n = render_iq_chunk(plan, cfg, c, chunk.data());
    std::memcpy(backward.data() + 2 * c * kIqChunkSamples, chunk.data(), 2 * n * sizeof(float));
  }
  EXPECT_EQ(0, std::memcmp(forward.data(), backward.data(), forward.size() * sizeof(float)));
}

// The realistic traffic mix renders like any other traffic: no state
// between chunks, and its metadata records the mix.
TEST(IqScenario, TrafficMixRendersIndependentlyOfChunkOrder) {
  SynthConfig s = scenario_synth();
  s.mix.enabled = true;
  const SynthOutput traffic = generate(s);
  IqConfig cfg;
  const IqPlan plan = plan_iq(s, traffic, cfg);
  ASSERT_GT(plan.messages.size(), 300u);
  const auto forward = render_all(plan, cfg);
  std::vector<float> backward(forward.size());
  std::vector<float> chunk(2 * kIqChunkSamples);
  const std::uint64_t chunks = (plan.total_samples + kIqChunkSamples - 1) / kIqChunkSamples;
  for (std::uint64_t c = chunks; c-- > 0;) {
    const std::size_t n = render_iq_chunk(plan, cfg, c, chunk.data());
    std::memcpy(backward.data() + 2 * c * kIqChunkSamples, chunk.data(), 2 * n * sizeof(float));
  }
  EXPECT_EQ(0, std::memcmp(forward.data(), backward.data(), forward.size() * sizeof(float)));
  const std::string meta = sigmf_meta(s, cfg, plan, false);
  EXPECT_NE(meta.find("\"adsb:traffic_mix\": {\"df0_hz\": 10.0000"), std::string::npos);
  EXPECT_EQ(sigmf_meta(scenario_synth(), cfg, plan, false).find("adsb:traffic_mix"), std::string::npos);
}

TEST(IqScenario, EveryCleanStrongMessageCarriesItsBits) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  IqConfig cfg;  // defaults: noise, dipole, ground bounce, Doppler, offsets
  cfg.full_scale_dbm = -50.0;
  const IqPlan plan = plan_iq(s, traffic, cfg);
  const auto iq = render_all(plan, cfg);
  int checked = 0;
  for (const IqMessage& m : plan.messages) {
    if (m.collided || m.snr_db < 20.0) continue;
    ++checked;
    EXPECT_EQ(slice(iq, m.sample_pos, cfg.sample_rate_hz, m.len), std::vector<std::uint8_t>(m.bytes, m.bytes + m.len))
        << std::hex << m.icao << " snr " << m.snr_db;
  }
  EXPECT_GT(checked, 50);
}

// Same bytes on every platform and compiler: the whole chain (traffic,
// transmitters, geometry, noise, ADC) is portable arithmetic. If this hash
// changes, the generator's output changed; update it only on purpose.
TEST(IqScenario, OutputHashIsStable) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  IqConfig cfg;
  cfg.rx_ppm = 1.5;
  cfg.reflectors.push_back({s.receiver_lat + 0.02, s.receiver_lon, 300.0, 8.0});
  const IqPlan plan = plan_iq(s, traffic, cfg);
  const auto iq = render_all(plan, cfg);
  std::vector<std::uint8_t> q(plan.total_samples * 2);
  quantize_iq(iq.data(), plan.total_samples, IqFormat::kCu8, q.data());
  const std::string meta = sigmf_meta(s, cfg, plan);
  char buf[64];
  std::snprintf(buf, sizeof buf, "%08x %08x %zu", adsb::crc32(q.data(), q.size()),
                adsb::crc32(meta.data(), meta.size()), plan.messages.size());
  // The samples are unchanged since the generator was added; the metadata
  // gained adsb:receiver lo_drift_ppm_per_s (was 38156009).
  EXPECT_STREQ(buf, "c29a3160 8e9385f4 115");
}

TEST(IqScenario, SigmfMetadataHasTheRequiredFields) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  const IqConfig cfg;
  const IqPlan plan = plan_iq(s, traffic, cfg);
  const std::string meta = sigmf_meta(s, cfg, plan);
  for (const char* key : {"\"core:datatype\": \"cu8\"", "\"core:sample_rate\": 2400000.000", "\"core:version\": \"1.0.0\"",
                          "\"captures\"", "\"core:frequency\": 1090000000.000", "\"annotations\"", "\"adsb:transmitters\""}) {
    EXPECT_NE(meta.find(key), std::string::npos) << key;
  }
  std::size_t count = 0;
  for (std::size_t p = 0; (p = meta.find("\"adsb:hex\"", p)) != std::string::npos; ++p) ++count;
  EXPECT_EQ(count, plan.messages.size());
}

// ---------------------------------------------------------------------------
// Realism options: per-pulse jitter, carrier-offset tail, Mode A/C fruit
// ---------------------------------------------------------------------------

// Stationary DF17s from one aircraft, 200 us apart (none overlap).
std::vector<Transmission> spaced_df17s(const SynthConfig& syn, int count) {
  std::vector<Transmission> txs;
  for (int i = 0; i < count; ++i) txs.push_back(transmission(syn, df17(), 0.5, 30000, 0.0002 + 200e-6 * i));
  return txs;
}

struct PulseGain {
  double amp, phase, t_us;
  int pulse;  // index of the physical (merged) pulse
};

// Complex gain at the centre of every pulse-carrying half-chip, relative to
// the path amplitude and the message's carrier phase (no noise, no Doppler,
// no offset: the carrier is constant).
std::vector<PulseGain> half_chip_gains(const std::vector<float>& iq, const IqMessage& m, double fs) {
  std::vector<int> hcs = {0, 2, 7, 9};
  for (int i = 0; i < m.len * 8; ++i) {
    const bool one = (m.bytes[i / 8] >> (7 - i % 8)) & 1;
    hcs.push_back(16 + 2 * i + (one ? 0 : 1));
  }
  std::vector<PulseGain> out;
  int pulse = -1;
  for (std::size_t j = 0; j < hcs.size(); ++j) {
    if (j == 0 || hcs[j] != hcs[j - 1] + 1) ++pulse;
    const double t_us = 0.5 * hcs[j] + 0.25;
    const auto k = static_cast<std::size_t>(std::llround(m.sample_pos + t_us * 1e-6 * fs));
    const double re = static_cast<double>(iq[2 * k]), im = static_cast<double>(iq[2 * k + 1]);
    double ph = std::atan2(im, re) - m.phase0;
    ph = std::remainder(ph, 2 * adsb::pm::kPi);
    out.push_back({std::hypot(re, im) / m.link.paths[0].amplitude, ph, t_us, pulse});
  }
  return out;
}

TEST(IqRealism, PulseJitterHasTheRequestedSpreadPerPhysicalPulse) {
  const double fs = 12e6;  // 6 samples per half-chip: the centre sample is flat
  SynthConfig syn;
  syn.duration_s = 0.1;
  const SynthOutput traffic = traffic_of(spaced_df17s(syn, 300));
  IqConfig cfg = clean_config(fs);
  cfg.pulse_amp_jitter = 0.08;
  cfg.pulse_phase_jitter_rad = 0.06;
  const IqPlan plan = plan_iq(syn, traffic, cfg);
  ASSERT_EQ(plan.messages.size(), 300u);
  const auto iq = render_all(plan, cfg);
  double sa = 0, saa = 0, sp = 0, spp = 0, lag = 0, n = 0, nlag = 0;
  std::size_t merged_pairs = 0;
  for (const IqMessage& m : plan.messages) {
    const auto g = half_chip_gains(iq, m, fs);
    std::vector<double> per_pulse_amp;
    for (std::size_t j = 0; j < g.size(); ++j) {
      if (j > 0 && g[j].pulse == g[j - 1].pulse) {
        // Both halves of a merged 1 us pulse share one gain.
        EXPECT_NEAR(g[j].amp, g[j - 1].amp, 1e-6);
        EXPECT_NEAR(g[j].phase, g[j - 1].phase, 1e-6);
        ++merged_pairs;
        continue;
      }
      sa += g[j].amp - 1;
      saa += (g[j].amp - 1) * (g[j].amp - 1);
      sp += g[j].phase;
      spp += g[j].phase * g[j].phase;
      per_pulse_amp.push_back(g[j].amp - 1);
      ++n;
    }
    for (std::size_t j = 1; j < per_pulse_amp.size(); ++j) {
      lag += per_pulse_amp[j] * per_pulse_amp[j - 1];
      ++nlag;
    }
  }
  ASSERT_GT(merged_pairs, 1000u);
  const double amp_mean = sa / n, amp_sd = std::sqrt(saa / n - amp_mean * amp_mean);
  const double ph_mean = sp / n, ph_sd = std::sqrt(spp / n - ph_mean * ph_mean);
  EXPECT_NEAR(amp_mean, 0.0, 0.005);
  EXPECT_NEAR(amp_sd, 0.08, 0.004);
  EXPECT_NEAR(ph_mean, 0.0, 0.004);
  EXPECT_NEAR(ph_sd, 0.06, 0.003);
  EXPECT_NEAR(lag / nlag / (amp_sd * amp_sd), 0.0, 0.05);  // independent pulse to pulse
}

TEST(IqRealism, PhaseWanderIsARandomWalkAcrossTheReply) {
  const double fs = 12e6;
  SynthConfig syn;
  syn.duration_s = 0.1;
  const SynthOutput traffic = traffic_of(spaced_df17s(syn, 300));
  IqConfig cfg = clean_config(fs);
  cfg.pulse_phase_wander_rad = 0.04;
  const IqPlan plan = plan_iq(syn, traffic, cfg);
  const auto iq = render_all(plan, cfg);
  double s_first = 0, s_end = 0;  // variance of the walk at the first pulse, and over the reply
  double span_us = 0;
  for (const IqMessage& m : plan.messages) {
    const auto g = half_chip_gains(iq, m, fs);
    EXPECT_NEAR(g.front().amp, 1.0, 1e-6);  // no amplitude jitter
    EXPECT_NEAR(g.front().phase, 0.0, 1e-6);  // the walk starts at 0
    const double d = std::remainder(g.back().phase - g.front().phase, 2 * adsb::pm::kPi);
    s_end += d * d;
    s_first += g.front().phase * g.front().phase;
    span_us += g.back().t_us - g.front().t_us;
  }
  const double n = static_cast<double>(plan.messages.size());
  // Pulse centres are about (span - pulse width) apart; within 15%.
  const double expect = 0.04 * 0.04 * span_us / n;
  EXPECT_NEAR(s_end / n, expect, 0.15 * expect);
  EXPECT_LT(s_first / n, 1e-10);
}

TEST(IqRealism, OnlyTheChosenShareOfAircraftWander) {
  const double fs = 12e6;
  SynthConfig syn;
  syn.duration_s = 0.2;
  std::vector<Transmission> txs;
  for (int i = 0; i < 400; ++i) {  // 400 aircraft, two replies each
    for (int k = 0; k < 2; ++k) {
      Transmission t = transmission(syn, df17(), 0.5, 30000, 0.0002 + 200e-6 * (2 * i + k));
      t.icao = 0x100000u + static_cast<std::uint32_t>(i);
      txs.push_back(t);
    }
  }
  IqConfig cfg = clean_config(fs);
  cfg.pulse_phase_wander_rad = 0.05;
  cfg.pulse_wander_share = 0.25;
  const IqPlan plan = plan_iq(syn, traffic_of(txs), cfg);
  ASSERT_EQ(plan.messages.size(), 800u);
  const auto iq = render_all(plan, cfg);
  std::map<std::uint32_t, std::vector<bool>> wanders;
  for (const IqMessage& m : plan.messages) {
    const auto g = half_chip_gains(iq, m, fs);
    double worst = 0;
    for (const auto& p : g) worst = std::max(worst, std::fabs(p.phase));
    wanders[m.icao].push_back(worst > 1e-4);
  }
  std::size_t yes = 0;
  for (const auto& [icao, v] : wanders) {
    ASSERT_EQ(v.size(), 2u);
    EXPECT_EQ(v[0], v[1]) << std::hex << icao;  // decided per aircraft
    yes += v[0];
  }
  EXPECT_NEAR(static_cast<double>(yes) / 400.0, 0.25, 0.07);  // sd 0.022
}

TEST(IqRealism, PulseJitterLeavesTheTruthAndOtherDrawsAlone) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  IqConfig off;
  off.modeac_rate_hz = 2.0;
  IqConfig on = off;
  on.pulse_amp_jitter = 0.06;
  on.pulse_phase_jitter_rad = 0.06;
  on.pulse_phase_wander_rad = 0.035;
  const IqPlan a = plan_iq(s, traffic, off);
  const IqPlan b = plan_iq(s, traffic, on);
  ASSERT_EQ(a.messages.size(), b.messages.size());
  for (std::size_t i = 0; i < a.messages.size(); ++i) {
    EXPECT_EQ(a.messages[i].tx_ns, b.messages[i].tx_ns);
    EXPECT_EQ(a.messages[i].sample_pos, b.messages[i].sample_pos);
    EXPECT_EQ(a.messages[i].phase0, b.messages[i].phase0);
    EXPECT_EQ(a.messages[i].tx_offset_hz, b.messages[i].tx_offset_hz);
  }
  const auto x = render_all(a, off);
  const auto y = render_all(b, on);
  ASSERT_EQ(x.size(), y.size());
  // Outside every message span the samples (noise) are identical; inside,
  // the pulses differ.
  std::vector<bool> inside(a.total_samples, false);
  for (const IqMessage& m : a.messages) {
    for (std::int64_t k = m.first_sample; k <= m.last_sample; ++k) inside[static_cast<std::size_t>(k)] = true;
  }
  std::size_t differ = 0;
  for (std::size_t k = 0; k < a.total_samples; ++k) {
    const bool same = x[2 * k] == y[2 * k] && x[2 * k + 1] == y[2 * k + 1];
    if (!inside[k]) ASSERT_TRUE(same) << k;
    else differ += !same;
  }
  EXPECT_GT(differ, 1000u);
  // Zero jitter is the default path, byte for byte.
  IqConfig zero = off;
  zero.pulse_amp_jitter = 0.0;
  EXPECT_EQ(0, std::memcmp(render_all(plan_iq(s, traffic, zero), zero).data(), x.data(), x.size() * sizeof(float)));
}

TEST(IqRealism, PulseJitterIsDeterministicAndIndependentOfChunking) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  IqConfig cfg;
  cfg.pulse_amp_jitter = 0.06;
  cfg.pulse_phase_jitter_rad = 0.06;
  cfg.pulse_phase_wander_rad = 0.035;
  cfg.modeac_fruit_hz = 2000;
  const IqPlan plan = plan_iq(s, traffic, cfg);
  const auto forward = render_all(plan, cfg);
  std::vector<float> backward(forward.size());
  std::vector<float> chunk(2 * kIqChunkSamples);
  const std::uint64_t chunks = (plan.total_samples + kIqChunkSamples - 1) / kIqChunkSamples;
  ASSERT_GT(chunks, 2u);
  for (std::uint64_t c = chunks; c-- > 0;) {
    const std::size_t n = render_iq_chunk(plan, cfg, c, chunk.data());
    std::memcpy(backward.data() + 2 * c * kIqChunkSamples, chunk.data(), 2 * n * sizeof(float));
  }
  EXPECT_EQ(0, std::memcmp(forward.data(), backward.data(), forward.size() * sizeof(float)));
  const auto again = render_all(plan_iq(s, traffic, cfg), cfg);
  EXPECT_EQ(0, std::memcmp(forward.data(), again.data(), forward.size() * sizeof(float)));
  // Another seed draws other gains.
  IqConfig other = cfg;
  other.seed = 2;
  const auto o = render_all(plan_iq(s, traffic, other), other);
  EXPECT_NE(0, std::memcmp(forward.data(), o.data(), std::min(forward.size(), o.size()) * sizeof(float)));
}

TEST(IqRealism, PulseGainsAreTheSameOnBothSidesOfAChunkBoundary) {
  // Replies straddling chunk boundaries: each chunk draws the reply's gains
  // again, so they must come from the reply alone. A phase walk shows a
  // mismatch as a jump between neighbouring pulses at the boundary.
  const double fs = 12e6;
  SynthConfig syn;
  syn.duration_s = 0.06;
  IqConfig cfg = clean_config(fs);
  cfg.pulse_phase_wander_rad = 0.07;
  const IqPlan solo = plan_iq(syn, traffic_of({transmission(syn, df17(), 0.5, 30000, 0.0002)}), cfg);
  const double delay = solo.messages[0].arrival_s - 0.0002;
  std::vector<Transmission> txs;
  for (int c = 1; c <= 8; ++c) {
    const double mid = static_cast<double>(c) * static_cast<double>(kIqChunkSamples) / fs;
    txs.push_back(transmission(syn, df17(), 0.5, 30000, mid - 60e-6 - delay));
  }
  const IqPlan plan = plan_iq(syn, traffic_of(txs), cfg);
  ASSERT_EQ(plan.messages.size(), 8u);
  const auto iq = render_all(plan, cfg);
  double worst = 0;
  for (const IqMessage& m : plan.messages) {
    const auto chunk = static_cast<std::int64_t>(kIqChunkSamples);
    const std::int64_t boundary = (m.first_sample / chunk + 1) * chunk;
    ASSERT_GT(m.last_sample, boundary);  // straddles it
    const auto g = half_chip_gains(iq, m, fs);
    for (std::size_t j = 1; j < g.size(); ++j) {
      if (g[j].pulse == g[j - 1].pulse) continue;
      const double d = std::remainder(g[j].phase - g[j - 1].phase, 2 * adsb::pm::kPi);
      // Centres of 0.5 us half-chips, so at least the gap between pulses.
      worst = std::max(worst, std::fabs(d) / (0.07 * std::sqrt(g[j].t_us - g[j - 1].t_us)));
    }
  }
  EXPECT_LT(worst, 4.5);  // in steps of the walk's own size
  EXPECT_GT(worst, 1.0);  // the walk is there
}

TEST(IqRealism, CarrierOffsetTailMovesOnlyTheChosenShare) {
  SynthConfig s = scenario_synth();
  s.aircraft = 400;
  s.duration_s = 0.05;
  const SynthOutput traffic = generate(s);
  IqConfig off;
  off.tx_offset_sd_hz = 13.5e3;
  IqConfig on = off;
  on.tx_offset_tail_share = 0.3;
  on.tx_offset_tail_min_hz = 33e3;
  on.tx_offset_tail_max_hz = 224e3;
  const IqPlan a = plan_iq(s, traffic, off);
  const IqPlan b = plan_iq(s, traffic, on);
  ASSERT_EQ(a.transmitters.size(), b.transmitters.size());
  ASSERT_GE(a.transmitters.size(), 400u);
  std::size_t moved = 0;
  for (std::size_t i = 0; i < a.transmitters.size(); ++i) {
    const IqTransmitter& x = a.transmitters[i];
    const IqTransmitter& y = b.transmitters[i];
    EXPECT_EQ(x.power_dbm, y.power_dbm);
    EXPECT_EQ(x.drift_hz_per_s, y.drift_hz_per_s);
    if (x.offset_hz != y.offset_hz) {
      ++moved;
      EXPECT_GE(y.offset_hz, 33e3);
      EXPECT_LT(y.offset_hz, 224e3);
    }
  }
  const double share = static_cast<double>(moved) / static_cast<double>(a.transmitters.size());
  EXPECT_NEAR(share, 0.3, 0.07);  // 400 draws: sd 0.023
  EXPECT_NE(sigmf_meta(s, on, b).find("\"tx_offset_tail\""), std::string::npos);
  EXPECT_EQ(sigmf_meta(s, off, a).find("\"tx_offset_tail\""), std::string::npos);
}

TEST(IqRealism, ModeAcFruitArrivesAtTheRequestedRateAndLevel) {
  SynthConfig s = scenario_synth();
  s.duration_s = 0.5;
  const SynthOutput traffic = generate(s);
  IqConfig off;
  IqConfig on = off;
  on.modeac_fruit_hz = 8000;
  on.modeac_fruit_snr_min_db = 3;
  on.modeac_fruit_snr_max_db = 25;
  on.modeac_fruit_slope = 0.0;  // uniform in dB
  const IqPlan a = plan_iq(s, traffic, off);
  const IqPlan b = plan_iq(s, traffic, on);
  EXPECT_EQ(a.stats.modeac_fruit, 0u);
  // Poisson: 4,000 expected, sd 63.
  EXPECT_NEAR(static_cast<double>(b.stats.modeac_fruit), 4000.0, 300.0);
  EXPECT_EQ(b.messages.size(), a.messages.size() + b.stats.modeac_fruit);
  std::size_t fruit = 0, mode_c = 0, low_half = 0;
  for (const IqMessage& m : b.messages) {
    if (!m.fruit) continue;
    ++fruit;
    EXPECT_TRUE(m.mode_ac == 'A' || m.mode_ac == 'C');
    EXPECT_EQ(m.len, 2);
    EXPECT_EQ(m.icao, 0u);
    EXPECT_GE(m.snr_db, 3.0);
    EXPECT_LT(m.snr_db, 25.0);
    EXPECT_NEAR(m.snr_db, pm_power_db(m.link.paths[0].amplitude) + on.full_scale_dbm - b.noise_dbm, 1e-9);
    const auto code = static_cast<std::uint16_t>(m.bytes[0] << 8 | m.bytes[1]);
    EXPECT_EQ(code & ~0x7777u, 0u);
    if (m.mode_ac == 'C') {
      ++mode_c;
      EXPECT_TRUE(adsb::modes::gillham_to_feet(code).has_value()) << std::hex << code;
    }
    low_half += m.snr_db < 14.0;
    EXPECT_LE(m.last_sample, static_cast<std::int64_t>(b.total_samples) - 1);
  }
  EXPECT_EQ(fruit, b.stats.modeac_fruit);
  EXPECT_NEAR(static_cast<double>(mode_c) / static_cast<double>(fruit), 0.5, 0.05);
  EXPECT_NEAR(static_cast<double>(low_half) / static_cast<double>(fruit), 0.5, 0.05);  // uniform in dB
  // The Mode S messages are the same messages; only collision flags change.
  std::size_t j = 0;
  for (const IqMessage& m : b.messages) {
    if (m.fruit) continue;
    ASSERT_LT(j, a.messages.size());
    EXPECT_EQ(m.tx_ns, a.messages[j].tx_ns);
    EXPECT_EQ(m.sample_pos, a.messages[j].sample_pos);
    EXPECT_GE(m.collided, a.messages[j].collided);
    ++j;
  }
  EXPECT_GT(b.stats.collided, a.stats.collided);
  const std::string meta = sigmf_meta(s, on, b);
  std::size_t marked = 0;
  for (std::size_t p = 0; (p = meta.find("\"adsb:fruit\": true", p)) != std::string::npos; ++p) ++marked;
  EXPECT_EQ(marked, b.stats.modeac_fruit);
  EXPECT_NE(meta.find("\"adsb:mode_ac_fruit\""), std::string::npos);
}

TEST(IqRealism, ModeSFruitHasValidParityAndTheFormatMix) {
  SynthConfig s;
  s.duration_s = 0.5;
  IqConfig cfg;
  cfg.modes_fruit_hz = 8000;
  cfg.modes_fruit_snr_min_db = -6;
  cfg.modes_fruit_snr_max_db = 6;
  const IqPlan plan = plan_iq(s, traffic_of({}), cfg);
  EXPECT_NEAR(static_cast<double>(plan.stats.modes_fruit), 4000.0, 300.0);
  EXPECT_EQ(plan.stats.modeac_fruit, 0u);
  std::map<int, std::size_t> by_df;
  for (const IqMessage& m : plan.messages) {
    ASSERT_TRUE(m.fruit);
    EXPECT_EQ(m.mode_ac, 0);
    const int df = m.bytes[0] >> 3;
    ++by_df[df];
    EXPECT_EQ(m.len, df == 17 ? 14 : 7);
    const std::uint32_t parity = static_cast<std::uint32_t>(m.bytes[m.len - 3]) << 16 |
                                 static_cast<std::uint32_t>(m.bytes[m.len - 2]) << 8 | m.bytes[m.len - 1];
    const std::uint32_t crc = adsb::modes::crc24(m.bytes, static_cast<std::size_t>(m.len - 3));
    if (df == 11 || df == 17) {
      EXPECT_EQ(parity, crc);
      EXPECT_EQ(static_cast<std::uint32_t>(m.bytes[1]) << 16 | static_cast<std::uint32_t>(m.bytes[2]) << 8 | m.bytes[3],
                m.icao);
    } else {
      EXPECT_EQ(parity ^ crc, m.icao);  // address/parity
    }
    EXPECT_GE(m.snr_db, -6.0);
    EXPECT_LE(m.snr_db, 6.0);
  }
  const double n = static_cast<double>(plan.messages.size());
  EXPECT_NEAR(static_cast<double>(by_df[0]) / n, 0.35, 0.04);
  EXPECT_NEAR(static_cast<double>(by_df[11]) / n, 0.35, 0.04);
  EXPECT_NEAR(static_cast<double>(by_df[4]) / n, 0.15, 0.03);
  EXPECT_NEAR(static_cast<double>(by_df[17]) / n, 0.15, 0.03);
  EXPECT_EQ(by_df.size(), 4u);
}

TEST(IqRealism, FruitSnrFollowsTheAreaLaw) {
  SynthConfig s;
  s.duration_s = 1.0;
  IqConfig cfg;
  cfg.modeac_fruit_hz = 20000;
  cfg.modeac_fruit_snr_min_db = 0;
  cfg.modeac_fruit_snr_max_db = 30;  // default slope 1: N(> P) ~ 1/P
  const IqPlan plan = plan_iq(s, traffic_of({}), cfg);
  double n = 0, below10 = 0, below20 = 0;
  for (const IqMessage& m : plan.messages) {
    ASSERT_TRUE(m.fruit);
    EXPECT_GE(m.snr_db, 0.0);
    EXPECT_LE(m.snr_db, 30.0);
    ++n;
    below10 += m.snr_db < 10.0;
    below20 += m.snr_db < 20.0;
  }
  ASSERT_GT(n, 19000);
  // P(SNR < x) = (1 - 10^(-x/10)) / (1 - 10^-3).
  EXPECT_NEAR(below10 / n, 0.9 / 0.999, 0.006);
  EXPECT_NEAR(below20 / n, 0.99 / 0.999, 0.003);
}

TEST(IqRealism, AFruitReplyRendersItsPulsesAtItsLevel) {
  const double fs = 12e6;
  SynthConfig syn;
  syn.duration_s = 0.01;
  IqConfig cfg = clean_config(fs);
  cfg.modeac_fruit_hz = 300;
  cfg.modeac_fruit_snr_min_db = 20;
  cfg.modeac_fruit_snr_max_db = 20;
  const IqPlan plan = plan_iq(syn, traffic_of({}), cfg);
  ASSERT_GE(plan.messages.size(), 1u);
  const auto iq = render_all(plan, cfg);
  for (const IqMessage& m : plan.messages) {
    if (m.collided) continue;
    const double a = m.link.paths[0].amplitude;
    EXPECT_NEAR(pm_power_db(a) + cfg.full_scale_dbm - plan.noise_dbm, 20.0, 1e-9);
    // F1 at 0 and F2 at 20.3 us, 0.45 us wide; nothing 1 us before F1.
    EXPECT_NEAR(mag(iq, m.sample_pos + 0.225e-6 * fs), a, a * 1e-3);
    EXPECT_NEAR(mag(iq, m.sample_pos + 20.525e-6 * fs), a, a * 1e-3);
    EXPECT_LT(mag(iq, m.sample_pos - 1e-6 * fs), a * 1e-6);
  }
}

TEST(IqRealism, ConfigValidation) {
  std::string why;
  auto bad = [&](auto mutate) {
    IqConfig c;
    mutate(c);
    return !validate_iq_config(c, &why) && !why.empty();
  };
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_amp_jitter = -0.1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_amp_jitter = 0.6; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_phase_jitter_rad = 4; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_phase_wander_rad = -1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.tx_offset_tail_share = 1.5; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.tx_offset_tail_max_hz = c.tx_offset_tail_min_hz - 1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.modeac_fruit_hz = -1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.modeac_fruit_snr_max_db = c.modeac_fruit_snr_min_db - 1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.modeac_fruit_slope = -0.5; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.modes_fruit_hz = 2e5; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.modes_fruit_snr_max_db = c.modes_fruit_snr_min_db - 1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_wander_share = 1.5; }));
  IqConfig ok;
  ok.pulse_amp_jitter = 0.06;
  ok.pulse_phase_jitter_rad = 0.06;
  ok.pulse_phase_wander_rad = 0.035;
  ok.tx_offset_tail_share = 0.29;
  ok.modeac_fruit_hz = 9000;
  EXPECT_TRUE(validate_iq_config(ok, &why)) << why;
}

// ---------------------------------------------------------------------------
// Within-pulse shape and diffuse multipath
// ---------------------------------------------------------------------------

std::complex<double> at_sample(const std::vector<float>& iq, std::size_t i) {
  return {static_cast<double>(iq[2 * i]), static_cast<double>(iq[2 * i + 1])};
}

IqConfig shaped(IqConfig c) {
  c.pulse_edge_sigma_us = 0.1;
  c.pulse_width_error_us = -0.05;
  c.pulse_droop_per_us = 0.1;
  c.pulse_chirp_rad = 0.5;
  c.pulse_chirp_us = 0.13;
  return c;
}

TEST(IqShape, OffByDefaultAndTimeConstantsAloneChangeNothing) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  const IqConfig base;
  EXPECT_FALSE(pulse_shape_on(base));
  IqPath paths[kMaxDiffuseEchoes];
  IqMessage m;
  m.link.n_paths = 1;
  m.link.paths[0].amplitude = 1.0;
  EXPECT_EQ(diffuse_paths(base, m, paths), 0);
  const IqPlan p0 = plan_iq(s, traffic, base);
  const auto a = render_all(p0, base);
  // Parameters that only shape a model that is off: same bytes, same plan.
  IqConfig c = base;
  c.pulse_chirp_us = 0.5;
  c.diffuse_power_db = -10;
  c.diffuse_decay_us = 2;
  c.diffuse_doppler_hz = 100;
  c.diffuse_min_delay_us = 1;
  EXPECT_FALSE(pulse_shape_on(c));
  const IqPlan p1 = plan_iq(s, traffic, c);
  EXPECT_EQ(p1.total_samples, p0.total_samples);
  EXPECT_EQ(p1.diffuse_tail_samples, 0);
  const auto b = render_all(p1, c);
  ASSERT_EQ(a.size(), b.size());
  EXPECT_EQ(0, std::memcmp(a.data(), b.data(), a.size() * sizeof(float)));
  EXPECT_EQ(sigmf_meta(s, base, p0), sigmf_meta(s, c, p1));
  EXPECT_EQ(sigmf_meta(s, base, p0).find("pulse_shape"), std::string::npos);
  EXPECT_EQ(sigmf_meta(s, base, p0).find("diffuse_multipath"), std::string::npos);
  // Each part alone turns the model on.
  for (auto set : {+[](IqConfig& x) { x.pulse_edge_sigma_us = 0.1; }, +[](IqConfig& x) { x.pulse_width_error_us = 0.01; },
                   +[](IqConfig& x) { x.pulse_droop_per_us = 0.1; }, +[](IqConfig& x) { x.pulse_chirp_rad = -0.2; },
                   +[](IqConfig& x) { x.pulse_edge_sigma_sd_us = 0.01; },
                   +[](IqConfig& x) { x.pulse_width_error_sd_us = 0.01; },
                   +[](IqConfig& x) { x.pulse_droop_sd_per_us = 0.01; }, +[](IqConfig& x) { x.pulse_chirp_sd_rad = 0.1; }}) {
    IqConfig on = base;
    set(on);
    EXPECT_TRUE(pulse_shape_on(on));
  }
}

// The rendered samples are the aperture average of the specified envelope:
// rectangle [a, b + width] with erf edges, droop and turn-on chirp, summed
// over the pulses (computed here with libm, independently of the renderer).
TEST(IqShape, PulsesHaveTheSpecifiedShape) {
  const double fs = 12e6;
  SynthConfig syn = one_message_synth();
  IqConfig cfg = shaped(clean_config(fs));
  cfg.oversample = 64;
  const IqPlan plan = plan_iq(syn, traffic_of({transmission(syn, df17(), 0.5, 30000)}), cfg);
  ASSERT_EQ(plan.messages.size(), 1u);
  const IqMessage& m = plan.messages[0];
  ASSERT_EQ(m.link.n_paths, 1);
  const auto iq = render_all(plan, cfg);
  std::vector<std::pair<double, double>> pulses = {{0, 0.5}, {1, 1.5}, {3.5, 4}, {4.5, 5}};
  for (int i = 0; i < m.len * 8; ++i) {
    const bool one = (m.bytes[i / 8] >> (7 - i % 8)) & 1;
    const double a = 8.0 + i + (one ? 0.0 : 0.5);
    if (!pulses.empty() && pulses.back().second == a) pulses.back().second = a + 0.5;
    else pulses.push_back({a, a + 0.5});
  }
  const double sig = 0.1, widen = -0.05, droop = 0.1, chirp = 0.5, tc = 0.13;
  auto envelope = [&](double t_us) {
    std::complex<double> e{};
    for (const auto& [a, b0] : pulses) {
      const double b = b0 + widen;
      const double amp = 0.5 * (std::erf((t_us - a) / (std::sqrt(2.0) * sig)) - std::erf((t_us - b) / (std::sqrt(2.0) * sig)));
      const double since = std::max(t_us - a, 0.0);
      e += amp * (1 - droop * since) * std::polar(1.0, chirp * std::exp(-since / tc));
    }
    return e;
  };
  // The span holds the edges out to 5 sigma.
  EXPECT_LE((static_cast<double>(m.first_sample) + 0.5) / fs, m.arrival_s - 5 * sig * 1e-6);
  EXPECT_GE((static_cast<double>(m.last_sample) - 0.5) / fs, m.arrival_s + (pulses.back().second + widen + 5 * sig) * 1e-6);
  const double a0 = m.link.paths[0].amplitude;
  double worst = 0, peak = 0;
  for (std::int64_t k = m.first_sample; k <= m.last_sample; ++k) {
    std::complex<double> want{};
    const int sub = 256;
    for (int j = 0; j < sub; ++j) {
      const double t = (static_cast<double>(k) - 0.5 + (j + 0.5) / sub) / fs - m.arrival_s;
      want += envelope(t * 1e6);
    }
    want *= a0 / sub * std::polar(1.0, m.phase0);
    const auto i = static_cast<std::size_t>(k);
    const std::complex<double> got = at_sample(iq, i);
    worst = std::max(worst, std::abs(got - want));
    peak = std::max(peak, std::abs(want));
  }
  EXPECT_LT(worst, 1e-4 * peak);  // measured 3e-6; a 3-sigma reach gives 4e-4
  // And it is not the trapezoid: the same message unshaped differs.
  const IqConfig plain = clean_config(fs);
  const auto flat = render_all(plan_iq(syn, traffic_of({transmission(syn, df17(), 0.5, 30000)}), plain), plain);
  double diff = 0;
  for (std::size_t i = 0; i < std::min(flat.size(), iq.size()); ++i) diff = std::max(diff, std::fabs(static_cast<double>(flat[i] - iq[i])));
  EXPECT_GT(diff, 0.1 * peak);
}

TEST(IqShape, EdgesWithoutSigmaKeepTheTrapezoidAndWidthMovesTheTrailingEdge) {
  const double fs = 12e6;
  SynthConfig syn = one_message_synth();
  IqConfig plain = clean_config(fs);
  IqConfig wide = plain;
  wide.pulse_width_error_us = 0.2;  // trapezoid edges, every pulse 0.2 us longer
  const auto txs = traffic_of({transmission(syn, df17(), 0.5, 30000)});
  const IqPlan pp = plan_iq(syn, txs, plain), pw = plan_iq(syn, txs, wide);
  const auto a = render_all(pp, plain), b = render_all(pw, wide);
  const IqMessage& m = pp.messages[0];
  const double amp = m.link.paths[0].amplitude;
  // |sample| whose centre is nearest t us after the preamble start.
  auto at = [&](const std::vector<float>& iq, double t_us) {
    const auto k = static_cast<std::size_t>(std::llround(m.sample_pos + t_us * 1e-6 * fs));
    return std::hypot(static_cast<double>(iq[2 * k]), static_cast<double>(iq[2 * k + 1]));
  };
  // Preamble pulse 1 spans 0-0.5 us (fall 0.12 us): at 0.58 us it has
  // ended, widened to 0.7 us it is still on.
  EXPECT_LT(at(a, 0.58), 0.25 * amp);
  EXPECT_GT(at(b, 0.58), 0.93 * amp);
  // Leading edges and pulse middles are unchanged.
  for (const double t : {0.0, 0.25, 1.0, 1.25, 3.5}) EXPECT_NEAR(at(b, t), at(a, t), 1e-6 * amp) << t;
}

TEST(IqShape, PerAircraftDrawsHaveTheRequestedSpread) {
  IqConfig cfg = shaped(IqConfig{});
  cfg.pulse_edge_sigma_sd_us = 0.02;
  cfg.pulse_width_error_sd_us = 0.03;
  cfg.pulse_droop_sd_per_us = 0.05;
  cfg.pulse_chirp_sd_rad = 0.2;
  double s[4] = {}, ss[4] = {};
  const int n = 4000;
  for (int i = 0; i < n; ++i) {
    IqMessage m;
    m.icao = 0x100000u + static_cast<std::uint32_t>(i);
    m.tx_ns = 1000;
    const IqPulseShape p = pulse_shape_of(cfg, m);
    IqMessage later = m;
    later.tx_ns = 5'000'000'000ULL;  // the same aircraft later: the same shape
    const IqPulseShape q = pulse_shape_of(cfg, later);
    ASSERT_EQ(p.edge_sigma_us, q.edge_sigma_us);
    ASSERT_EQ(p.chirp_rad, q.chirp_rad);
    ASSERT_GE(p.edge_sigma_us, 0.01);
    ASSERT_LE(p.edge_sigma_us, cfg.pulse_edge_sigma_us + 4 * cfg.pulse_edge_sigma_sd_us);
    ASSERT_LE(p.width_error_us, cfg.pulse_width_error_us + 4 * cfg.pulse_width_error_sd_us);
    EXPECT_EQ(p.chirp_us, cfg.pulse_chirp_us);
    const double v[4] = {p.edge_sigma_us - 0.1, p.width_error_us + 0.05, p.droop_per_us - 0.1, p.chirp_rad - 0.5};
    for (int k = 0; k < 4; ++k) {
      s[k] += v[k];
      ss[k] += v[k] * v[k];
    }
  }
  const double sd_want[4] = {0.02, 0.03, 0.05, 0.2};
  for (int k = 0; k < 4; ++k) {
    const double mean = s[k] / n, sd = std::sqrt(ss[k] / n - mean * mean);
    EXPECT_NEAR(mean, 0.0, 4 * sd_want[k] / std::sqrt(n)) << k;
    EXPECT_NEAR(sd, sd_want[k], 0.05 * sd_want[k]) << k;
  }
  // Fruit has no identity: every reply draws its own.
  IqMessage f1, f2;
  f1.fruit = f2.fruit = true;
  f1.icao = f2.icao = 0x123456;
  f1.tx_ns = 1;
  f2.tx_ns = 2;
  EXPECT_NE(pulse_shape_of(cfg, f1).chirp_rad, pulse_shape_of(cfg, f2).chirp_rad);
  // Without spreads every message has the configured shape.
  const IqConfig fixed = shaped(IqConfig{});
  IqMessage m;
  m.icao = 77;
  const IqPulseShape p = pulse_shape_of(fixed, m);
  EXPECT_EQ(p.edge_sigma_us, 0.1);
  EXPECT_EQ(p.width_error_us, -0.05);
  EXPECT_EQ(p.droop_per_us, 0.1);
  EXPECT_EQ(p.chirp_rad, 0.5);
}

TEST(IqShape, DiffuseCopiesHaveTheRequestedDelaysPowerAndDoppler) {
  IqConfig cfg;
  cfg.diffuse_echoes = 12;
  cfg.diffuse_power_db = -15;
  cfg.diffuse_decay_us = 4;
  cfg.diffuse_min_delay_us = 0.5;
  cfg.diffuse_doppler_hz = 600;
  IqPath paths[kMaxDiffuseEchoes];
  double power = 0, delay = 0, dop = 0, dop2 = 0, max_delay = 0, min_delay = 1, max_dop = 0;
  const int n = 3000;
  for (int i = 0; i < n; ++i) {
    IqMessage m;
    m.icao = 0xABC000u + static_cast<std::uint32_t>(i % 7);
    m.tx_ns = std::uint64_t{1'000'000} * static_cast<std::uint64_t>(i);
    m.link.n_paths = 1;
    m.link.paths[0] = {0.0, 0.5, 0.0, 1000.0};
    ASSERT_EQ(diffuse_paths(cfg, m, paths), 12);
    IqPath again[kMaxDiffuseEchoes];
    ASSERT_EQ(diffuse_paths(cfg, m, again), 12);
    for (int k = 0; k < 12; ++k) {
      ASSERT_EQ(paths[k].delay_s, again[k].delay_s);  // deterministic per message
      power += paths[k].amplitude * paths[k].amplitude / (0.5 * 0.5);
      delay += paths[k].delay_s * 1e6;
      max_delay = std::max(max_delay, paths[k].delay_s * 1e6);
      min_delay = std::min(min_delay, paths[k].delay_s * 1e6);
      const double d = paths[k].freq_hz - 1000.0;
      dop += d;
      dop2 += d * d;
      max_dop = std::max(max_dop, std::fabs(d));
    }
  }
  const double copies = 12.0 * n;
  EXPECT_NEAR(adsb::pm::power_to_db(power / n), -15.0, 0.15);  // total per message
  // Mean of an exponential of mean 4 cut at 5 means, plus the minimum.
  const double cut = 1 - std::exp(-5.0);
  const double mean_exp = 4.0 * (1 - 6 * std::exp(-5.0)) / cut;
  EXPECT_NEAR(delay / copies, 0.5 + mean_exp, 0.05);
  EXPECT_GE(min_delay, 0.5);
  EXPECT_LE(max_delay, 0.5 + 20.0 + 1e-9);
  EXPECT_GT(max_delay, 15.0);
  EXPECT_NEAR(dop / copies, 0.0, 10.0);
  EXPECT_NEAR(std::sqrt(dop2 / copies), 600.0 / std::sqrt(3.0), 5.0);  // uniform in +-600
  EXPECT_LE(max_dop, 600.0);
  // Another message of the same aircraft draws other copies.
  IqMessage a, b;
  a.icao = b.icao = 1;
  a.tx_ns = 1;
  b.tx_ns = 2;
  a.link.n_paths = b.link.n_paths = 1;
  a.link.paths[0] = b.link.paths[0] = {0.0, 1.0, 0.0, 0.0};
  IqPath pa[kMaxDiffuseEchoes], pb[kMaxDiffuseEchoes];
  diffuse_paths(cfg, a, pa);
  diffuse_paths(cfg, b, pb);
  EXPECT_NE(pa[0].delay_s, pb[0].delay_s);
}

TEST(IqShape, DiffuseTailIsRenderedAfterTheSpanAndLeavesCollisionsAlone) {
  const double fs = 2.4e6;
  SynthConfig syn;
  syn.duration_s = 0.01;
  IqConfig plain = clean_config(fs);
  IqConfig cfg = plain;
  cfg.diffuse_echoes = 16;
  cfg.diffuse_power_db = -10;
  cfg.diffuse_decay_us = 3;
  // Two replies 150 us apart: their own spans do not overlap, their tails would.
  const auto txs = traffic_of({transmission(syn, df17(), 0.5, 30000, 0.0002),
                               transmission(syn, df17(), 0.5, 30000, 0.0002 + 150e-6)});
  const IqPlan pp = plan_iq(syn, txs, plain), pd = plan_iq(syn, txs, cfg);
  ASSERT_EQ(pd.messages.size(), 2u);
  EXPECT_EQ(pd.stats.collided, 0u);
  EXPECT_EQ(pd.messages[0].last_sample, pp.messages[0].last_sample);
  EXPECT_EQ(pd.diffuse_tail_samples, static_cast<std::int64_t>(std::ceil(15e-6 * fs * 1.001)) + 2);
  EXPECT_GE(pd.total_samples, static_cast<std::uint64_t>(pd.messages[1].last_sample + pd.diffuse_tail_samples) + 1);
  const auto a = render_all(pp, plain), d = render_all(pd, cfg);
  const IqMessage& m = pd.messages[0];
  // Before the reply: silence either way. Just after its span (before the
  // next one): only the diffuse copies.
  double before = 0, after = 0;
  for (std::int64_t k = m.first_sample - 20; k < m.first_sample; ++k) before += std::norm(at_sample(d, static_cast<std::size_t>(k)));
  for (std::int64_t k = m.last_sample + 1; k <= m.last_sample + 12; ++k) {
    const auto i = static_cast<std::size_t>(k);
    after += std::norm(at_sample(d, i));
    EXPECT_EQ(a[2 * i], 0.0f);
  }
  const double amp = m.link.paths[0].amplitude;
  EXPECT_EQ(before, 0.0);
  EXPECT_GT(after / 12, 1e-4 * amp * amp);
  // Inside the span the copies add about their power.
  double direct = 0, extra = 0;
  for (std::int64_t k = m.first_sample; k <= m.last_sample; ++k) {
    const auto i = static_cast<std::size_t>(k);
    const std::complex<double> x = at_sample(a, i), y = at_sample(d, i);
    direct += std::norm(x);
    extra += std::norm(y - x);
  }
  EXPECT_GT(extra / direct, 0.01);
  EXPECT_LT(extra / direct, 0.5);
}

TEST(IqShape, DiffuseTailCrossesChunksAndTheEndOfTheRecording) {
  const double fs = 2.4e6;
  SynthConfig syn;
  syn.duration_s = 0.03;
  IqConfig cfg = clean_config(fs);
  cfg.diffuse_echoes = 16;
  cfg.diffuse_power_db = -10;
  cfg.diffuse_decay_us = 3;
  // One reply ending a few samples before the second chunk starts, one at
  // the very end of the recording.
  const IqPlan solo = plan_iq(syn, traffic_of({transmission(syn, df17(), 0.5, 30000, 0.0002)}), cfg);
  const double delay = solo.messages[0].arrival_s - 0.0002;
  const double span = static_cast<double>(solo.messages[0].last_sample - solo.messages[0].first_sample) / fs;
  const double boundary = static_cast<double>(kIqChunkSamples) / fs;
  const double last_tx = 0.03 - 121e-6 - delay;  // ends right at the end
  const IqPlan plan = plan_iq(syn,
                              traffic_of({transmission(syn, df17(), 0.5, 30000, boundary - span - 4 / fs - delay),
                                          transmission(syn, df17(), 0.5, 30000, last_tx)}),
                              cfg);
  ASSERT_EQ(plan.messages.size(), 2u);
  const IqMessage& m = plan.messages[0];
  const auto chunk = static_cast<std::int64_t>(kIqChunkSamples);
  ASSERT_LT(m.last_sample, chunk);
  ASSERT_GT(m.last_sample + plan.diffuse_tail_samples, chunk + 12);
  const auto iq = render_all(plan, cfg);
  const double amp = m.link.paths[0].amplitude;
  double after = 0;
  for (std::int64_t k = chunk; k < chunk + 12; ++k) after += std::norm(at_sample(iq, static_cast<std::size_t>(k)));
  EXPECT_GT(after / 12, 1e-4 * amp * amp);  // the next chunk renders the tail
  // The recording holds the last reply's tail.
  const IqMessage& z = plan.messages[1];
  ASSERT_GT(z.last_sample + plan.diffuse_tail_samples, static_cast<std::int64_t>(0.03 * fs));
  EXPECT_GE(plan.total_samples, static_cast<std::uint64_t>(z.last_sample + plan.diffuse_tail_samples) + 1);
}

TEST(IqShape, ShapeAndDiffuseAreDeterministicAndIndependentOfChunking) {
  const SynthConfig s = scenario_synth();
  const SynthOutput traffic = generate(s);
  IqConfig cfg = shaped(IqConfig{});
  cfg.pulse_edge_sigma_sd_us = 0.02;
  cfg.pulse_chirp_sd_rad = 0.2;
  cfg.pulse_amp_jitter = 0.06;
  cfg.pulse_phase_jitter_rad = 0.06;
  cfg.diffuse_echoes = 8;
  cfg.diffuse_power_db = -15;
  cfg.modeac_fruit_hz = 2000;
  const IqPlan plan = plan_iq(s, traffic, cfg);
  const auto forward = render_all(plan, cfg);
  std::vector<float> backward(forward.size());
  std::vector<float> chunk(2 * kIqChunkSamples);
  const std::uint64_t chunks = (plan.total_samples + kIqChunkSamples - 1) / kIqChunkSamples;
  ASSERT_GT(chunks, 2u);
  for (std::uint64_t c = chunks; c-- > 0;) {
    const std::size_t n = render_iq_chunk(plan, cfg, c, chunk.data());
    std::memcpy(backward.data() + 2 * c * kIqChunkSamples, chunk.data(), 2 * n * sizeof(float));
  }
  EXPECT_EQ(0, std::memcmp(forward.data(), backward.data(), forward.size() * sizeof(float)));
  const auto again = render_all(plan_iq(s, traffic, cfg), cfg);
  EXPECT_EQ(0, std::memcmp(forward.data(), again.data(), forward.size() * sizeof(float)));
  const std::string meta = sigmf_meta(s, cfg, plan);
  EXPECT_NE(meta.find("\"pulse_shape\": {\"edge_sigma_us\": 0.1000"), std::string::npos);
  EXPECT_NE(meta.find("\"diffuse_multipath\": {\"echoes\": 8"), std::string::npos);
  // The truth is the same as without the models (only the samples change).
  IqConfig plain = cfg;
  plain = IqConfig{};
  plain.pulse_amp_jitter = 0.06;
  plain.pulse_phase_jitter_rad = 0.06;
  plain.modeac_fruit_hz = 2000;
  const IqPlan p0 = plan_iq(s, traffic, plain);
  ASSERT_EQ(p0.messages.size(), plan.messages.size());
  for (std::size_t i = 0; i < p0.messages.size(); ++i) {
    EXPECT_EQ(p0.messages[i].sample_pos, plan.messages[i].sample_pos);
    EXPECT_EQ(p0.messages[i].snr_db, plan.messages[i].snr_db);
  }
}

TEST(IqShape, ConfigValidation) {
  std::string why;
  auto bad = [&](auto mutate) {
    IqConfig c;
    mutate(c);
    return !validate_iq_config(c, &why) && !why.empty();
  };
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_edge_sigma_us = -0.01; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_edge_sigma_us = 0.31; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_width_error_us = 0.25; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_droop_per_us = 0.6; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_chirp_rad = 4; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_chirp_us = 0; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_edge_sigma_sd_us = 0.06; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_width_error_sd_us = -0.01; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_droop_sd_per_us = 0.3; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.pulse_chirp_sd_rad = 1.5; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.diffuse_echoes = -1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.diffuse_echoes = kMaxDiffuseEchoes + 1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.diffuse_power_db = 1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.diffuse_decay_us = 0; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.diffuse_min_delay_us = -1; }));
  EXPECT_TRUE(bad([](IqConfig& c) { c.diffuse_doppler_hz = std::nan(""); }));
  IqConfig ok = shaped(IqConfig{});
  ok.pulse_edge_sigma_us = 0.13;
  ok.diffuse_echoes = kMaxDiffuseEchoes;
  EXPECT_TRUE(validate_iq_config(ok, &why)) << why;
}

}  // namespace
