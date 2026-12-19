#include "adsb/sim/synth.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iterator>
#include <numbers>
#include <set>

#include "adsb/common/portable_math.hpp"
#include "adsb/common/rng.hpp"
#include "adsb/modes/cpr.hpp"
#include "adsb/modes/encoder.hpp"

namespace adsb::sim {

namespace {

using modes::Frame;

constexpr double kDeg = std::numbers::pi / 180.0;
constexpr double kNmPerDegLat = 60.0;
constexpr double kMetersPerNm = 1852.0;
constexpr double kSpeedOfLight = 299'792'458.0;  // m/s

double distance_nm(double lat1, double lon1, double lat2, double lon2) {
  const double dlat = (lat2 - lat1) * kDeg;
  const double dlon = (lon2 - lon1) * kDeg;
  const double h = std::sin(dlat / 2) * std::sin(dlat / 2) +
                   std::cos(lat1 * kDeg) * std::cos(lat2 * kDeg) * std::sin(dlon / 2) *
                       std::sin(dlon / 2);
  return 2.0 * 3440.065 * std::asin(std::sqrt(std::min(1.0, h)));
}

double wrap360(double d) {
  d = std::fmod(d, 360.0);
  return d < 0 ? d + 360.0 : d;
}

enum class Kind : std::uint8_t {
  kPosition, kVelocity, kIdent, kDf11, kDf4, kDf5, kOpStatus,
  // SynthConfig::mix only (never scheduled otherwise):
  kDf0, kDf16, kDf11Reply, kDf11Iid, kDf20, kDf21, kTargetState, kStatus,
};
constexpr int kKinds = 15;
constexpr int kLegacyKinds = 7;
constexpr double kNever = 1e18;

// Spread of the DF0 rate between aircraft: deciles of (aircraft's DF0 /
// DF17 rate) over the fleet mean, pooled over three evening captures (106
// aircraft with >= 1 DF17/s), top decile capped at 4; mean 1.0.
constexpr double kAcasSpread[11] = {0.0, 0.05, 0.17, 0.27, 0.48, 0.75, 1.05, 1.37, 1.64, 2.23, 4.0};

// Comm-B MB fields seen in real DF20/21 replies: BDS 1,0 (most common value
// on the Chicago captures) and empty.
constexpr std::uint64_t kBds10 = 0x10020A80E00000;

// Position encodings and the NIC each means (DO-260B Tables 2-14 / 2-15 and
// their DO-260 / DO-260A readings). Written independently of
// modes::position_nic, which the decoder uses: tests compare the two.
struct NicRow {
  std::uint8_t version;
  bool surface;
  std::uint8_t tc;
  bool a, b, c;
  std::uint8_t nic;
};
constexpr NicRow kNicRows[] = {
    // version 2, airborne (b = NIC-B)
    {2, false, 9, 0, 0, 0, 11}, {2, false, 10, 0, 0, 0, 10}, {2, false, 11, 1, 1, 0, 9},
    {2, false, 11, 0, 0, 0, 8}, {2, false, 12, 0, 0, 0, 7}, {2, false, 13, 0, 1, 0, 6},
    {2, false, 13, 0, 0, 0, 6}, {2, false, 14, 0, 0, 0, 5}, {2, false, 15, 0, 0, 0, 4},
    {2, false, 16, 1, 1, 0, 3}, {2, false, 16, 0, 0, 0, 2}, {2, false, 17, 0, 0, 0, 1},
    {2, false, 18, 0, 0, 0, 0}, {2, false, 20, 0, 0, 0, 11}, {2, false, 21, 0, 0, 0, 10},
    // version 2, surface (c = NIC-C)
    {2, true, 5, 0, 0, 0, 11}, {2, true, 6, 0, 0, 0, 10}, {2, true, 7, 1, 0, 0, 9},
    {2, true, 7, 0, 0, 0, 8}, {2, true, 8, 1, 0, 1, 7}, {2, true, 8, 1, 0, 0, 6},
    {2, true, 8, 0, 0, 1, 6}, {2, true, 8, 0, 0, 0, 0},
    // version 1 (one NIC supplement, sent in TC 31 as NIC-A)
    {1, false, 9, 0, 0, 0, 11}, {1, false, 11, 1, 0, 0, 9}, {1, false, 11, 0, 0, 0, 8},
    {1, false, 13, 0, 0, 0, 6}, {1, false, 17, 0, 0, 0, 1}, {1, true, 6, 0, 0, 0, 10},
    {1, true, 7, 1, 0, 0, 9}, {1, true, 7, 0, 0, 0, 8},
    // version 0 (NUCp era: the containment radius of the type code)
    {0, false, 9, 0, 0, 0, 11}, {0, false, 11, 0, 0, 0, 8}, {0, false, 12, 0, 0, 0, 7},
    {0, false, 14, 0, 0, 0, 5}, {0, false, 18, 0, 0, 0, 0}, {0, true, 5, 0, 0, 0, 11},
    {0, true, 7, 0, 0, 0, 8}, {0, true, 8, 0, 0, 0, 0},
};

void assign_avionics(const SynthConfig& cfg, AircraftInfo& info) {
  // Own stream per aircraft, so spawning draws nothing extra from the aircraft streams.
  Rng r(cfg.seed * 0x9E3779B97F4A7C15ULL ^ (std::uint64_t{info.icao} << 8) ^ 0xA710);
  info.adsb_version = static_cast<std::uint8_t>(r.below(3));
  const NicRow* rows[std::size(kNicRows)];
  std::size_t n = 0;
  for (const NicRow& row : kNicRows) {
    if (row.version == info.adsb_version && row.surface == info.on_ground) rows[n++] = &row;
  }
  const NicRow& row = *rows[r.below(n)];
  info.position_tc = row.tc;
  info.nic_a = row.a;
  info.nic_b = row.b;
  info.nic_c = row.c;
  info.nic = row.nic;
  info.heading_true_north = info.adsb_version >= 1 && r.chance(0.3);
  info.airspeed_velocity = !info.on_ground && r.chance(cfg.airspeed_fraction);
  info.airspeed_true = r.chance(0.5);
}

struct Aircraft {
  AircraftInfo info;
  Rng rng{1};
  // State.
  double lat = 0, lon = 0;
  double alt_ft = 0;
  double gs_kt = 0;
  double track_deg = 0;
  double vr_fpm = 0;
  double turn_rate_dps = 0;  // degrees per second
  bool odd_next = false;
  double t = 0;              // seconds since start, time of `state`
  // Next transmit time per message kind (seconds since start).
  double next[kKinds] = {};
  // Avionics (SynthConfig::avionics): fixed offsets of heading from track
  // (wind correction) and of true airspeed from ground speed (wind).
  double crab_deg = 0;
  double wind_kt = 0;
  // SynthConfig::mix: own stream for every draw the mix adds, and the ME of
  // the last position squitter (the position register a DF16 reply reads).
  Rng mix{1};
  std::uint8_t last_position_me[7] = {};
  bool has_position_me = false;
};

double true_heading(const Aircraft& a) { return wrap360(a.track_deg + a.crab_deg); }
double reported_airspeed(const Aircraft& a) {
  const double tas = std::max(60.0, a.gs_kt + a.wind_kt);
  // IAS falls with altitude (density); a rough 2% per 1,000 ft.
  return a.info.airspeed_true ? tas : tas / (1.0 + 0.02 * a.alt_ft / 1000.0);
}

void advance(Aircraft& a, double to_t) {
  const double dt = to_t - a.t;
  if (dt <= 0) return;
  // Integrate in <= 1 s steps so turns stay smooth.
  double remaining = dt;
  while (remaining > 0) {
    const double step = std::min(1.0, remaining);
    const double mid_track = a.track_deg + a.turn_rate_dps * step / 2;
    const double d_nm = a.gs_kt * step / 3600.0;
    a.lat += d_nm * std::cos(mid_track * kDeg) / kNmPerDegLat;
    a.lon += d_nm * std::sin(mid_track * kDeg) / (kNmPerDegLat * std::cos(a.lat * kDeg));
    if (a.lon >= 180.0) a.lon -= 360.0;
    if (a.lon < -180.0) a.lon += 360.0;
    a.track_deg = wrap360(a.track_deg + a.turn_rate_dps * step);
    if (!a.info.on_ground) {
      a.alt_ft += a.vr_fpm * step / 60.0;
      // Level off at sensible limits.
      if (a.alt_ft > 41'000) { a.alt_ft = 41'000; a.vr_fpm = 0; }
      if (a.alt_ft < 1'500) { a.alt_ft = 1'500; a.vr_fpm = 0; }
    }
    remaining -= step;
  }
  a.t = to_t;
}

double interval(Rng& rng, Kind k, double surveillance_rate_hz) {
  switch (k) {
    case Kind::kPosition: return rng.uniform(0.4, 0.6);
    case Kind::kVelocity: return rng.uniform(0.4, 0.6);
    case Kind::kIdent: return rng.uniform(4.8, 5.2);
    case Kind::kDf11: return rng.uniform(0.8, 1.2);
    case Kind::kDf4:
    case Kind::kDf5: return surveillance_rate_hz > 0 ? rng.uniform(0.5, 1.5) / surveillance_rate_hz : 1e18;
    case Kind::kOpStatus: return rng.uniform(2.4, 2.6);
    default: break;  // mix kinds are never scheduled without the mix
  }
  return 1e18;
}

std::uint32_t unique_icao(Rng& rng, std::set<std::uint32_t>& used) {
  for (;;) {
    // US civil block (A00001..ADF7C7) for realism.
    const auto icao = static_cast<std::uint32_t>(0xA00001 + rng.below(0xADF7C7 - 0xA00001));
    if (used.insert(icao).second) return icao;
  }
}

void make_callsign(Rng& rng, char out[8]) {
  static constexpr const char* kAirlines[] = {"AAL", "UAL", "DAL", "SWA", "ENY", "SKW", "FDX", "UPS", "JBU", "ASA"};
  std::memset(out, ' ', 8);
  const char* al = kAirlines[rng.below(std::size(kAirlines))];
  std::memcpy(out, al, 3);
  const auto num = 1 + rng.below(9999);
  char digits[8];
  const int n = std::snprintf(digits, sizeof digits, "%llu", static_cast<unsigned long long>(num));
  std::memcpy(out + 3, digits, static_cast<std::size_t>(n));
}

std::uint16_t random_squawk(Rng& rng) {
  for (;;) {
    std::uint16_t s = 0;
    for (int i = 0; i < 4; ++i) s = static_cast<std::uint16_t>((std::uint64_t{s} << 4) | rng.below(8));
    if (s != 0x7500 && s != 0x7600 && s != 0x7700) return s;
  }
}

bool stationary(const Aircraft& a) { return a.info.on_ground && a.gs_kt < 0.5; }

// Exponential gap of a Poisson process (portable log: same bits everywhere).
double poisson_gap(Rng& r, double rate_hz) {
  if (!(rate_hz > 0.0)) return kNever;
  return -pm::log(1.0 - r.uniform()) / rate_hz;
}

// Next interval of kind `k` with the mix on; every draw from a.mix.
double mix_interval(Aircraft& a, Kind k, const SynthConfig& cfg) {
  const SynthConfig::TrafficMix& m = cfg.mix;
  Rng& r = a.mix;
  const bool replies = a.info.mode_s_replies;
  const double acas = a.info.acas_rate_factor;
  switch (k) {
    case Kind::kPosition:
      if (a.info.adsr) return r.uniform(0.9, 1.1);
      return stationary(a) ? r.uniform(4.8, 5.2) : r.uniform(0.4, 0.6);
    case Kind::kVelocity: return a.info.adsr ? r.uniform(0.9, 1.1) : r.uniform(0.4, 0.6);
    case Kind::kIdent: return stationary(a) ? r.uniform(9.8, 10.2) : r.uniform(4.8, 5.2);
    case Kind::kDf11: return r.uniform(0.8, 1.2);
    case Kind::kOpStatus: return stationary(a) ? r.uniform(4.8, 5.2) : r.uniform(2.4, 2.6);
    case Kind::kTargetState: return r.uniform(1.2, 1.3);
    case Kind::kStatus: return r.uniform(4.8, 5.2);
    case Kind::kDf0: return replies ? poisson_gap(r, m.df0_hz * acas) : kNever;
    case Kind::kDf16: return replies ? poisson_gap(r, m.df16_hz * acas) : kNever;
    case Kind::kDf4: return replies ? poisson_gap(r, m.df4_hz) : kNever;
    case Kind::kDf5: return replies ? poisson_gap(r, m.df5_hz) : kNever;
    case Kind::kDf20: return replies ? poisson_gap(r, m.df20_hz) : kNever;
    case Kind::kDf21: return replies ? poisson_gap(r, m.df21_hz) : kNever;
    case Kind::kDf11Reply: return replies ? poisson_gap(r, m.df11_reply_hz) : kNever;
    case Kind::kDf11Iid: return replies ? poisson_gap(r, m.df11_iid_hz) : kNever;
  }
  return kNever;
}

bool is_reply(Kind k) {
  return k == Kind::kDf0 || k == Kind::kDf16 || k == Kind::kDf4 || k == Kind::kDf5 || k == Kind::kDf20 ||
         k == Kind::kDf21 || k == Kind::kDf11Reply || k == Kind::kDf11Iid;
}

double next_interval(Aircraft& a, Kind k, const SynthConfig& cfg) {
  if (cfg.mix.enabled) return mix_interval(a, k, cfg);
  return interval(a.rng, k, cfg.surveillance_rate_hz);
}

// Mix setup, after every draw spawn() makes without the mix: ACAS class and
// rate, ADS-R, and a new schedule from the aircraft's own mix stream.
void setup_mix(const SynthConfig& cfg, Aircraft& a) {
  const SynthConfig::TrafficMix& m = cfg.mix;
  a.mix = Rng(cfg.seed * std::uint64_t{0x2545F4914F6CDD1D} ^ (std::uint64_t{a.info.icao} << 4) ^ 0x3A1C);
  Rng& r = a.mix;
  AircraftInfo& info = a.info;
  // RI of the non-acquisition DF0 replies on the Nov 30 capture: 3
  // (vertical RAs) 0.84, 2 (RAs inhibited) 0.13, 0 (no ACAS) 0.03;
  // acquisition replies (RI 8-14) are chosen per reply.
  const double u = r.uniform();
  info.acas_ri = u < 0.84 ? 3 : u < 0.97 ? 2 : 0;
  double factor = 1.0;
  if (m.acas_spread) {
    const double q = r.uniform() * 10.0;
    const auto i = static_cast<int>(q);
    factor = kAcasSpread[i] + (kAcasSpread[i + 1] - kAcasSpread[i]) * (q - i);
  }
  if (info.on_ground) factor *= m.ground_acas_factor;
  info.acas_rate_factor = factor;
  info.adsr = !info.on_ground && r.chance(m.adsr_fraction);
  info.mode_s_replies = !info.adsr || r.chance(0.4);
  if (info.adsr) {
    info.nic_b = false;  // ME bit 8 is the IMF flag in DF18 CF 6 (0 = ICAO address)
    info.airspeed_velocity = false;
  }
  if (!cfg.avionics) {
    info.adsb_version = 2;
    info.nic = 8;  // TC 11 / TC 7 with every supplement 0 (kNicRows)
  }
  // Fresh schedule (the legacy kinds' first times were drawn from a.rng;
  // they are redrawn here so the mix cadences apply from the start).
  for (int k = 0; k < kKinds; ++k) {
    const auto kind = static_cast<Kind>(k);
    const double gap = mix_interval(a, kind, cfg);
    // Poisson kinds are memoryless: the first gap is a gap. Periodic kinds
    // start at a random phase.
    a.next[k] = gap >= kNever || is_reply(kind) ? gap : r.uniform(0.0, gap);
  }
  auto never = [&](Kind k) { a.next[static_cast<int>(k)] = kNever; };
  const bool v2 = info.adsb_version == 2, v1 = info.adsb_version >= 1;
  if (info.adsr) {
    never(Kind::kDf11);
    never(Kind::kOpStatus);
    never(Kind::kTargetState);
    never(Kind::kStatus);
  }
  if (!v1) {
    never(Kind::kOpStatus);
    never(Kind::kStatus);
  }
  if (!v2 || info.on_ground) never(Kind::kTargetState);
}

Aircraft spawn(const SynthConfig& cfg, Rng& master, std::set<std::uint32_t>& used, int index) {
  Aircraft a;
  a.rng = master.fork(static_cast<std::uint64_t>(index) + 1);
  Rng& r = a.rng;
  a.info.icao = unique_icao(r, used);
  make_callsign(r, a.info.callsign);
  a.info.squawk = random_squawk(r);
  a.info.on_ground = r.chance(cfg.ground_fraction);

  if (a.info.on_ground) {
    // Taxiing within ~2 NM of the receiver (an airport).
    const double bearing = r.uniform(0, 360);
    const double dist = r.uniform(0.1, 2.0);
    a.lat = cfg.receiver_lat + dist * std::cos(bearing * kDeg) / kNmPerDegLat;
    a.lon = cfg.receiver_lon + dist * std::sin(bearing * kDeg) / (kNmPerDegLat * std::cos(cfg.receiver_lat * kDeg));
    a.alt_ft = 0;
    a.gs_kt = r.chance(0.3) ? 0.0 : r.uniform(3, 30);
    a.track_deg = r.uniform(0, 360);
    a.info.category = 0xA3;
  } else {
    // Uniform over the coverage disk (sqrt for area-uniform radius).
    const double bearing = r.uniform(0, 360);
    const double dist = cfg.max_range_nm * std::sqrt(r.uniform()) * 0.95;
    a.lat = cfg.receiver_lat + dist * std::cos(bearing * kDeg) / kNmPerDegLat;
    a.lon = cfg.receiver_lon + dist * std::sin(bearing * kDeg) / (kNmPerDegLat * std::cos(cfg.receiver_lat * kDeg));
    a.alt_ft = r.uniform(3'000, 40'000);
    a.gs_kt = r.uniform(140, 520);
    a.track_deg = r.uniform(0, 360);
    if (r.chance(cfg.climb_fraction)) a.vr_fpm = (r.chance(0.5) ? 1 : -1) * r.uniform(500, 3000);
    if (r.chance(cfg.turn_fraction)) a.turn_rate_dps = (r.chance(0.5) ? 1 : -1) * r.uniform(0.5, 3.0);
    static constexpr std::uint8_t kCats[] = {0xA1, 0xA2, 0xA3, 0xA3, 0xA3, 0xA5, 0xA7};
    a.info.category = kCats[r.below(std::size(kCats))];
  }
  // Stagger first transmissions so aircraft are not phase-locked.
  for (int k = 0; k < 6; ++k) {
    a.next[k] = r.uniform(0, interval(r, static_cast<Kind>(k), cfg.surveillance_rate_hz));
  }
  a.next[static_cast<int>(Kind::kOpStatus)] = 1e18;
  if (cfg.avionics) {
    assign_avionics(cfg, a.info);
    Rng av(cfg.seed * 0xD1B54A32D192ED03ULL ^ a.info.icao);
    a.crab_deg = av.uniform(-10.0, 10.0);
    a.wind_kt = av.uniform(-60.0, 60.0);
    // Version 0 has no operational status message.
    if (a.info.adsb_version >= 1) a.next[static_cast<int>(Kind::kOpStatus)] = av.uniform(0.0, 2.5);
  } else {
    a.info.position_tc = a.info.on_ground ? 7 : 11;
  }
  for (int k = kLegacyKinds; k < kKinds; ++k) a.next[k] = kNever;
  if (cfg.mix.enabled) setup_mix(cfg, a);
  if (!cfg.df11_squitters) a.next[static_cast<int>(Kind::kDf11)] = 1e18;
  if (a.info.on_ground) a.next[static_cast<int>(Kind::kVelocity)] = 1e18;  // surface msg carries speed
  return a;
}

// ACAS sensitivity level by altitude (TCAS II: SL 2 below 1,000 ft AGL or
// TA only, then 3, 4, 5, 6, 7 from 1,000, 2,350, 5,000, 10,000 and 20,000
// ft; the receiver's field elevation is ignored).
unsigned acas_sl(const AircraftInfo& info, double alt_ft) {
  if (info.acas_ri == 0) return 0;
  if (info.acas_ri == 2 || info.on_ground || alt_ft < 1'000) return 2;
  if (alt_ft < 2'350) return 3;
  if (alt_ft < 5'000) return 4;
  if (alt_ft < 10'000) return 5;
  if (alt_ft < 20'000) return 6;
  return 7;
}

// RI of an acquisition reply: maximum airspeed class.
unsigned airspeed_ri(double kt) {
  if (kt <= 75) return 9;
  if (kt <= 150) return 10;
  if (kt <= 300) return 11;
  if (kt <= 600) return 12;
  return 13;
}

Frame build_mix_frame(Aircraft& a, Kind k, const std::uint8_t* radar_iid, int radars);

Frame build_frame(Aircraft& a, Kind k, bool odd, const std::uint8_t* radar_iid, int radars) {
  const std::uint32_t icao = a.info.icao;
  const auto alt = static_cast<std::int32_t>(std::lround(a.alt_ft));
  if (static_cast<int>(k) >= kLegacyKinds) return build_mix_frame(a, k, radar_iid, radars);
  if (a.info.adsr && (k == Kind::kPosition || k == Kind::kVelocity || k == Kind::kIdent)) {
    // ADS-R: the DF17 message rebroadcast as DF18 CF 6.
    a.info.adsr = false;
    const Frame f = build_frame(a, k, odd, radar_iid, radars);
    a.info.adsr = true;
    return modes::as_df18(f, 6);
  }
  switch (k) {
    case Kind::kPosition: {
      const auto cpr = modes::cpr_encode(a.lat, a.lon, odd, a.info.on_ground);
      if (a.info.on_ground) {
        return modes::encode_surface_position(icao, a.gs_kt, a.gs_kt > 0.5 ? a.track_deg : -1.0, cpr,
                                              a.info.position_tc);
      }
      return modes::encode_airborne_position(icao, alt, cpr, a.info.position_tc, 5, a.info.nic_b);
    }
    case Kind::kOpStatus: {
      modes::OperationalStatus os;
      os.surface = a.info.on_ground;
      os.version = a.info.adsb_version;
      os.nic_supplement_a = a.info.nic_a;
      os.nic_supplement_c = a.info.nic_c;
      os.nac_p = a.info.nic >= 8 ? 9 : 7;
      os.sil = 3;
      os.heading_true_north = a.info.heading_true_north;
      return modes::encode_operational_status(icao, os, a.info.on_ground ? 4u : 5u);
    }
    case Kind::kVelocity: {
      if (a.info.airspeed_velocity) {
        return modes::encode_airspeed_heading(icao, true_heading(a), reported_airspeed(a), a.info.airspeed_true,
                                              static_cast<std::int32_t>(std::lround(a.vr_fpm)));
      }
      const double e = a.gs_kt * std::sin(a.track_deg * kDeg);
      const double n = a.gs_kt * std::cos(a.track_deg * kDeg);
      return modes::encode_velocity(icao, e, n, static_cast<std::int32_t>(std::lround(a.vr_fpm)));
    }
    case Kind::kIdent:
      return modes::encode_identification(icao, a.info.callsign, a.info.category,
                                          a.info.on_ground ? 4u : 5u);
    case Kind::kDf11:
      return modes::encode_df11(icao, a.info.on_ground ? 4u : 5u);
    case Kind::kDf4:
      return modes::encode_df4(icao, alt, a.info.on_ground ? 1u : 0u);
    case Kind::kDf5:
      return modes::encode_df5(icao, a.info.squawk, a.info.on_ground ? 1u : 0u);
    default: break;
  }
  return {};
}

Frame build_mix_frame(Aircraft& a, Kind k, const std::uint8_t* radar_iid, int radars) {
  const std::uint32_t icao = a.info.icao;
  const auto alt = static_cast<std::int32_t>(std::lround(a.alt_ft));
  const unsigned ca = a.info.on_ground ? 4u : 5u;
  const unsigned fs = a.info.on_ground ? 1u : 0u;
  switch (k) {
    case Kind::kDf0: {
      // ~7% of real DF0 replies answer an acquisition interrogation: RI =
      // airspeed class. CC 1 on 99% of them.
      const unsigned ri = a.mix.chance(0.07) ? airspeed_ri(a.gs_kt) : a.info.acas_ri;
      return modes::encode_df0(icao, alt, a.info.on_ground, acas_sl(a.info, a.alt_ft), ri, true);
    }
    case Kind::kDf16: {
      // MV = the airborne (or surface) position register, BDS 0,5, as
      // hybrid surveillance reads it: the last position squitter's ME.
      if (a.has_position_me) {
        return modes::encode_df16(icao, alt, a.info.on_ground, acas_sl(a.info, a.alt_ft), a.info.acas_ri,
                                  a.last_position_me);
      }
      const auto cpr = modes::cpr_encode(a.lat, a.lon, !a.odd_next, a.info.on_ground);
      const Frame pos = a.info.on_ground
                            ? modes::encode_surface_position(icao, a.gs_kt, a.gs_kt > 0.5 ? a.track_deg : -1.0, cpr,
                                                             a.info.position_tc)
                            : modes::encode_airborne_position(icao, alt, cpr, a.info.position_tc, 5, a.info.nic_b);
      return modes::encode_df16(icao, alt, a.info.on_ground, acas_sl(a.info, a.alt_ft), a.info.acas_ri, pos.bytes + 4);
    }
    case Kind::kDf11Reply:
      return modes::encode_df11(icao, ca, 0);
    case Kind::kDf11Iid:
      return modes::encode_df11(icao, ca, radar_iid[a.mix.below(static_cast<std::uint64_t>(radars))]);
    case Kind::kDf20:
    case Kind::kDf21: {
      const double u = a.mix.uniform();
      const std::uint64_t mb = u < 0.4 ? kBds10 : u < 0.65 ? modes::comm_b_bds20(a.info.callsign) : 0;
      return k == Kind::kDf20 ? modes::encode_df20(icao, alt, mb, fs) : modes::encode_df21(icao, a.info.squawk, mb, fs);
    }
    case Kind::kTargetState: {
      modes::TargetState ts;
      ts.valid = modes::TargetState::kAltitude | modes::TargetState::kBaro | modes::TargetState::kHeading |
                 modes::TargetState::kModes;
      // Selected altitude: the level it holds, or 2,000 ft past the next
      // thousand in the direction it climbs or descends.
      double sel = std::round(a.alt_ft / 100.0) * 100.0;
      if (a.vr_fpm > 0) sel = std::ceil(a.alt_ft / 1000.0) * 1000.0 + 2000.0;
      if (a.vr_fpm < 0) sel = std::max(2000.0, std::floor(a.alt_ft / 1000.0) * 1000.0 - 2000.0);
      ts.selected_altitude_ft = static_cast<std::int32_t>(sel);
      ts.baro_setting_hpa = 1012.8f;
      ts.selected_heading_deg = static_cast<float>(a.track_deg);
      ts.autopilot = true;
      ts.vnav = a.vr_fpm != 0.0;
      ts.altitude_hold = a.vr_fpm == 0.0;
      ts.lnav = true;
      ts.tcas_operational = a.info.acas_ri == 3;
      ts.nac_p = a.info.nic >= 8 ? 9 : 7;  // as the operational status says
      ts.nic_baro = true;
      ts.sil = 3;
      return modes::encode_target_state(icao, ts, ca);
    }
    case Kind::kStatus:
      return modes::encode_aircraft_status(icao, 0, a.info.squawk, ca);
    default: break;
  }
  return {};
}

}  // namespace

record::RecordingInfo recording_info(const SynthConfig& cfg) {
  record::RecordingInfo info;
  info.radio_clock_hz = record::kBeastClockHz;
  info.has_receiver_position = true;
  info.receiver_lat = cfg.receiver_lat;
  info.receiver_lon = cfg.receiver_lon;
  info.receiver_alt_m = cfg.receiver_alt_m;
  info.source = "synthetic";
  return info;
}

SynthOutput generate(const SynthConfig& cfg) {
  SynthOutput out;
  Rng master(cfg.seed);
  Rng reception = master.fork(0xBEEF);
  std::set<std::uint32_t> used;

  // Scene radars' II codes (mix only; own stream).
  std::uint8_t radar_iid[15] = {};
  const int radars = std::clamp(cfg.mix.radars, 1, 15);
  if (cfg.mix.enabled) {
    Rng rr(cfg.seed ^ std::uint64_t{0x11C0DE5EED});
    std::uint8_t pool[15];
    for (int i = 0; i < 15; ++i) pool[i] = static_cast<std::uint8_t>(i + 1);
    for (int i = 0; i < radars; ++i) {  // partial Fisher-Yates
      const auto j = static_cast<int>(static_cast<std::uint64_t>(i) + rr.below(static_cast<std::uint64_t>(15 - i)));
      std::swap(pool[i], pool[j]);
      radar_iid[i] = pool[i];
    }
  }

  std::vector<Aircraft> fleet;
  fleet.reserve(static_cast<std::size_t>(cfg.aircraft));
  for (int i = 0; i < cfg.aircraft; ++i) fleet.push_back(spawn(cfg, master, used, i));
  for (const auto& a : fleet) out.aircraft.push_back(a.info);

  const int lines = std::clamp(cfg.lines, 1, 2);
  // Per-line clock offsets (random, as with two unsynchronized dongles).
  std::uint64_t clock_offset[2];
  for (auto& off : clock_offset) off = reception.below(std::uint64_t{1} << 40);

  for (auto& a : fleet) {
    for (;;) {
      // Next event for this aircraft.
      int kind = 0;
      for (int k = 1; k < kKinds; ++k) {
        if (a.next[k] < a.next[kind]) kind = k;
      }
      const double t = a.next[kind];
      if (t >= cfg.duration_s) break;
      const auto k = static_cast<Kind>(kind);
      a.next[kind] = t + next_interval(a, k, cfg);
      advance(a, t);

      const bool odd = a.odd_next;
      if (k == Kind::kPosition) a.odd_next = !a.odd_next;
      const Frame f = build_frame(a, k, odd, radar_iid, radars);
      if (k == Kind::kPosition && cfg.mix.enabled) {
        std::memcpy(a.last_position_me, f.bytes + 4, 7);
        a.has_position_me = true;
      }
      const auto tx_ns = cfg.start_rx_ns + static_cast<std::uint64_t>(std::llround(t * 1e9));
      ++out.stats.transmitted;
      if (cfg.keep_transmissions) {
        Transmission tr;
        tr.tx_ns = tx_ns;
        tr.icao = a.info.icao;
        tr.len = f.len;
        std::memcpy(tr.bytes, f.bytes, f.len);
        tr.lat = a.lat;
        tr.lon = a.lon;
        tr.alt_ft = a.alt_ft;
        tr.ground_speed_kt = a.gs_kt;
        tr.track_deg = a.track_deg;
        tr.vertical_rate_fpm = a.vr_fpm;
        tr.on_ground = a.info.on_ground;
        out.transmissions.push_back(tr);
      }

      if (k == Kind::kPosition) {
        TruthPoint tp;
        tp.icao = a.info.icao;
        tp.tx_ns = tx_ns;
        tp.lat = a.lat;
        tp.lon = a.lon;
        tp.alt_ft = static_cast<std::int32_t>(std::lround(a.alt_ft));
        tp.ground_speed_kt = a.gs_kt;
        tp.track_deg = a.track_deg;
        tp.vertical_rate_fpm = static_cast<std::int32_t>(std::lround(a.vr_fpm));
        tp.on_ground = a.info.on_ground;
        tp.heading_deg = true_heading(a);
        tp.airspeed_kt = reported_airspeed(a);
        out.truth.push_back(tp);
      }

      const double range = distance_nm(cfg.receiver_lat, cfg.receiver_lon, a.lat, a.lon);
      const double prop_ns = range * kMetersPerNm / kSpeedOfLight * 1e9;
      for (int line = 0; line < lines; ++line) {
        // Reception decision for this line.
        double p_loss = 1.0;
        if (range <= cfg.max_range_nm) {
          const double frac = range / cfg.max_range_nm;
          p_loss = std::min(1.0, cfg.base_loss + cfg.range_loss * frac * frac);
        }
        if (a.rng.chance(p_loss)) {
          ++out.stats.lost;
          continue;
        }
        record::Record r;
        r.line = static_cast<std::uint8_t>(line);
        r.type = f.len == 14 ? '3' : '2';
        r.len = f.len;
        std::memcpy(r.payload, f.bytes, f.len);
        bool corrupted = false;
        if (a.rng.chance(cfg.corrupt_rate)) {
          const auto bit = a.rng.below(f.len * 8u);
          r.payload[bit / 8] ^= static_cast<std::uint8_t>(0x80u >> (bit % 8));
          corrupted = true;
        }
        const double latency_us = cfg.rx_latency_us + (line == 1 ? cfg.line_b_extra_latency_us : 0.0) +
                                   a.rng.uniform(0, cfg.rx_jitter_us);
        r.rx_ns = tx_ns + static_cast<std::uint64_t>(std::llround(prop_ns + latency_us * 1e3));
        // Radio clock: 12 MHz ticks of arrival time, with offset and drift.
        const double arrival_s = (static_cast<double>(tx_ns - cfg.start_rx_ns) + prop_ns) * 1e-9;
        const double ticks = arrival_s * 12e6 * (1.0 + cfg.line_drift_ppm[line] * 1e-6);
        r.radio_ts = (clock_offset[line] + static_cast<std::uint64_t>(std::llround(ticks))) &
                     0xFFFFFFFFFFFFULL;
        const double sig = 255.0 * std::clamp(1.0 - range / cfg.max_range_nm, 0.05, 1.0);
        r.signal = static_cast<std::uint8_t>(sig);
        const SynthConfig::Outage& o = cfg.outage[line];
        if (t >= o.start_s && t < o.end_s) {
          ++out.stats.outage;
          continue;
        }
        if (corrupted) ++out.stats.corrupted;  // counted only for frames in the output
        out.records.push_back(r);
        ++out.stats.received;
      }
    }
  }

  // Sort into arrival order. stable_sort keeps generation order for exact
  // ties, so the result is deterministic on every standard library.
  std::stable_sort(out.records.begin(), out.records.end(),
                   [](const record::Record& x, const record::Record& y) { return x.rx_ns < y.rx_ns; });
  std::stable_sort(out.truth.begin(), out.truth.end(),
                   [](const TruthPoint& x, const TruthPoint& y) { return x.tx_ns < y.tx_ns; });
  std::stable_sort(out.transmissions.begin(), out.transmissions.end(),
                   [](const Transmission& x, const Transmission& y) { return x.tx_ns < y.tx_ns; });
  return out;
}

}  // namespace adsb::sim

namespace adsb::sim {

bool validate_traffic_mix(const SynthConfig::TrafficMix& m, std::string* why) {
  auto fail = [&](const char* msg) {
    if (why) *why = msg;
    return false;
  };
  const double rates[] = {m.df0_hz, m.df16_hz, m.df4_hz, m.df5_hz, m.df20_hz, m.df21_hz, m.df11_reply_hz, m.df11_iid_hz};
  for (const double r : rates) {
    if (!(r >= 0.0 && r <= 1000.0)) return fail("traffic mix rates must be in [0, 1000] per second");
  }
  if (!(m.adsr_fraction >= 0.0 && m.adsr_fraction <= 1.0)) return fail("traffic mix adsr share must be in [0, 1]");
  if (!(m.ground_acas_factor >= 0.0 && m.ground_acas_factor <= 1.0)) {
    return fail("traffic mix ground-acas must be in [0, 1]");
  }
  if (m.radars < 1 || m.radars > 15) return fail("traffic mix radars must be 1-15");
  return true;
}

bool set_traffic_mix_option(SynthConfig::TrafficMix& m, std::string_view setting, std::string* why) {
  const auto eq = setting.find('=');
  auto fail = [&](const std::string& msg) {
    if (why) *why = msg;
    return false;
  };
  if (eq == std::string_view::npos || eq + 1 >= setting.size()) {
    return fail("traffic mix setting must be NAME=VALUE: " + std::string(setting));
  }
  const std::string name(setting.substr(0, eq));
  const std::string text(setting.substr(eq + 1));
  char* end = nullptr;
  const double v = std::strtod(text.c_str(), &end);
  if (end == text.c_str() || *end != '\0' || !std::isfinite(v)) {
    return fail("traffic mix " + name + ": not a number: " + text);
  }
  struct Field {
    const char* name;
    double SynthConfig::TrafficMix::*field;
  };
  static constexpr Field kFields[] = {
      {"df0", &SynthConfig::TrafficMix::df0_hz},       {"df16", &SynthConfig::TrafficMix::df16_hz},
      {"df4", &SynthConfig::TrafficMix::df4_hz},       {"df5", &SynthConfig::TrafficMix::df5_hz},
      {"df20", &SynthConfig::TrafficMix::df20_hz},     {"df21", &SynthConfig::TrafficMix::df21_hz},
      {"df11-reply", &SynthConfig::TrafficMix::df11_reply_hz},
      {"df11-iid", &SynthConfig::TrafficMix::df11_iid_hz},
      {"adsr", &SynthConfig::TrafficMix::adsr_fraction},
      {"ground-acas", &SynthConfig::TrafficMix::ground_acas_factor},
  };
  SynthConfig::TrafficMix next = m;
  bool found = false;
  for (const Field& f : kFields) {
    if (name == f.name) {
      next.*(f.field) = v;
      found = true;
    }
  }
  if (name == "radars" || name == "acas-spread") {
    if (v != std::floor(v) || v < 0 || v > 100) return fail("traffic mix " + name + " must be an integer");
    if (name == "radars") next.radars = static_cast<int>(v);
    else if (v > 1) return fail("traffic mix acas-spread must be 0 or 1");
    else next.acas_spread = v == 1;
    found = true;
  }
  if (!found) {
    return fail("unknown traffic mix setting " + name +
                " (df0, df16, df4, df5, df20, df21, df11-reply, df11-iid, radars, adsr, acas-spread, ground-acas)");
  }
  if (!validate_traffic_mix(next, why)) return false;
  m = next;
  return true;
}

std::string traffic_mix_json(const SynthConfig::TrafficMix& m) {
  char buf[512];
  std::snprintf(buf, sizeof buf,
                "{\"df0_hz\": %.4f, \"df16_hz\": %.4f, \"df4_hz\": %.4f, \"df5_hz\": %.4f, \"df20_hz\": %.4f, "
                "\"df21_hz\": %.4f, \"df11_reply_hz\": %.4f, \"df11_iid_hz\": %.4f, \"radars\": %d, "
                "\"adsr_fraction\": %.4f, \"acas_spread\": %s, \"ground_acas_factor\": %.4f}",
                m.df0_hz, m.df16_hz, m.df4_hz, m.df5_hz, m.df20_hz, m.df21_hz, m.df11_reply_hz, m.df11_iid_hz,
                m.radars, m.adsr_fraction, m.acas_spread ? "true" : "false", m.ground_acas_factor);
  return buf;
}

}  // namespace adsb::sim
