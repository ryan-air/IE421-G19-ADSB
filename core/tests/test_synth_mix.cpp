// Realistic message mix of the traffic generator (SynthConfig::mix) and the
// encoders it uses.

#include <gtest/gtest.h>

#include <cmath>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "adsb/modes/decoder.hpp"
#include "adsb/modes/encoder.hpp"
#include "adsb/sim/synth.hpp"
#include "test_util.hpp"

namespace {

using adsb::modes::DecodedMsg;
using adsb::modes::DecodeStatus;
using adsb::modes::Frame;
using adsb::sim::SynthConfig;
using adsb::sim::SynthOutput;
using adsb::test::hex;

std::vector<std::uint8_t> bytes_of(const Frame& f) { return {f.bytes, f.bytes + f.len}; }

DecodedMsg decode_vec(const std::vector<std::uint8_t>& v) {
  DecodedMsg m;
  (void)adsb::modes::decode(v.data(), v.size(), m);
  return m;
}

// Encoders reproduce real replies byte for byte (frames from the Chicago
// capture of 2026-11-30; Address/Parity addresses confirmed by the same
// aircraft's DF17 squitters) and pyModeS's TC 29 example.
TEST(MixEncoder, Df0ReproducesRealReplies) {
  struct Case {
    const char* frame;
    std::uint32_t icao;
    unsigned sl;
  };
  for (const Case c : {Case{"02A1843A994B55", 0xAC760D, 5}, Case{"02618232D116D1", 0xA08A1A, 3}}) {
    const auto real = hex(c.frame);
    const DecodedMsg m = decode_vec(real);
    ASSERT_EQ(m.df, 0);
    ASSERT_EQ(m.icao, c.icao);
    EXPECT_EQ(bytes_of(adsb::modes::encode_df0(c.icao, m.altitude_ft, false, c.sl, 3, true)), real) << c.frame;
  }
  // VS and CC land in bits 6 and 7, RI 8-14 decodes back as the same frame type.
  const Frame g = adsb::modes::encode_df0(0xABCDEF, 25'000, true, 2, 12, false);
  EXPECT_EQ(g.bytes[0], 0x04);
  const DecodedMsg m = decode_vec(bytes_of(g));
  EXPECT_EQ(m.icao, 0xABCDEFu);
  EXPECT_TRUE(m.on_ground);
  EXPECT_EQ(m.altitude_ft, 25'000);
  EXPECT_EQ((g.bytes[1] >> 5) & 7, 2);                          // SL
  EXPECT_EQ(((g.bytes[1] & 7) << 1) | (g.bytes[2] >> 7), 12);  // RI
}

TEST(MixEncoder, Df16ReproducesARealHybridSurveillanceReply) {
  const auto real = hex("80818395581D53CA728C5037E911");
  const DecodedMsg m = decode_vec(real);
  ASSERT_EQ(m.df, 16);
  ASSERT_EQ(m.icao, 0xAC7902u);
  const auto mv = hex("581D53CA728C50");
  EXPECT_EQ(bytes_of(adsb::modes::encode_df16(0xAC7902, m.altitude_ft, false, 4, 3, mv.data())), real);
}

TEST(MixEncoder, AircraftStatusReproducesRealSquitters) {
  for (const char* frame : {"8DA5A654E11B240000000070BCE6", "8CAC20A1E10E1800000000600977"}) {
    const auto real = hex(frame);
    const DecodedMsg m = decode_vec(real);
    ASSERT_EQ(m.tc, 28);
    ASSERT_TRUE(m.has(adsb::modes::kFieldSquawk));
    EXPECT_EQ(bytes_of(adsb::modes::encode_aircraft_status(m.icao, m.emergency, m.squawk, m.ca)), real) << frame;
  }
  // No code available: the field stays 0 and no squawk is decoded.
  const DecodedMsg m = decode_vec(bytes_of(adsb::modes::encode_aircraft_status(0xA00001, 5, 0)));
  EXPECT_EQ(m.emergency, 5);
  EXPECT_FALSE(m.has(adsb::modes::kFieldSquawk));
}

TEST(MixEncoder, TargetStateReproducesPublishedAndRealSquitters) {
  for (const char* frame : {"8DA05629EA21485CBF3F8CADAEEB", "8DA0B821EA178864015C087E5175",
                            "8DA76F87EA1788ACB13C084B2609"}) {
    const auto real = hex(frame);
    const DecodedMsg m = decode_vec(real);
    ASSERT_TRUE(m.has(adsb::modes::kFieldTargetState)) << frame;
    EXPECT_EQ(bytes_of(adsb::modes::encode_target_state(m.icao, m.target, m.ca)), real) << frame;
  }
}

TEST(MixEncoder, Df21AndBds20RoundTrip) {
  // BDS 2,0 of the published KLM1017 Comm-B reply.
  const auto klm = hex("A000083E202CC371C31DE0AA1CCF");
  std::uint64_t mb = 0;
  for (int i = 0; i < 7; ++i) mb = (mb << 8) | klm[4 + static_cast<std::size_t>(i)];
  EXPECT_EQ(adsb::modes::comm_b_bds20("KLM1017 "), mb);

  const Frame f = adsb::modes::encode_df21(0xA12345, 0x4521, mb, 1);
  const DecodedMsg m = decode_vec(bytes_of(f));
  EXPECT_EQ(m.df, 21);
  EXPECT_EQ(m.icao, 0xA12345u);
  EXPECT_EQ(m.squawk, 0x4521);
  EXPECT_TRUE(m.on_ground);
  EXPECT_EQ(std::string(m.comm_b.callsign, 8), "KLM1017 ");
}

TEST(MixEncoder, AsDf18KeepsTheMessageAndAddress) {
  const auto cpr = adsb::modes::cpr_encode(41.9, -87.7, true, false);
  const Frame df17 = adsb::modes::encode_airborne_position(0xA1B2C3, 12'000, cpr);
  const Frame df18 = adsb::modes::as_df18(df17, 6);
  DecodedMsg a, b;
  ASSERT_EQ(adsb::modes::decode(df17.bytes, 14, a), DecodeStatus::kOk);
  ASSERT_EQ(adsb::modes::decode(df18.bytes, 14, b), DecodeStatus::kOk);
  EXPECT_EQ(b.df, 18);
  EXPECT_EQ(b.ca, 6);
  EXPECT_EQ(b.icao, 0xA1B2C3u);
  EXPECT_FALSE(b.non_icao_address);
  EXPECT_EQ(b.altitude_ft, a.altitude_ft);
  EXPECT_EQ(b.cpr.lat, a.cpr.lat);
  EXPECT_EQ(0, std::memcmp(df17.bytes + 1, df18.bytes + 1, 10));
}

// ---------------------------------------------------------------------------

SynthConfig mix_config(int aircraft, double duration_s, std::uint64_t seed = 5) {
  SynthConfig c;
  c.seed = seed;
  c.aircraft = aircraft;
  c.duration_s = duration_s;
  c.keep_transmissions = true;
  c.mix.enabled = true;
  return c;
}

bool same_output(const SynthOutput& a, const SynthOutput& b) {
  if (a.records.size() != b.records.size() || a.transmissions.size() != b.transmissions.size()) return false;
  for (std::size_t i = 0; i < a.records.size(); ++i) {
    const auto& x = a.records[i];
    const auto& y = b.records[i];
    if (x.rx_ns != y.rx_ns || x.radio_ts != y.radio_ts || x.len != y.len || x.signal != y.signal ||
        x.line != y.line || std::memcmp(x.payload, y.payload, x.len) != 0) {
      return false;
    }
  }
  for (std::size_t i = 0; i < a.transmissions.size(); ++i) {
    const auto& x = a.transmissions[i];
    const auto& y = b.transmissions[i];
    if (x.tx_ns != y.tx_ns || x.icao != y.icao || std::memcmp(x.bytes, y.bytes, 14) != 0 || x.lat != y.lat) {
      return false;
    }
  }
  return true;
}

TEST(SynthMix, SettingsAreNotReadWhileTheMixIsOff) {
  SynthConfig a;
  a.aircraft = 40;
  a.duration_s = 20;
  a.keep_transmissions = true;
  SynthConfig b = a;
  b.mix.df0_hz = 99;
  b.mix.adsr_fraction = 1;
  b.mix.radars = 2;
  b.mix.acas_spread = false;
  const SynthOutput x = adsb::sim::generate(a);
  const SynthOutput y = adsb::sim::generate(b);
  EXPECT_TRUE(same_output(x, y));
  for (const auto& t : x.transmissions) {
    const unsigned df = t.bytes[0] >> 3u;
    EXPECT_TRUE(df == 4 || df == 5 || df == 11 || df == 17) << df;
  }
}

TEST(SynthMix, DeterministicForASeed) {
  const SynthConfig c = mix_config(60, 30);
  EXPECT_TRUE(same_output(adsb::sim::generate(c), adsb::sim::generate(c)));
  SynthConfig d = c;
  d.seed = 6;
  EXPECT_FALSE(same_output(adsb::sim::generate(c), adsb::sim::generate(d)));
}

// Per-aircraft transmit rates match the configured ones. ACAS spread off
// and no ground traffic, so every airborne non-ADS-R aircraft has the same
// expected rates; tolerances are > 4 sigma of the Poisson / schedule noise.
TEST(SynthMix, RatesMatchTheConfiguredMix) {
  SynthConfig c = mix_config(300, 120);
  c.ground_fraction = 0;
  c.mix.acas_spread = false;
  c.mix.df20_hz = 0.1;  // more events, tighter check
  const SynthOutput out = adsb::sim::generate(c);
  std::set<std::uint32_t> plain;  // airborne, not ADS-R
  std::size_t adsr = 0;
  for (const auto& a : out.aircraft) {
    if (a.adsr) ++adsr;
    else plain.insert(a.icao);
    EXPECT_EQ(a.adsb_version, 2);
    EXPECT_DOUBLE_EQ(a.acas_rate_factor, 1.0);
  }
  EXPECT_GE(adsr, 3u);   // 4% of 300 = 12 expected
  EXPECT_LE(adsr, 25u);
  std::map<std::string, double> count;
  std::set<unsigned> iids;
  for (const auto& t : out.transmissions) {
    if (plain.count(t.icao) == 0) continue;
    const unsigned df = t.bytes[0] >> 3u;
    std::string key = "DF" + std::to_string(df);
    if (df == 17) {
      const unsigned tc = t.bytes[4] >> 3u;
      key += tc >= 9 && tc <= 18 ? ".pos" : tc == 19 ? ".vel" : tc <= 4 ? ".id" : "." + std::to_string(tc);
    }
    if (df == 11) {
      DecodedMsg m;
      ASSERT_EQ(adsb::modes::decode(t.bytes, 7, m), DecodeStatus::kOk);
      const unsigned iid = m.syndrome & 0x7Fu;
      if (iid != 0) {
        key += ".iid";
        iids.insert(iid);
      }
    }
    count[key] += 1;
  }
  const double exposure = static_cast<double>(plain.size()) * c.duration_s;
  auto rate = [&](const char* k) { return count[k] / exposure; };
  auto near = [&](const char* k, double want, double rel) {
    EXPECT_NEAR(rate(k), want, want * rel) << k;
  };
  near("DF0", c.mix.df0_hz, 0.02);
  near("DF16", c.mix.df16_hz, 0.05);
  near("DF4", c.mix.df4_hz, 0.03);
  near("DF20", c.mix.df20_hz, 0.12);
  near("DF11", 1.0 + c.mix.df11_reply_hz, 0.03);  // squitter + II 0 replies
  near("DF11.iid", c.mix.df11_iid_hz, 0.05);
  near("DF17.pos", 2.0, 0.02);
  near("DF17.vel", 2.0, 0.02);
  near("DF17.id", 0.2, 0.05);
  near("DF17.29", 0.8, 0.03);
  near("DF17.28", 0.2, 0.05);
  near("DF17.31", 0.4, 0.03);
  // Rare formats: present, and not far off (Poisson counts of ~70 and ~7).
  EXPECT_NEAR(count["DF5"], c.mix.df5_hz * exposure, 5 * std::sqrt(c.mix.df5_hz * exposure));
  EXPECT_NEAR(count["DF21"], c.mix.df21_hz * exposure, 5 * std::sqrt(c.mix.df21_hz * exposure) + 1);
  EXPECT_EQ(count["DF18"], 0);
  EXPECT_EQ(iids.size(), static_cast<std::size_t>(c.mix.radars));
  for (const unsigned iid : iids) EXPECT_LE(iid, 15u);
}

TEST(SynthMix, AcasSpreadKeepsTheFleetMean) {
  SynthConfig c = mix_config(600, 60, 8);
  c.ground_fraction = 0;
  const SynthOutput out = adsb::sim::generate(c);
  double factor_sum = 0, lo = 1e9, hi = 0;
  std::set<std::uint32_t> replying;
  for (const auto& a : out.aircraft) {
    if (!a.mode_s_replies) continue;
    replying.insert(a.icao);
    factor_sum += a.acas_rate_factor;
    lo = std::min(lo, a.acas_rate_factor);
    hi = std::max(hi, a.acas_rate_factor);
  }
  const double n = static_cast<double>(replying.size());
  EXPECT_NEAR(factor_sum / n, 1.0, 0.1);
  EXPECT_LT(lo, 0.1);
  EXPECT_GT(hi, 2.5);
  double df0 = 0;
  for (const auto& t : out.transmissions) {
    if ((t.bytes[0] >> 3u) == 0 && replying.count(t.icao)) ++df0;
  }
  EXPECT_NEAR(df0 / (n * c.duration_s), c.mix.df0_hz * factor_sum / n, 0.03 * c.mix.df0_hz);
}

// Every new message decodes back to its aircraft with the right content.
TEST(SynthMix, NewMessagesDecodeBackToTheirAircraft) {
  SynthConfig c = mix_config(120, 60, 11);
  c.ground_fraction = 0.15;
  c.mix.adsr_fraction = 0.2;
  const SynthOutput out = adsb::sim::generate(c);
  std::map<std::uint32_t, adsb::sim::AircraftInfo> info;
  for (const auto& a : out.aircraft) info[a.icao] = a;
  std::map<unsigned, int> seen;
  int ground_df0 = 0, adsr_frames = 0;
  for (const auto& t : out.transmissions) {
    const adsb::sim::AircraftInfo& a = info.at(t.icao);
    DecodedMsg m;
    const DecodeStatus st = adsb::modes::decode(t.bytes, t.len, m);
    ASSERT_TRUE(st == DecodeStatus::kOk || st == DecodeStatus::kAddressParity);
    ASSERT_EQ(m.icao, t.icao) << "DF" << int(m.df);
    ++seen[m.df];
    switch (m.df) {
      case 0:
      case 16:
        // Altitude in 25 ft steps, VS = on the ground.
        EXPECT_NEAR(m.altitude_ft, t.alt_ft, 12.5 + 1e-9);
        EXPECT_EQ(m.on_ground, t.on_ground);
        if (m.df == 0 && t.on_ground) ++ground_df0;
        break;
      case 4:
      case 20:
        EXPECT_NEAR(m.altitude_ft, t.alt_ft, 12.5 + 1e-9);
        break;
      case 5:
      case 21:
        EXPECT_EQ(m.squawk, a.squawk);
        break;
      case 18:
        ++adsr_frames;
        EXPECT_TRUE(a.adsr);
        EXPECT_EQ(m.ca, 6);
        EXPECT_FALSE(m.non_icao_address);
        break;
      case 17:
        EXPECT_FALSE(a.adsr);
        if (m.tc == 28) {
          EXPECT_EQ(m.squawk, a.squawk);
        }
        if (m.tc == 29) {
          EXPECT_EQ(m.target.nac_p, a.nic >= 8 ? 9 : 7);
          EXPECT_EQ(m.target.tcas_operational, a.acas_ri == 3);
          EXPECT_FALSE(t.on_ground);
        }
        if (m.tc == 31) {
          EXPECT_EQ(m.op_status.version, a.adsb_version);
        }
        break;
      default:
        break;
    }
  }
  for (const unsigned df : {0u, 4u, 5u, 11u, 16u, 17u, 18u, 20u}) EXPECT_GT(seen[df], 0) << "DF" << df;
  EXPECT_GT(ground_df0, 0);
  EXPECT_GT(adsr_frames, 0);
  // Position truth covers ADS-R positions too.
  std::size_t positions = 0;
  for (const auto& t : out.transmissions) {
    const unsigned df = t.bytes[0] >> 3u;
    const unsigned tc = t.bytes[4] >> 3u;
    if ((df == 17 || df == 18) && tc >= 5 && tc <= 18) ++positions;
  }
  EXPECT_EQ(positions, out.truth.size());
}

TEST(SynthMix, StationaryGroundTrafficSendsAtTheLowRate) {
  SynthConfig c = mix_config(400, 60, 3);
  c.ground_fraction = 1.0;  // all on the ground; 30% of them parked
  const SynthOutput out = adsb::sim::generate(c);
  std::map<std::uint32_t, double> pos;
  for (const auto& t : out.transmissions) {
    if ((t.bytes[0] >> 3u) == 17 && (t.bytes[4] >> 3u) >= 5 && (t.bytes[4] >> 3u) <= 8) pos[t.icao] += 1;
  }
  int parked = 0, moving = 0;
  std::map<std::uint32_t, double> speed;
  for (const auto& tp : out.truth) speed[tp.icao] = tp.ground_speed_kt;
  for (const auto& [icao, n] : pos) {
    const double r = n / c.duration_s;
    if (speed[icao] < 0.5) {
      ++parked;
      EXPECT_NEAR(r, 0.2, 0.04);
    } else {
      ++moving;
      EXPECT_NEAR(r, 2.0, 0.1);
    }
  }
  EXPECT_GT(parked, 50);
  EXPECT_GT(moving, 150);
  for (const auto& t : out.transmissions) {
    if ((t.bytes[0] >> 3u) == 17) {
      EXPECT_NE(t.bytes[4] >> 3u, 29u);  // no target state on the ground
    }
  }
}

// ACAS fields: SL by altitude band, RI the aircraft's class or (about 7%
// of replies) its airspeed class; ADS-R aircraft without a Mode S
// transponder send nothing but DF18.
TEST(SynthMix, AcasFieldsAndAdsrTransponders) {
  SynthConfig c = mix_config(400, 30, 21);
  c.ground_fraction = 0.1;
  c.mix.adsr_fraction = 0.3;
  const SynthOutput out = adsb::sim::generate(c);
  std::map<std::uint32_t, adsb::sim::AircraftInfo> info;
  int adsr = 0, adsr_replying = 0;
  std::map<unsigned, int> classes;
  for (const auto& a : out.aircraft) {
    info[a.icao] = a;
    if (a.adsr) {
      ++adsr;
      adsr_replying += a.mode_s_replies ? 1 : 0;
    } else {
      EXPECT_TRUE(a.mode_s_replies);
    }
    ++classes[a.acas_ri];
  }
  EXPECT_NEAR(static_cast<double>(adsr_replying) / adsr, 0.4, 0.15);
  EXPECT_NEAR(classes[3] / 400.0, 0.84, 0.06);
  EXPECT_NEAR(classes[2] / 400.0, 0.13, 0.05);
  EXPECT_GT(classes[0], 0);
  int df0 = 0, acquisition = 0;
  for (const auto& t : out.transmissions) {
    const auto& a = info.at(t.icao);
    const unsigned df = t.bytes[0] >> 3u;
    if (a.adsr && !a.mode_s_replies) {
      EXPECT_EQ(df, 18u);
    }
    if (a.adsr) {
      EXPECT_NE(df, 17u);
    }
    if (df != 0 && df != 16) continue;
    const unsigned sl = (t.bytes[1] >> 5u) & 7u;
    const unsigned ri = ((t.bytes[1] & 7u) << 1u) | (t.bytes[2] >> 7u);
    unsigned want_sl = 0;
    if (a.acas_ri == 2 || (a.acas_ri == 3 && (t.on_ground || t.alt_ft < 1000))) want_sl = 2;
    else if (a.acas_ri == 3) want_sl = t.alt_ft < 2350 ? 3 : t.alt_ft < 5000 ? 4 : t.alt_ft < 10000 ? 5 : t.alt_ft < 20000 ? 6 : 7;
    EXPECT_EQ(sl, want_sl);
    if (df == 16) {
      EXPECT_EQ(ri, a.acas_ri);
      continue;
    }
    EXPECT_TRUE((t.bytes[0] & 0x02u) != 0) << "CC";
    ++df0;
    if (ri >= 8) {
      ++acquisition;
      const unsigned want = t.ground_speed_kt <= 75 ? 9 : t.ground_speed_kt <= 150 ? 10 : t.ground_speed_kt <= 300 ? 11 : 12;
      EXPECT_EQ(ri, want);
    } else {
      EXPECT_EQ(ri, a.acas_ri);
    }
  }
  EXPECT_NEAR(static_cast<double>(acquisition) / df0, 0.07, 0.01);
}

// With `avionics`, the version decides the extra squitters: version 0 sends
// no TC 28/29/31, version 1 no TC 29; ADS-R positions keep IMF = 0.
TEST(SynthMix, AvionicsVersionsDecideTheExtraSquitters) {
  SynthConfig c = mix_config(300, 30, 13);
  c.avionics = true;
  c.mix.adsr_fraction = 0.2;
  const SynthOutput out = adsb::sim::generate(c);
  std::map<std::uint32_t, adsb::sim::AircraftInfo> info;
  for (const auto& a : out.aircraft) info[a.icao] = a;
  std::map<unsigned, std::map<unsigned, int>> by_version;  // version -> tc -> count
  int adsr_positions = 0;
  for (const auto& t : out.transmissions) {
    const auto& a = info.at(t.icao);
    const unsigned df = t.bytes[0] >> 3u;
    if (df == 17) ++by_version[a.adsb_version][t.bytes[4] >> 3u];
    if (df == 18) {
      DecodedMsg m;
      ASSERT_EQ(adsb::modes::decode(t.bytes, 14, m), DecodeStatus::kOk);
      EXPECT_FALSE(m.non_icao_address);
      if (m.tc >= 9 && m.tc <= 18) ++adsr_positions;
    }
  }
  for (const unsigned tc : {28u, 29u, 31u}) EXPECT_EQ(by_version[0][tc], 0) << tc;
  EXPECT_EQ(by_version[1][29], 0);
  EXPECT_GT(by_version[1][28], 0);
  EXPECT_GT(by_version[1][31], 0);
  for (const unsigned tc : {28u, 29u, 31u}) EXPECT_GT(by_version[2][tc], 0) << tc;
  EXPECT_GT(adsr_positions, 100);
}

// Periodic squitters start at a random phase, not all together.
TEST(SynthMix, SquittersStartAtRandomPhases) {
  const SynthOutput out = adsb::sim::generate(mix_config(200, 3, 17));
  std::map<std::uint32_t, std::uint64_t> first;
  for (const auto& t : out.transmissions) {
    if ((t.bytes[0] >> 3u) == 17 && (t.bytes[4] >> 3u) == 29 && !first.count(t.icao)) first[t.icao] = t.tx_ns;
  }
  ASSERT_GT(first.size(), 100u);
  double lo = 1e9, hi = 0;
  for (const auto& [icao, ns] : first) {
    const double s = static_cast<double>(ns - out.transmissions.front().tx_ns) * 1e-9;
    lo = std::min(lo, s);
    hi = std::max(hi, s);
  }
  EXPECT_LT(lo, 0.1);
  EXPECT_GT(hi, 1.0);  // target state every 1.2-1.3 s
}

TEST(MixEncoder, TargetStateModeBitsRoundTrip) {
  adsb::modes::TargetState ts;
  ts.valid = adsb::modes::TargetState::kModes;
  for (int bits = 0; bits < 32; ++bits) {
    ts.autopilot = (bits & 1) != 0;
    ts.vnav = (bits & 2) != 0;
    ts.altitude_hold = (bits & 4) != 0;
    ts.approach = (bits & 8) != 0;
    ts.lnav = (bits & 16) != 0;
    const DecodedMsg m = decode_vec(bytes_of(adsb::modes::encode_target_state(0xA00001, ts)));
    ASSERT_TRUE(m.has(adsb::modes::kFieldTargetState));
    EXPECT_EQ(m.target.valid, adsb::modes::TargetState::kModes);
    EXPECT_EQ(m.target.autopilot, ts.autopilot);
    EXPECT_EQ(m.target.vnav, ts.vnav);
    EXPECT_EQ(m.target.altitude_hold, ts.altitude_hold);
    EXPECT_EQ(m.target.approach, ts.approach);
    EXPECT_EQ(m.target.lnav, ts.lnav);
  }
}

// DF16 carries the last position squitter's ME; ground aircraft reply at
// the ground ACAS factor; ADS-R positions come at ~1 Hz; DF20/21 carry
// BDS 1,0, BDS 2,0 (the callsign) or nothing.
TEST(SynthMix, ReplyContentAndCadences) {
  SynthConfig c = mix_config(300, 60, 31);
  c.ground_fraction = 0.3;
  c.mix.acas_spread = false;
  c.mix.adsr_fraction = 0.2;
  c.mix.df20_hz = 0.5;
  c.mix.df21_hz = 0.5;
  const SynthOutput out = adsb::sim::generate(c);
  std::map<std::uint32_t, adsb::sim::AircraftInfo> info;
  for (const auto& a : out.aircraft) {
    info[a.icao] = a;
    EXPECT_DOUBLE_EQ(a.acas_rate_factor, a.on_ground ? c.mix.ground_acas_factor : 1.0);
  }
  std::map<std::uint32_t, std::vector<std::uint8_t>> last_me;
  std::map<std::uint32_t, double> adsr_pos;
  double ground_df0 = 0, ground_n = 0, air_df0 = 0, air_n = 0;
  for (const auto& a : out.aircraft) {
    if (!a.mode_s_replies) continue;
    (a.on_ground ? ground_n : air_n) += 1;
  }
  int df16_checked = 0, bds10 = 0, bds20 = 0, empty = 0;
  for (const auto& t : out.transmissions) {
    const auto& a = info.at(t.icao);
    const unsigned df = t.bytes[0] >> 3u;
    const unsigned tc = t.bytes[4] >> 3u;
    if ((df == 17 || df == 18) && tc >= 5 && tc <= 18) {
      last_me[t.icao].assign(t.bytes + 4, t.bytes + 11);
      if (df == 18) adsr_pos[t.icao] += 1;
    }
    if (df == 16 && last_me.count(t.icao)) {
      EXPECT_EQ(std::vector<std::uint8_t>(t.bytes + 4, t.bytes + 11), last_me[t.icao]);
      ++df16_checked;
    }
    if (df == 0) (a.on_ground ? ground_df0 : air_df0) += 1;
    if (df == 20 || df == 21) {
      DecodedMsg m;
      (void)adsb::modes::decode(t.bytes, 14, m);
      if (t.bytes[4] == 0x10) {
        ++bds10;
      } else if (t.bytes[4] == 0x20) {
        ++bds20;
        EXPECT_EQ(std::string(m.comm_b.callsign, 8), std::string(a.callsign, 8));
      } else {
        ++empty;
        for (int i = 4; i < 11; ++i) EXPECT_EQ(t.bytes[i], 0);
      }
    }
  }
  EXPECT_GT(df16_checked, 500);
  EXPECT_NEAR(ground_df0 / ground_n / c.duration_s, c.mix.df0_hz * c.mix.ground_acas_factor, 0.3);
  EXPECT_NEAR(air_df0 / air_n / c.duration_s, c.mix.df0_hz, 0.4);
  ASSERT_GT(adsr_pos.size(), 20u);
  double sum = 0;
  for (const auto& [icao, n] : adsr_pos) sum += n;
  EXPECT_NEAR(sum / static_cast<double>(adsr_pos.size()) / c.duration_s, 1.0, 0.05);
  const double total = bds10 + bds20 + empty;
  EXPECT_NEAR(bds10 / total, 0.4, 0.06);
  EXPECT_NEAR(bds20 / total, 0.25, 0.06);
}

TEST(SynthMix, Validation) {
  std::string why;
  SynthConfig::TrafficMix m;
  EXPECT_TRUE(adsb::sim::validate_traffic_mix(m, &why));
  EXPECT_TRUE(adsb::sim::set_traffic_mix_option(m, "df0=12.5", &why));
  EXPECT_DOUBLE_EQ(m.df0_hz, 12.5);
  EXPECT_TRUE(adsb::sim::set_traffic_mix_option(m, "radars=7", &why));
  EXPECT_EQ(m.radars, 7);
  EXPECT_TRUE(adsb::sim::set_traffic_mix_option(m, "acas-spread=0", &why));
  EXPECT_FALSE(m.acas_spread);
  EXPECT_TRUE(adsb::sim::set_traffic_mix_option(m, "adsr=0", &why));
  EXPECT_DOUBLE_EQ(m.adsr_fraction, 0.0);
  const SynthConfig::TrafficMix before = m;
  for (const char* bad : {"df0", "df0=", "df0=x", "df0=-1", "df0=1e9", "df0=nan", "adsr=1.5", "radars=0",
                          "radars=16", "radars=2.5", "acas-spread=2", "ground-acas=-0.1", "bogus=1"}) {
    why.clear();
    EXPECT_FALSE(adsb::sim::set_traffic_mix_option(m, bad, &why)) << bad;
    EXPECT_FALSE(why.empty()) << bad;
  }
  EXPECT_DOUBLE_EQ(m.df0_hz, before.df0_hz);  // a refused setting changes nothing
  EXPECT_EQ(m.radars, before.radars);
  m.df4_hz = std::nan("");
  EXPECT_FALSE(adsb::sim::validate_traffic_mix(m, &why));
  m = {};
  m.radars = 0;
  EXPECT_FALSE(adsb::sim::validate_traffic_mix(m, &why));
  m = {};
  m.adsr_fraction = -0.1;
  EXPECT_FALSE(adsb::sim::validate_traffic_mix(m, &why));
  const std::string json = adsb::sim::traffic_mix_json(SynthConfig::TrafficMix{});
  EXPECT_NE(json.find("\"df0_hz\": 10.0000"), std::string::npos);
  EXPECT_NE(json.find("\"acas_spread\": true"), std::string::npos);
}

}  // namespace
