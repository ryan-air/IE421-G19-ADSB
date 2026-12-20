// adsb-iqsynth: synthetic 1090 MHz IQ recordings with per-message truth
// (README_UPDATES.md §22.4). Traffic comes from adsb-synth's generator or a
// CSV schedule. The IQ model is in core/include/adsb/sim/iq.hpp.
//
//   adsb-iqsynth -o scenario [--format cu8] [--rate 2.4e6] [--aircraft 50]
//                [--duration 10] ...
//
// writes scenario.sigmf-data (samples) and scenario.sigmf-meta (SigMF JSON:
// configuration, every transmitter, one annotation per message). `--data -`
// streams samples to stdout instead, e.g. into readsb --ifile -.
//
// Never transmit the output over the air: playing it into a receiver is
// only legal by cable through attenuators or in a shielded enclosure.

#include <algorithm>
#include <atomic>
#include <charconv>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <string_view>
#include <thread>
#include <unordered_map>
#include <vector>

#include "adsb/modes/crc24.hpp"
#include "adsb/sim/iq.hpp"
#include "adsb/sim/synth.hpp"

namespace {

[[noreturn]] void usage(int code) {
  std::fprintf(code ? stderr : stdout,
               "usage: adsb-iqsynth -o BASE [options]      (writes BASE.sigmf-data + BASE.sigmf-meta)\n"
               "       adsb-iqsynth --data FILE|- [--meta FILE] [options]\n"
               "traffic:\n"
               "  --scenario FILE      CSV schedule of DF17 transmissions instead of generated traffic\n"
               "  --aircraft N          aircraft (default 50)\n"
               "  --duration S          seconds (default 10)\n"
               "  --seed N              traffic seed (default 1)\n"
               "  --iq-seed N           noise / phase / transmitter seed (default: --seed)\n"
               "  --receiver LAT,LON    receiver (default Willard Airport, CMI)\n"
               "  --receiver-altitude M ground elevation above sea level (default 230)\n"
               "  --max-range NM        aircraft spawn radius (default 150)\n"
               "  --ground F            share of aircraft on the ground (default 0.06)\n"
               "  --surveillance HZ     DF4/DF5 replies per aircraft per second (default 0.3)\n"
               "  --no-df11             no DF11 acquisition squitters\n"
               "  --traffic-mix M       legacy (default) or real: message mix measured on real channels\n"
               "                        (DF0/16 ACAS replies, DF4/5/20/21, DF11 replies, DF17 TC 28/29/31,\n"
               "                        ADS-R DF18; replaces --surveillance); see core/README\n"
               "  --mix NAME=VALUE      one rate of the real mix (repeatable): df0, df16, df4, df5, df20,\n"
               "                        df21, df11-reply, df11-iid (per aircraft per s), radars (1-15),\n"
               "                        adsr (share), acas-spread (0/1), ground-acas\n"
               "sampling:\n"
               "  --format F            cu8 (RTL-SDR, readsb UC8), cs8, cs16 (readsb SC16), cf32 (default cu8)\n"
               "  --rate HZ             sample rate (default 2.4e6)\n"
               "  --oversample K        points averaged per sample (default 8)\n"
               "  --threads N           render threads (default: hardware; output is the same)\n"
               "receiver:\n"
               "  --noise-figure DB     (default 5)\n"
               "  --full-scale DBM      antenna-port power at ADC full scale (default -70; lower = more gain)\n"
               "  --ppm X               LO and sample-clock error (default 0)\n"
               "  --lo-drift PPM/S      LO error grows by this per second\n"
               "  --sample-clock-drift PPM/S  ADC clock error grows by this per second (default 0)\n"
               "  --antenna-height M    above ground (default 10)\n"
               "  --omni                isotropic antenna instead of a vertical dipole\n"
               "  --dc I,Q              DC offset, fraction of full scale\n"
               "  --iq-imbalance G,DEG  Q gain error and phase error\n"
               "  --no-noise            no thermal noise\n"
               "transmitters:\n"
               "  --tx-offset-sd HZ     per-aircraft carrier offset spread (default 100e3; clamped to +-1 MHz)\n"
               "  --tx-drift-sd HZ/S    per-aircraft drift spread (default 0.5)\n"
               "  --tx-jitter-sd HZ     per-message jitter (default 20)\n"
               "  --tx-offset-tail SHARE,MIN,MAX  this share of aircraft at an offset uniform in [MIN, MAX] Hz\n"
               "                        instead (real capture: 0.29,33e3,224e3 with --tx-offset-sd 13.5e3)\n"
               "  --pulse-jitter AMP,RAD[,WANDER[,SHARE]]  per-pulse amplitude sd (fraction) and phase sd\n"
               "                        (rad), and a phase random walk across the reply (rad per sqrt(us)) on\n"
               "                        SHARE of the aircraft (default 1); default off; real captures:\n"
               "                        0.06,0.06,0.07,0.25\n"
               "  --pulse-shape SIGMA,WIDTH,DROOP,CHIRP[,CHIRP_US]  within-pulse shape: Gaussian edges of sd\n"
               "                        SIGMA us, pulses WIDTH us longer, amplitude droop per us, phase\n"
               "                        step CHIRP rad at turn-on decaying with CHIRP_US (default 0.13);\n"
               "                        default off; Pluto+ captures: 0.13,-0.05,0.10,0.48,0.13\n"
               "  --pulse-shape-spread SIGMA,WIDTH,DROOP,CHIRP  per-aircraft sd of each (default 0)\n"
               "  --tx-power MIN,MAX    dBm (default 51,57: 125-500 W)\n"
               "  --tx-antenna MOUNT   omni | bottom | top (default omni)\n"
               "  --tx-shadow DB       opposite-hemisphere loss for bottom or top (default 15)\n"
               "channel:\n"
               "  --no-doppler\n"
               "  --ground-bounce-doppler  use the ground ray's own Doppler and annotate each path\n"
               "  --k-factor K          effective Earth radius factor (default 1.333; larger = ducting)\n"
               "  --diffraction DB/KM   loss beyond the radio horizon (default 1)\n"
               "  --terrain FILE       local WGS-84 Esri ASCII elevation grid (metres MSL)\n"
               "  --ground-reflection G two-ray |Gamma| (default 0.3; 0 = off)\n"
               "  --reflector LAT,LON,ALT_M,LOSS_DB   fixed reflector (repeatable, up to 6)\n"
               "  --diffuse-multipath POWER_DB,DECAY_US[,DOPPLER_HZ[,ECHOES[,MIN_DELAY_US]]]  weak delayed copies\n"
               "                        of every message (dense urban scattering): total power relative to the\n"
               "                        direct path, exponential delays, Doppler spread (default 800), copies\n"
               "                        per message (default 12); default off; real captures: -15,6.5\n"
               "  --min-snr DB          skip messages below this SNR (default -15)\n"
               "  --tail S              noise-only seconds after the traffic (default 0)\n"
               "Mode A/C (off by default; replies to simulated rotating SSR radars):\n"
               "  --modeac-rate HZ      mean Mode A/C replies per airborne aircraft per second (0 = none)\n"
               "  --modeac-radars N     radars (default 3; rotation 4.5-12 s, bursts while the beam passes)\n"
               "  --modeac-beam DEG     beam width (default 3)\n"
               "  --modeac-mode-c F     share of Mode C (altitude) interrogations (default 0.5; the rest Mode A)\n"
               "  --modeac-efficiency F share of interrogations answered (default 0.9)\n"
               "  --modeac-spi F        share of aircraft with ident (SPI) in their Mode A replies (default 0)\n"
               "  --modeac-fruit HZ[,SNR_MIN,SNR_MAX[,SLOPE]]  Mode A/C replies per second from aircraft\n"
               "                        outside the traffic (default 0 = none); SNR density ~ 10^(-SLOPE dB/10)\n"
               "                        over [SNR_MIN, SNR_MAX] (default 0,30,1; SLOPE 0 = uniform in dB)\n"
               "  --modes-fruit HZ[,SNR_MIN,SNR_MAX[,SLOPE]]  the same for Mode S replies (DF0/11/4/17,\n"
               "                        random addresses) of aircraft outside the traffic\n"
               "output:\n"
               "  -o BASE | --data FILE|- | --meta FILE | --no-meta\n");
  std::exit(code);
}

double num(const char* s, const char* flag) {
  char* end = nullptr;
  const double v = std::strtod(s, &end);
  if (end == s || *end != '\0' || !std::isfinite(v)) {
    std::fprintf(stderr, "adsb-iqsynth: bad value for %s: %s\n", flag, s);
    std::exit(1);
  }
  return v;
}

long long integer(const char* s, const char* flag, long long lo, long long hi) {
  const double v = num(s, flag);
  if (v != std::floor(v) || v < static_cast<double>(lo) || v > static_cast<double>(hi)) {
    std::fprintf(stderr, "adsb-iqsynth: %s must be an integer in [%lld, %lld]\n", flag, lo, hi);
    std::exit(1);
  }
  return static_cast<long long>(v);
}

std::vector<double> nums(const std::string& v, const char* flag, std::size_t count) {
  std::vector<double> out;
  std::size_t pos = 0;
  while (pos <= v.size()) {
    const auto comma = v.find(',', pos);
    const std::string part = v.substr(pos, comma == std::string::npos ? std::string::npos : comma - pos);
    out.push_back(num(part.c_str(), flag));
    if (comma == std::string::npos) break;
    pos = comma + 1;
  }
  if (out.size() != count) {
    std::fprintf(stderr, "adsb-iqsynth: %s takes %zu comma-separated values\n", flag, count);
    std::exit(1);
  }
  return out;
}

constexpr std::string_view kScenarioHeader =
    "tx_us,lat_deg,lon_deg,alt_ft,speed_kt,track_deg,vertical_rate_fpm,power_dbm,offset_hz,drift_hz_per_s,hex";

std::string_view trim(std::string_view field) {
  const auto first = field.find_first_not_of(" \t\r");
  if (first == std::string_view::npos) return {};
  return field.substr(first, field.find_last_not_of(" \t\r") - first + 1);
}

bool read_scenario(const std::string& path, const adsb::sim::SynthConfig& syn, adsb::sim::SynthOutput& traffic,
                   std::vector<adsb::sim::IqTransmitter>& transmitters, std::string& why) {
  std::ifstream input(path);
  if (!input) {
    why = "cannot read scenario " + path;
    return false;
  }
  std::size_t line_no = 0;
  auto fail = [&](std::string_view reason) {
    why = path + ":" + std::to_string(line_no) + ": " + std::string(reason);
    return false;
  };
  std::string line;
  bool header_seen = false;
  struct TransmitterState {
    std::size_t index;
    std::uint64_t last_tx_ns;
  };
  std::unordered_map<std::uint32_t, TransmitterState> by_icao;
  const auto duration_ns = static_cast<std::uint64_t>(std::llround(syn.duration_s * 1e9));
  while (std::getline(input, line)) {
    ++line_no;
    auto rest = trim(line);
    if (rest.empty() || rest.starts_with('#')) continue;
    if (!header_seen) {
      if (rest != kScenarioHeader) return fail("expected scenario header " + std::string(kScenarioHeader));
      header_seen = true;
      continue;
    }

    adsb::sim::Transmission frame;
    adsb::sim::IqTransmitter tx;
    double tx_us = 0;
    struct Field {
      const char* name;
      double& value;
      double min;
      double max;
    };
    const Field fields[] = {
        {"tx_us", tx_us, 0, syn.duration_s * 1e6}, {"lat_deg", frame.lat, -90, 90},
        {"lon_deg", frame.lon, -180, 180}, {"alt_ft", frame.alt_ft, -1600, 65'000},
        {"speed_kt", frame.ground_speed_kt, 0, 1200}, {"track_deg", frame.track_deg, 0, 360},
        {"vertical_rate_fpm", frame.vertical_rate_fpm, -20'000, 20'000}, {"power_dbm", tx.power_dbm, -50, 90},
        {"offset_hz", tx.offset_hz, -1e6, 1e6}, {"drift_hz_per_s", tx.drift_hz_per_s, -1e4, 1e4},
    };
    for (const Field& f : fields) {
      const auto comma = rest.find(',');
      if (comma == std::string_view::npos) return fail("expected 11 comma-separated fields");
      const std::string token(trim(rest.substr(0, comma)));
      char* end = nullptr;
      f.value = std::strtod(token.c_str(), &end);
      if (token.empty() || end != token.c_str() + token.size() || !std::isfinite(f.value) ||
          f.value < f.min || f.value > f.max) {
        return fail(std::string("invalid ") + f.name);
      }
      rest.remove_prefix(comma + 1);
    }
    const auto offset_ns = static_cast<std::uint64_t>(std::llround(tx_us * 1000));
    if (offset_ns >= duration_ns) return fail("transmission time must be before --duration");
    frame.tx_ns = syn.start_rx_ns + offset_ns;
    if (!traffic.transmissions.empty() && frame.tx_ns < traffic.transmissions.back().tx_ns) {
      return fail("transmission times must be in ascending order");
    }

    const auto hex = trim(rest);
    frame.len = static_cast<std::uint8_t>(sizeof frame.bytes);
    if (hex.size() != 2 * frame.len) return fail("expected a 28-character DF17 hex frame");
    for (unsigned i = 0; i < frame.len; ++i) {
      unsigned byte = 0;
      const char* start = hex.data() + 2 * i;
      const auto parsed = std::from_chars(start, start + 2, byte, 16);
      if (parsed.ec != std::errc{} || parsed.ptr != start + 2) return fail("invalid frame hex");
      frame.bytes[i] = static_cast<std::uint8_t>(byte);
    }
    if ((frame.bytes[0] >> 3) != 17 || adsb::modes::crc24_syndrome(frame.bytes, frame.len) != 0) {
      return fail("expected a DF17 frame with valid CRC");
    }
    frame.icao = tx.icao = (std::uint32_t{frame.bytes[1]} << 16) | (std::uint32_t{frame.bytes[2]} << 8) | frame.bytes[3];
    if (tx.icao == 0) return fail("ICAO address must be nonzero");
    const auto [it, inserted] = by_icao.try_emplace(tx.icao, TransmitterState{transmitters.size(), frame.tx_ns});
    if (inserted) {
      transmitters.push_back(tx);
      adsb::sim::AircraftInfo aircraft;
      aircraft.icao = tx.icao;
      traffic.aircraft.push_back(aircraft);
    } else {
      auto& state = it->second;
      const auto& prior = transmitters[state.index];
      if (prior.power_dbm != tx.power_dbm || prior.offset_hz != tx.offset_hz ||
          prior.drift_hz_per_s != tx.drift_hz_per_s) {
        return fail("power, initial offset and drift must be constant for each ICAO address");
      }
      if (frame.tx_ns - state.last_tx_ns < 120'000) {
        return fail("replies from one ICAO address must be at least 120 microseconds apart");
      }
      state.last_tx_ns = frame.tx_ns;
    }
    traffic.transmissions.push_back(frame);
  }
  if (!input.eof() || input.bad()) return fail("cannot finish reading scenario");
  if (traffic.transmissions.empty()) return fail("scenario has no transmissions");
  return true;
}

}  // namespace

int main(int argc, char** argv) {
  adsb::sim::SynthConfig syn;
  syn.duration_s = 10.0;
  syn.keep_transmissions = true;
  adsb::sim::IqConfig cfg;
  std::string base, data_path, meta_path, terrain_path, scenario_path, generated_option;
  bool no_meta = false, iq_seed_set = false, mix_set = false;
  unsigned threads = std::clamp(std::thread::hardware_concurrency(), 1u, 64u);

  for (int i = 1; i < argc; ++i) {
    const std::string a = argv[i];
    auto val = [&]() -> const char* {
      if (i + 1 >= argc) usage(1);
      return argv[++i];
    };
    if (a == "--aircraft" || a == "--max-range" || a == "--ground" || a == "--surveillance" || a == "--no-df11" ||
        a == "--tx-offset-sd" || a == "--tx-drift-sd" || a == "--tx-power" || a == "--tx-offset-tail" ||
        a == "--traffic-mix" || a == "--mix") {
      generated_option = a;
    }
    if (a == "-h" || a == "--help") usage(0);
    else if (a == "-o" || a == "--out") base = val();
    else if (a == "--data") data_path = val();
    else if (a == "--meta") meta_path = val();
    else if (a == "--no-meta") no_meta = true;
    else if (a == "--scenario") {
      scenario_path = val();
      if (scenario_path.empty()) {
        std::fprintf(stderr, "adsb-iqsynth: --scenario needs a CSV file path\n");
        return 1;
      }
    } else if (a == "--aircraft") syn.aircraft = static_cast<int>(integer(val(), a.c_str(), 1, 100000));
    else if (a == "--duration") syn.duration_s = num(val(), a.c_str());
    else if (a == "--seed") syn.seed = static_cast<std::uint64_t>(integer(val(), a.c_str(), 0, 1LL << 53));
    else if (a == "--iq-seed") {
      cfg.seed = static_cast<std::uint64_t>(integer(val(), a.c_str(), 0, 1LL << 53));
      iq_seed_set = true;
    } else if (a == "--receiver") {
      const auto v = nums(val(), "--receiver", 2);
      syn.receiver_lat = v[0];
      syn.receiver_lon = v[1];
    } else if (a == "--receiver-altitude") {
      syn.receiver_alt_m = static_cast<std::int32_t>(integer(val(), a.c_str(), -500, 9000));
    } else if (a == "--max-range") syn.max_range_nm = num(val(), a.c_str());
    else if (a == "--ground") syn.ground_fraction = num(val(), a.c_str());
    else if (a == "--surveillance") syn.surveillance_rate_hz = num(val(), a.c_str());
    else if (a == "--no-df11") syn.df11_squitters = false;
    else if (a == "--traffic-mix") {
      const std::string m = val();
      if (m != "real" && m != "legacy") {
        std::fprintf(stderr, "adsb-iqsynth: --traffic-mix must be real or legacy\n");
        return 1;
      }
      syn.mix.enabled = m == "real";
    } else if (a == "--mix") {
      std::string mix_why;
      if (!adsb::sim::set_traffic_mix_option(syn.mix, val(), &mix_why)) {
        std::fprintf(stderr, "adsb-iqsynth: --mix: %s\n", mix_why.c_str());
        return 1;
      }
      mix_set = true;
    }
    else if (a == "--format") {
      const auto f = adsb::sim::parse_iq_format(val());
      if (!f) {
        std::fprintf(stderr, "adsb-iqsynth: --format must be cu8, cs8, cs16 or cf32\n");
        return 1;
      }
      cfg.format = *f;
    } else if (a == "--rate") cfg.sample_rate_hz = num(val(), a.c_str());
    else if (a == "--oversample") cfg.oversample = static_cast<int>(integer(val(), a.c_str(), 1, 64));
    else if (a == "--threads") threads = static_cast<unsigned>(integer(val(), a.c_str(), 1, 64));
    else if (a == "--noise-figure") cfg.noise_figure_db = num(val(), a.c_str());
    else if (a == "--full-scale") cfg.full_scale_dbm = num(val(), a.c_str());
    else if (a == "--ppm") cfg.rx_ppm = num(val(), a.c_str());
    else if (a == "--lo-drift") cfg.lo_drift_ppm_per_s = num(val(), a.c_str());
    else if (a == "--sample-clock-drift") cfg.sample_clock_drift_ppm_per_s = num(val(), a.c_str());
    else if (a == "--antenna-height") cfg.antenna_height_m = num(val(), a.c_str());
    else if (a == "--omni") cfg.antenna = adsb::sim::AntennaPattern::kOmni;
    else if (a == "--dc") {
      const auto v = nums(val(), "--dc", 2);
      cfg.dc_i = v[0];
      cfg.dc_q = v[1];
    } else if (a == "--iq-imbalance") {
      const auto v = nums(val(), "--iq-imbalance", 2);
      cfg.iq_gain_imbalance = v[0];
      cfg.iq_phase_deg = v[1];
    } else if (a == "--no-noise") cfg.noise = false;
    else if (a == "--tx-offset-sd") cfg.tx_offset_sd_hz = num(val(), a.c_str());
    else if (a == "--tx-drift-sd") cfg.tx_drift_sd_hz_per_s = num(val(), a.c_str());
    else if (a == "--tx-jitter-sd") cfg.tx_jitter_sd_hz = num(val(), a.c_str());
    else if (a == "--tx-offset-tail") {
      const auto v = nums(val(), "--tx-offset-tail", 3);
      cfg.tx_offset_tail_share = v[0];
      cfg.tx_offset_tail_min_hz = v[1];
      cfg.tx_offset_tail_max_hz = v[2];
    } else if (a == "--pulse-jitter") {
      const std::string v = val();
      const auto commas = static_cast<std::size_t>(std::count(v.begin(), v.end(), ','));
      const auto parts = nums(v, "--pulse-jitter", std::clamp<std::size_t>(commas + 1, 2, 4));
      cfg.pulse_amp_jitter = parts[0];
      cfg.pulse_phase_jitter_rad = parts[1];
      if (parts.size() >= 3) cfg.pulse_phase_wander_rad = parts[2];
      if (parts.size() == 4) cfg.pulse_wander_share = parts[3];
    } else if (a == "--pulse-shape") {
      const std::string v = val();
      const auto commas = static_cast<std::size_t>(std::count(v.begin(), v.end(), ','));
      const auto parts = nums(v, "--pulse-shape", std::clamp<std::size_t>(commas + 1, 4, 5));
      cfg.pulse_edge_sigma_us = parts[0];
      cfg.pulse_width_error_us = parts[1];
      cfg.pulse_droop_per_us = parts[2];
      cfg.pulse_chirp_rad = parts[3];
      if (parts.size() == 5) cfg.pulse_chirp_us = parts[4];
    } else if (a == "--pulse-shape-spread") {
      const auto parts = nums(val(), "--pulse-shape-spread", 4);
      cfg.pulse_edge_sigma_sd_us = parts[0];
      cfg.pulse_width_error_sd_us = parts[1];
      cfg.pulse_droop_sd_per_us = parts[2];
      cfg.pulse_chirp_sd_rad = parts[3];
    } else if (a == "--diffuse-multipath") {
      const std::string v = val();
      const auto commas = static_cast<std::size_t>(std::count(v.begin(), v.end(), ','));
      const auto parts = nums(v, "--diffuse-multipath", std::clamp<std::size_t>(commas + 1, 2, 5));
      cfg.diffuse_power_db = parts[0];
      cfg.diffuse_decay_us = parts[1];
      if (parts.size() >= 3) cfg.diffuse_doppler_hz = parts[2];
      cfg.diffuse_echoes = 12;
      if (parts.size() >= 4) {
        if (parts[3] != std::floor(parts[3]) || parts[3] < 1 || parts[3] > adsb::sim::kMaxDiffuseEchoes) {
          std::fprintf(stderr, "adsb-iqsynth: --diffuse-multipath: ECHOES must be an integer in [1, %d]\n",
                       adsb::sim::kMaxDiffuseEchoes);
          return 1;
        }
        cfg.diffuse_echoes = static_cast<int>(parts[3]);
      }
      if (parts.size() == 5) cfg.diffuse_min_delay_us = parts[4];
    }
    else if (a == "--tx-power") {
      const auto v = nums(val(), "--tx-power", 2);
      cfg.tx_power_min_dbm = v[0];
      cfg.tx_power_max_dbm = v[1];
    } else if (a == "--tx-antenna") {
      const std::string_view mount = val();
      if (mount == "omni") cfg.tx_antenna = adsb::sim::TxAntenna::kOmni;
      else if (mount == "bottom") cfg.tx_antenna = adsb::sim::TxAntenna::kBottom;
      else if (mount == "top") cfg.tx_antenna = adsb::sim::TxAntenna::kTop;
      else {
        std::fprintf(stderr, "adsb-iqsynth: --tx-antenna must be omni, bottom or top\n");
        return 1;
      }
    } else if (a == "--tx-shadow") cfg.tx_shadow_db = num(val(), a.c_str());
    else if (a == "--no-doppler") cfg.doppler = false;
    else if (a == "--ground-bounce-doppler") cfg.ground_bounce_doppler = true;
    else if (a == "--k-factor") cfg.k_factor = num(val(), a.c_str());
    else if (a == "--diffraction") cfg.diffraction_db_per_km = num(val(), a.c_str());
    else if (a == "--terrain") terrain_path = val();
    else if (a == "--ground-reflection") cfg.ground_reflection = num(val(), a.c_str());
    else if (a == "--reflector") {
      const auto v = nums(val(), "--reflector", 4);
      if (cfg.reflectors.size() >= adsb::sim::kMaxIqPaths - 2) {
        std::fprintf(stderr, "adsb-iqsynth: at most %d reflectors\n", adsb::sim::kMaxIqPaths - 2);
        return 1;
      }
      cfg.reflectors.push_back({v[0], v[1], v[2], v[3]});
    } else if (a == "--min-snr") cfg.min_snr_db = num(val(), a.c_str());
    else if (a == "--tail") cfg.tail_s = num(val(), a.c_str());
    else if (a == "--modeac-rate") cfg.modeac_rate_hz = num(val(), a.c_str());
    else if (a == "--modeac-radars") cfg.modeac_radars = static_cast<int>(integer(val(), a.c_str(), 1, 64));
    else if (a == "--modeac-beam") cfg.modeac_beam_deg = num(val(), a.c_str());
    else if (a == "--modeac-mode-c") cfg.modeac_mode_c_share = num(val(), a.c_str());
    else if (a == "--modeac-efficiency") cfg.modeac_reply_efficiency = num(val(), a.c_str());
    else if (a == "--modeac-spi") cfg.modeac_spi_share = num(val(), a.c_str());
    else if (a == "--modeac-fruit") {
      const std::string v = val();
      const auto commas = static_cast<std::size_t>(std::count(v.begin(), v.end(), ','));
      const auto parts = nums(v, "--modeac-fruit", commas == 0 ? 1 : commas <= 2 ? 3 : 4);
      cfg.modeac_fruit_hz = parts[0];
      if (parts.size() >= 3) {
        cfg.modeac_fruit_snr_min_db = parts[1];
        cfg.modeac_fruit_snr_max_db = parts[2];
      }
      if (parts.size() == 4) cfg.modeac_fruit_slope = parts[3];
    } else if (a == "--modes-fruit") {
      const std::string v = val();
      const auto commas = static_cast<std::size_t>(std::count(v.begin(), v.end(), ','));
      const auto parts = nums(v, "--modes-fruit", commas == 0 ? 1 : commas <= 2 ? 3 : 4);
      cfg.modes_fruit_hz = parts[0];
      if (parts.size() >= 3) {
        cfg.modes_fruit_snr_min_db = parts[1];
        cfg.modes_fruit_snr_max_db = parts[2];
      }
      if (parts.size() == 4) cfg.modes_fruit_slope = parts[3];
    }
    else {
      std::fprintf(stderr, "adsb-iqsynth: unknown option %s\n", a.c_str());
      usage(1);
    }
  }
  if (!iq_seed_set) cfg.seed = syn.seed;
  if (!base.empty()) {
    if (data_path.empty()) data_path = base + ".sigmf-data";
    if (meta_path.empty()) meta_path = base + ".sigmf-meta";
  }
  if (data_path.empty()) usage(1);
  if (no_meta) meta_path.clear();
  std::string why;
  auto traffic_ok = [&](bool ok, const char* msg) {
    if (!ok && why.empty()) why = msg;
    return ok;
  };
  const bool ok_traffic =
      traffic_ok(std::isfinite(syn.duration_s) && syn.duration_s > 0 && syn.duration_s <= 3600,
                 "--duration must be in (0, 3600]") &&
      traffic_ok(syn.max_range_nm > 0 && syn.max_range_nm <= 1000, "--max-range must be in (0, 1000]") &&
      traffic_ok(syn.ground_fraction >= 0 && syn.ground_fraction <= 1, "--ground must be in [0, 1]") &&
      traffic_ok(syn.surveillance_rate_hz >= 0 && syn.surveillance_rate_hz <= 100,
                 "--surveillance must be in [0, 100]") &&
      traffic_ok(syn.receiver_lat >= -89 && syn.receiver_lat <= 89 && syn.receiver_lon >= -180 &&
                     syn.receiver_lon <= 180,
                 "--receiver must be a latitude in [-89, 89] and a longitude in [-180, 180]") &&
      traffic_ok(threads <= 64, "--threads must be at most 64") &&
      traffic_ok(!mix_set || syn.mix.enabled, "--mix needs --traffic-mix real");
  if (!ok_traffic || !adsb::sim::validate_iq_config(cfg, &why)) {
    std::fprintf(stderr, "adsb-iqsynth: %s\n", why.c_str());
    return 1;
  }
  if (!terrain_path.empty()) {
    std::ifstream terrain_file(terrain_path);
    if (!terrain_file) {
      std::fprintf(stderr, "adsb-iqsynth: cannot read terrain grid %s\n", terrain_path.c_str());
      return 1;
    }
    cfg.terrain = adsb::sim::TerrainGrid::read(terrain_file, why);
    if (!cfg.terrain) {
      std::fprintf(stderr, "adsb-iqsynth: %s: %s\n", terrain_path.c_str(), why.c_str());
      return 1;
    }
    const auto elevation = cfg.terrain->elevation_m(syn.receiver_lat, syn.receiver_lon);
    if (!elevation) {
      std::fprintf(stderr, "adsb-iqsynth: terrain grid has no elevation at the receiver\n");
      return 1;
    }
    syn.receiver_alt_m = static_cast<std::int32_t>(std::lround(*elevation));
  }
  const auto t0 = std::chrono::steady_clock::now();
  adsb::sim::SynthOutput traffic;
  std::vector<adsb::sim::IqTransmitter> fixed_transmitters;
  const bool scheduled = !scenario_path.empty();
  if (scheduled) {
    if (!generated_option.empty()) {
      std::fprintf(stderr, "adsb-iqsynth: %s applies only to generated traffic, without --scenario\n",
                   generated_option.c_str());
      return 1;
    }
    if (!read_scenario(scenario_path, syn, traffic, fixed_transmitters, why)) {
      std::fprintf(stderr, "adsb-iqsynth: %s\n", why.c_str());
      return 1;
    }
    syn.aircraft = static_cast<int>(traffic.aircraft.size());
  } else {
    traffic = adsb::sim::generate(syn);
  }
  const adsb::sim::IqPlan plan = adsb::sim::plan_iq(syn, traffic, cfg, fixed_transmitters);

  if (!meta_path.empty()) {
    std::FILE* m = std::fopen(meta_path.c_str(), "w");
    const std::string meta = adsb::sim::sigmf_meta(syn, cfg, plan, scheduled);
    if (!m || std::fwrite(meta.data(), 1, meta.size(), m) != meta.size() || std::fclose(m) != 0) {
      std::fprintf(stderr, "adsb-iqsynth: cannot write %s\n", meta_path.c_str());
      return 1;
    }
  }

  const bool to_stdout = data_path == "-";
  std::FILE* out = to_stdout ? stdout : std::fopen(data_path.c_str(), "wb");
  if (!out) {
    std::fprintf(stderr, "adsb-iqsynth: cannot create %s\n", data_path.c_str());
    return 1;
  }
  std::FILE* log = to_stdout ? stderr : stdout;

  // Render in batches of `threads` chunks, write them in order.
  const std::uint64_t chunks = (plan.total_samples + adsb::sim::kIqChunkSamples - 1) / adsb::sim::kIqChunkSamples;
  const std::size_t bps = adsb::sim::iq_bytes_per_sample(cfg.format);
  const std::size_t batch = threads;
  std::vector<std::vector<float>> fbuf(batch, std::vector<float>(2 * adsb::sim::kIqChunkSamples));
  std::vector<std::vector<std::uint8_t>> qbuf(batch, std::vector<std::uint8_t>(bps * adsb::sim::kIqChunkSamples));
  std::vector<std::size_t> got(batch);
  std::vector<std::uint64_t> clipped(batch);
  std::uint64_t clipped_total = 0, written = 0;
  for (std::uint64_t c0 = 0; c0 < chunks; c0 += batch) {
    const std::size_t nb = static_cast<std::size_t>(std::min<std::uint64_t>(batch, chunks - c0));
    auto work = [&](std::size_t b) {
      got[b] = adsb::sim::render_iq_chunk(plan, cfg, c0 + b, fbuf[b].data());
      clipped[b] = adsb::sim::quantize_iq(fbuf[b].data(), got[b], cfg.format, qbuf[b].data());
    };
    if (nb == 1) {
      work(0);
    } else {
      std::vector<std::thread> pool;
      for (std::size_t b = 0; b < nb; ++b) pool.emplace_back(work, b);
      for (auto& t : pool) t.join();
    }
    for (std::size_t b = 0; b < nb; ++b) {
      const std::size_t bytes = got[b] * bps;
      if (std::fwrite(qbuf[b].data(), 1, bytes, out) != bytes) {
        std::fprintf(stderr, "adsb-iqsynth: write failed (%s)\n", data_path.c_str());
        return 1;
      }
      written += got[b];
      clipped_total += clipped[b];
    }
  }
  if (to_stdout ? std::fflush(out) != 0 : std::fclose(out) != 0) {
    std::fprintf(stderr, "adsb-iqsynth: write failed (%s)\n", data_path.c_str());
    return 1;
  }
  const double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

  // SNR distribution of the rendered messages.
  std::uint64_t bins[5] = {};  // <0, 0-10, 10-20, 20-30, >=30 dB
  for (const auto& m : plan.messages) {
    const int b = m.snr_db < 0 ? 0 : m.snr_db < 10 ? 1 : m.snr_db < 20 ? 2 : m.snr_db < 30 ? 3 : 4;
    ++bins[b];
  }
  std::fprintf(log, "wrote %s: %llu samples (%s, %.3f MS/s, %.2f s) from %d aircraft\n",
               to_stdout ? "stdout" : data_path.c_str(), static_cast<unsigned long long>(written),
               adsb::sim::iq_format_name(cfg.format), cfg.sample_rate_hz / 1e6, syn.duration_s, syn.aircraft);
  if (!meta_path.empty()) std::fprintf(log, "  metadata %s\n", meta_path.c_str());
  std::fprintf(log,
               "  messages: %llu transmitted, %llu rendered, %llu below %.0f dB SNR, %llu collided (%.1f%%)\n",
               static_cast<unsigned long long>(plan.stats.transmissions),
               static_cast<unsigned long long>(plan.stats.rendered),
               static_cast<unsigned long long>(plan.stats.too_weak), cfg.min_snr_db,
               static_cast<unsigned long long>(plan.stats.collided),
               plan.stats.rendered ? 100.0 * static_cast<double>(plan.stats.collided) /
                                         static_cast<double>(plan.stats.rendered)
                                   : 0.0);
  if (cfg.modeac_rate_hz > 0) {
    std::fprintf(log, "  Mode A/C: %llu replies rendered (%llu below %.0f dB SNR), included above\n",
                 static_cast<unsigned long long>(plan.stats.modeac_replies),
                 static_cast<unsigned long long>(plan.stats.modeac_too_weak), cfg.min_snr_db);
  }
  if (cfg.modeac_fruit_hz > 0 || cfg.modes_fruit_hz > 0) {
    std::fprintf(log, "  fruit: %llu Mode A/C and %llu Mode S replies rendered, included above\n",
                 static_cast<unsigned long long>(plan.stats.modeac_fruit),
                 static_cast<unsigned long long>(plan.stats.modes_fruit));
  }
  std::fprintf(log, "  SNR: <0 dB %llu, 0-10 %llu, 10-20 %llu, 20-30 %llu, >=30 %llu\n",
               static_cast<unsigned long long>(bins[0]), static_cast<unsigned long long>(bins[1]),
               static_cast<unsigned long long>(bins[2]), static_cast<unsigned long long>(bins[3]),
               static_cast<unsigned long long>(bins[4]));
  std::fprintf(log, "  noise %.1f dBm (sigma %.4f of full scale), clipped samples %llu\n", plan.noise_dbm,
               plan.noise_sigma, static_cast<unsigned long long>(clipped_total));
  std::fprintf(log, "  %.2f s (%.1f MS/s with %u threads)\n", secs,
               secs > 0 ? static_cast<double>(written) / secs / 1e6 : 0.0, threads);
  return 0;
}
