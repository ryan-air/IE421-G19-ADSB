#pragma once

#include <cstdio>
#include <cstdlib>
#include <string>
#include "adsb/modes/decoder.hpp"
#include "adsb/protocol/moldudp64.hpp"

namespace adsb::feed {
// Optional companion stream. The sequenced v1 bytes and recovery digest stay
// independent of experimental forecast fields. Join by session, address and event time.
struct ForecastObservations {
  bool enabled = false;
  // Flush stdout after every observation. adsb-publish turns this off while it
  // fast-forwards to a seek target (the lines then leave in stdio-sized
  // blocks, same text and order) and flushes when playback starts.
  bool flush_each = true;
  char session_hex[21]{};
  void configure(const std::string& session, bool has_site, double lat, double lon, int height_m) {
    const char* setting = std::getenv("ADSB_FORECAST_OBSERVATIONS");
    enabled = setting && std::string(setting) == "1" && !session.empty();
    if (!enabled) return;
    const auto wire = protocol::make_session(session.c_str());
    for (unsigned i = 0; i < wire.size(); ++i)
      std::snprintf(session_hex + 2*i, 3, "%02x", static_cast<unsigned char>(wire[i]));
    if (has_site) {
      std::printf("forecast %s 0 0 site {\"lat\":%.7f,\"lon\":%.7f,\"heightM\":%d}\n",
                  session_hex, lat, lon, height_m);
      std::fflush(stdout);
    }
  }
  void clock_anchor(std::uint64_t event_ns, std::uint64_t utc_ns) const {
    if (!enabled || utc_ns == 0) return;
    std::printf("forecast %s 0 %llu clock {\"utcMs\":%llu}\n", session_hex,
                static_cast<unsigned long long>(event_ns), static_cast<unsigned long long>(utc_ns / 1000000));
    std::fflush(stdout);
  }
  void write(const modes::DecodedMsg& m, std::uint64_t time) const {
    if (!enabled || !(m.df == 17 || (m.df == 18 && m.ca == 0))) return;
    char body[480];
    const char* kind;
    if (m.tc == 19 && m.subtype >= 1 && m.subtype <= 4) {
      kind = m.subtype <= 2 ? "motion" : "air";
      // Null is represented by the validity bits. Zero readings are valid.
      std::snprintf(body, sizeof(body),
        "{\"nacv\":%u,\"hasGS\":%d,\"gs\":%.3f,\"track\":%.3f,\"hasAir\":%d,\"tas\":%d,\"airspeed\":%.2f,\"heading\":%.3f,"
        "\"hasRate\":%d,\"vr\":%d,\"vrGnss\":%d,\"hasDiff\":%d,\"diffFt\":%d}",
        m.velocity_accuracy, m.has(modes::kFieldGroundSpeed) && m.has(modes::kFieldTrack), static_cast<double>(m.ground_speed_kt),
        static_cast<double>(m.track_deg), m.has(modes::kFieldAirspeed) && m.has(modes::kFieldHeading), m.airspeed_true,
        static_cast<double>(m.airspeed_kt), static_cast<double>(m.heading_deg), m.has(modes::kFieldVerticalRate), m.vertical_rate_fpm,
        m.vertical_rate_gnss, m.has(modes::kFieldGnssBaroDiff), m.gnss_baro_diff_ft);
    } else if (m.has(modes::kFieldTargetState)) {
      const auto& t = m.target;
      kind = "intent";
      std::snprintf(body, sizeof(body),
        "{\"valid\":%u,\"altFt\":%d,\"fms\":%d,\"heading\":%.3f,\"qnh\":%.2f,\"ap\":%d,\"vnav\":%d,\"hold\":%d,\"lnav\":%d,\"approach\":%d,\"tcas\":%d}",
        t.valid, t.selected_altitude_ft, t.altitude_from_fms, static_cast<double>(t.selected_heading_deg), static_cast<double>(t.baro_setting_hpa),
        t.autopilot, t.vnav, t.altitude_hold, t.lnav, t.approach, t.tcas_operational);
    } else if (m.tc == 28 && (m.subtype == 1 || m.subtype == 2)) {
      kind = m.subtype == 1 ? "emergency" : "advisory";
      std::snprintf(body, sizeof(body), "{\"code\":%u,\"active\":%d}", m.emergency, m.active_ra);
    } else return;
    std::printf("forecast %s %u %llu %s %s\n", session_hex, m.icao, static_cast<unsigned long long>(time), kind, body);
    if (flush_each) std::fflush(stdout);
  }
};
}  // namespace adsb::feed
