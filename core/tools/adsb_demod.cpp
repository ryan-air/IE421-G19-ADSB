// adsb-demod: demodulate a complex IQ recording into Mode S frames.
//
//   adsb-demod INPUT [options]
//
// INPUT is a SigMF recording (NAME.sigmf-data or NAME.sigmf-meta: the format
// and rate come from the metadata), a raw IQ file, or "-" for stdin (raw
// files and stdin need --format and --rate). Frames go out as Beast binary
// (12 MHz timestamps counted from the first sample, like readsb's ifile
// input) and/or readsb-style raw text; statistics and throughput go to
// stderr. With --modeac, Mode A/C replies are demodulated too and written as
// Beast type '1' frames (2-byte code word in readsb's layout, timestamp at
// F2, as readsb --modeac writes them) and as "*XXXX;" raw lines.

#include <cerrno>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "adsb/demod/demod.hpp"

namespace {

using adsb::demod::DemodConfig;
using adsb::demod::Demodulator;
using adsb::demod::SampleFormat;

void usage() {
  std::fprintf(stderr,
               "usage: adsb-demod INPUT [options]\n"
               "  INPUT                 NAME.sigmf-data / NAME.sigmf-meta, a raw IQ file, or - (stdin)\n"
               "  --format F            cu8 | cs8 | cs16 | sc16q11 | cf32 (raw input; SigMF gives it;\n"
               "                        sc16q11 = 12-bit values in 16 bits, readsb SC16Q11)\n"
               "  --rate HZ             sample rate (raw input; default 2.4e6)\n"
               "  --beast FILE|-        write frames as Beast binary\n"
               "  --raw FILE|-          write frames as text (*HEX;)\n"
               "  --fix                 correct one wrong bit in DF11/17/18 frames (known aircraft only)\n"
               "  --weak-bits N         flip up to N bits (0-2) for known DF11/17/18 (default 1);\n"
               "                        clean-track DF17 may try two even at N=1; N=0 disables repairs\n"
               "  --weak-bits-ap        also allow weak-bit flips on Address/Parity replies\n"
               "  --weak-pool N         search N least-certain bit positions (2-8; default 8)\n"
               "  --no-probabilistic-bits  use raw bit margins instead of likelihoods and identity priors\n"
               "  --no-track-position-prior  disable clean-track CPR scoring for extended weak-bit search\n"
               "  --kalman-repair-nis-max N  experimental extended DF17 innovation limit (default 0 = off)\n"
               "  --kalman-repair-rank  compare eligible extended DF17 candidates by RF and Kalman score\n"
               "  --kalman-repair-pool N  extended DF17 pool, 16-24; expansion requires an innovation limit\n"
               "  --kalman-repair-fallback  use the Kalman veto only outside the legacy 16-position search\n"
               "  --position-repair-trace FILE  create a CSV of eligible candidates and emitted repairs\n"
               "  --timing-retry        try finer timing on failed preambles (CRC-clean DF17/18 only)\n"
               "  --no-sequence         no sequence detector when the half-bit reading fails\n"
               "  --phases N            fractional starts tried per sample (default 5)\n"
               "  --magnitude M         exact | lut | ambm (default exact; lut is cu8 only)\n"
               "  --min-signal R        mean preamble pulse / noise floor, magnitude ratio (default 2.0)\n"
               "  --pulse-quiet R       each preamble pulse / quiet parts (default 1.2)\n"
               "  --gate R              first-stage gate, share of the weakest accepted pulse (default 0.9)\n"
               "  --resume-overlap US   after a frame, resume scanning US before its end (default 16)\n"
               "  --address-ttl S       Address/Parity frames need the address seen within S s (default 60)\n"
               "  --first-arrival US    a frame whose direct path failed up to US earlier (garbled by this\n"
               "                        copy, its echo) takes the direct path's time; 0 = off (default 40)\n"
               "  --first-arrival-match C  normalized correlation the direct path needs (default 0.85)\n"
               "  --duplicate-window US drop a copy of a frame emitted up to US earlier (an echo longer\n"
               "                        than the frame); 0 = off (default 200)\n"
               "  --modeac              also demodulate Mode A/C replies (Beast type '1')\n"
               "  --ac-min-signal R     Mode A/C framing pulse level / noise floor (default 3.0)\n"
               "  --ac-band X           Mode A/C uncertain band around the slot decision point (default 0.13)\n"
               "  --ac-max-gap X        Mode A/C gaps between slots must stay below X of the pulse level (default 0.2)\n"
               "  --ac-max-residual E   Mode A/C template residual allowed beyond noise, pulse energies (default 0.3)\n"
               "  --coherent L          carrier-aided detection of known aircraft's weak replies, accepting\n"
               "                        levels 0..L (0 strict CRC, 1 + up to 2 flips, 2 header forced, 3 both);\n"
               "                        off by default; needs complex samples (any input format)\n"
               "  --coherent-t-min X    detection threshold |C|^2 / (noise sum w^2) (default 20)\n"
               "  --coherent-loose      also try gated positions whose preamble failed step 2\n"
               "  --coherent-control    search unused addresses instead (false-accept control)\n"
               "  --quiet               no statistics on stderr\n");
}

bool ends_with(const std::string& s, const char* suffix) {
  const std::size_t n = std::strlen(suffix);
  return s.size() >= n && s.compare(s.size() - n, n, suffix) == 0;
}

void trace_payload(FILE* trace, const std::uint8_t* bytes) {
  for (int i = 0; i < 14; ++i) std::fprintf(trace, "%02X", static_cast<unsigned>(bytes[i]));
}

void trace_candidate(void* context, const adsb::demod::PositionRepairCandidate& candidate) {
  auto* trace = static_cast<FILE*>(context);
  std::fprintf(trace, "candidate,%llu,", static_cast<unsigned long long>(candidate.sample));
  trace_payload(trace, candidate.bytes);
  std::fprintf(trace, ",%d,%d,%d,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g\n",
               candidate.phase, candidate.flipped_bits[0], candidate.flipped_bits[1], candidate.reference_age_s,
               candidate.east_residual_m, candidate.north_residual_m, candidate.forecast_variance_m2,
               candidate.measurement_variance_m2, candidate.innovation_squared, static_cast<double>(candidate.rf_cost),
               candidate.legacy_penalty);
}

// The value of "key": in a JSON text (first occurrence; strings unquoted).
bool json_value(const std::string& text, const std::string& key, std::string& out) {
  const std::size_t k = text.find("\"" + key + "\"");
  if (k == std::string::npos) return false;
  std::size_t i = text.find(':', k + key.size() + 2);  // after the key (which itself holds a colon)
  if (i == std::string::npos) return false;
  ++i;
  while (i < text.size() && (text[i] == ' ' || text[i] == '\n' || text[i] == '\t')) ++i;
  if (i < text.size() && text[i] == '"') {
    const std::size_t e = text.find('"', i + 1);
    if (e == std::string::npos) return false;
    out = text.substr(i + 1, e - i - 1);
    return true;
  }
  std::size_t e = i;
  while (e < text.size() && text[e] != ',' && text[e] != '}' && text[e] != '\n') ++e;
  out = text.substr(i, e - i);
  return true;
}

FILE* open_out(const std::string& path) {
  if (path == "-") return stdout;
  return std::fopen(path.c_str(), "wb");
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    usage();
    return 2;
  }
  std::string input = argv[1];
  if (input == "-h" || input == "--help") {
    usage();
    return 0;
  }
  DemodConfig cfg;
  std::string format_arg, beast_path, raw_path, trace_path;
  bool rate_given = false, quiet = false;
  for (int i = 2; i < argc; ++i) {
    const std::string a = argv[i];
    auto next = [&]() -> const char* {
      if (i + 1 >= argc) {
        std::fprintf(stderr, "adsb-demod: %s needs a value\n", a.c_str());
        std::exit(2);
      }
      return argv[++i];
    };
    auto num = [&]() {
      const char* v = next();
      char* end = nullptr;
      const double d = std::strtod(v, &end);
      if (end == v || *end != '\0') {
        std::fprintf(stderr, "adsb-demod: bad number for %s: %s\n", a.c_str(), v);
        std::exit(2);
      }
      return d;
    };
    if (a == "--format") format_arg = next();
    else if (a == "--rate") { cfg.sample_rate_hz = num(); rate_given = true; }
    else if (a == "--beast") beast_path = next();
    else if (a == "--raw") raw_path = next();
    else if (a == "--fix") cfg.fix_single_bit = true;
    else if (a == "--weak-bits") {
      const double v = num();
      if (!(v >= 0 && v <= 2) || v != std::floor(v)) {
        std::fprintf(stderr, "adsb-demod: --weak-bits must be 0, 1 or 2\n");
        return 2;
      }
      cfg.weak_bits = static_cast<int>(v);
    }
    else if (a == "--weak-bits-ap") cfg.weak_bits_address_parity = true;
    else if (a == "--coherent") {
      const double v = num();
      if (!(v >= 0 && v <= 3) || v != std::floor(v)) {
        std::fprintf(stderr, "adsb-demod: --coherent must be 0, 1, 2 or 3\n");
        return 2;
      }
      cfg.coherent_level = static_cast<int>(v);
    }
    else if (a == "--coherent-t-min") cfg.coherent_t_min = num();
    else if (a == "--coherent-control") cfg.coherent_control = true;
    else if (a == "--coherent-loose") cfg.coherent_loose = true;
    else if (a == "--weak-pool") {
      const double v = num();
      if (!(v >= 2 && v <= 8) || v != std::floor(v)) {
        std::fprintf(stderr, "adsb-demod: --weak-pool must be an integer in [2, 8]\n");
        return 2;
      }
      cfg.weak_pool = static_cast<int>(v);
    }
    else if (a == "--no-probabilistic-bits") cfg.probabilistic_bits = false;
    else if (a == "--no-track-position-prior") cfg.track_position_prior = false;
    else if (a == "--kalman-repair-nis-max") cfg.kalman_repair_nis_max = num();
    else if (a == "--kalman-repair-rank") cfg.kalman_repair_rank = true;
    else if (a == "--kalman-repair-fallback") cfg.kalman_repair_fallback = true;
    else if (a == "--kalman-repair-pool") {
      const double v = num();
      if (!(v >= 16.0 && v <= 24.0) || v != std::floor(v)) {
        std::fprintf(stderr, "adsb-demod: --kalman-repair-pool must be an integer in [16, 24]\n");
        return 2;
      }
      cfg.kalman_repair_pool = static_cast<int>(v);
    }
    else if (a == "--position-repair-trace") trace_path = next();
    else if (a == "--timing-retry") cfg.timing_retry = true;
    else if (a == "--no-sequence") cfg.sequence_detector = false;
    else if (a == "--phases") {
      const double v = num();
      if (!(v >= 1 && v <= 16) || v != std::floor(v)) {
        std::fprintf(stderr, "adsb-demod: --phases must be an integer in [1, 16]\n");
        return 2;
      }
      cfg.phases = static_cast<int>(v);
    }
    else if (a == "--magnitude") {
      const std::string m = next();
      if (m == "exact") cfg.magnitude = adsb::demod::Magnitude::kExact;
      else if (m == "lut") cfg.magnitude = adsb::demod::Magnitude::kLut;
      else if (m == "ambm") cfg.magnitude = adsb::demod::Magnitude::kAlphaMaxBetaMin;
      else { std::fprintf(stderr, "adsb-demod: --magnitude exact|lut|ambm\n"); return 2; }
    }
    else if (a == "--min-signal") cfg.min_signal_ratio = num();
    else if (a == "--pulse-quiet") cfg.min_pulse_quiet = num();
    else if (a == "--gate") cfg.gate_ratio = num();
    else if (a == "--resume-overlap") cfg.resume_overlap_us = num();
    else if (a == "--address-ttl") cfg.address_ttl_s = num();
    else if (a == "--first-arrival") cfg.first_arrival_us = num();
    else if (a == "--first-arrival-match") cfg.first_arrival_match = num();
    else if (a == "--duplicate-window") cfg.duplicate_window_us = num();
    else if (a == "--modeac") cfg.mode_ac = true;
    else if (a == "--ac-min-signal") cfg.ac_min_signal_ratio = num();
    else if (a == "--ac-band") cfg.ac_decision_band = num();
    else if (a == "--ac-max-gap") cfg.ac_max_gap = num();
    else if (a == "--ac-max-residual") cfg.ac_max_residual = num();
    else if (a == "--quiet") quiet = true;
    else { std::fprintf(stderr, "adsb-demod: unknown option %s\n", a.c_str()); usage(); return 2; }
  }

  SampleFormat fmt = SampleFormat::kCu8;
  std::string data_path = input;
  if (ends_with(input, ".sigmf-meta") || ends_with(input, ".sigmf-data")) {
    const std::string base = input.substr(0, input.size() - 11);
    data_path = base + ".sigmf-data";
    std::ifstream mf(base + ".sigmf-meta");
    if (!mf) {
      std::fprintf(stderr, "adsb-demod: cannot read %s.sigmf-meta\n", base.c_str());
      return 1;
    }
    std::stringstream ss;
    ss << mf.rdbuf();
    const std::string meta = ss.str();
    std::string dt, rate;
    if (!json_value(meta, "core:datatype", dt) || !adsb::demod::parse_format(dt, fmt)) {
      std::fprintf(stderr, "adsb-demod: unsupported or missing core:datatype in the metadata\n");
      return 1;
    }
    if (!rate_given) {
      if (!json_value(meta, "core:sample_rate", rate)) {
        std::fprintf(stderr, "adsb-demod: no core:sample_rate in the metadata\n");
        return 1;
      }
      char* end = nullptr;
      cfg.sample_rate_hz = std::strtod(rate.c_str(), &end);
      if (end == rate.c_str()) {
        std::fprintf(stderr, "adsb-demod: bad core:sample_rate in the metadata: %s\n", rate.c_str());
        return 1;
      }
    }
    if (!format_arg.empty() && !adsb::demod::parse_format(format_arg, fmt)) {
      std::fprintf(stderr, "adsb-demod: unknown format %s\n", format_arg.c_str());
      return 2;
    }
  } else {
    if (format_arg.empty()) {
      std::fprintf(stderr, "adsb-demod: raw input needs --format\n");
      return 2;
    }
    if (!adsb::demod::parse_format(format_arg, fmt)) {
      std::fprintf(stderr, "adsb-demod: unknown format %s\n", format_arg.c_str());
      return 2;
    }
  }
  std::string why;
  if (!adsb::demod::validate(cfg, &why)) {
    std::fprintf(stderr, "adsb-demod: %s\n", why.c_str());
    return 2;
  }

  if (beast_path == "-" && raw_path == "-") {
    std::fprintf(stderr, "adsb-demod: --beast - and --raw - would mix binary and text on stdout\n");
    return 2;
  }
  if (!trace_path.empty() && (trace_path == "-" || trace_path == raw_path || trace_path == beast_path ||
                              trace_path == data_path)) {
    std::fprintf(stderr, "adsb-demod: --position-repair-trace requires a separate file path\n");
    return 2;
  }
  FILE* in = data_path == "-" ? stdin : std::fopen(data_path.c_str(), "rb");
  if (!in) {
    std::fprintf(stderr, "adsb-demod: cannot open %s\n", data_path.c_str());
    return 1;
  }
  FILE* beast = nullptr;
  FILE* raw = nullptr;
  if (!beast_path.empty() && !(beast = open_out(beast_path))) {
    std::fprintf(stderr, "adsb-demod: cannot write %s\n", beast_path.c_str());
    return 1;
  }
  if (!raw_path.empty() && !(raw = open_out(raw_path))) {
    std::fprintf(stderr, "adsb-demod: cannot write %s\n", raw_path.c_str());
    return 1;
  }
  FILE* trace = nullptr;
  if (!trace_path.empty()) {
    trace = std::fopen(trace_path.c_str(), "wx");
    if (!trace) {
      std::fprintf(stderr, "adsb-demod: cannot create %s: %s\n", trace_path.c_str(), std::strerror(errno));
      return 1;
    }
    std::fputs("event,sample,payload,phase,bit1,bit2,reference_age_s,east_m,north_m,forecast_variance_m2,"
               "measurement_variance_m2,innovation_squared,rf_cost,legacy_penalty\n", trace);
    cfg.position_repair_observer = trace_candidate;
    cfg.position_repair_context = trace;
  }

  Demodulator demod(cfg);
  const std::size_t bps = adsb::demod::bytes_per_sample(fmt);
  std::vector<std::uint8_t> chunk(cfg.block_samples * bps);
  std::vector<std::uint8_t> beast_buf;
  std::size_t carry = 0;  // bytes of a partial sample from the previous read
  double busy_s = 0.0;
  bool write_failed = false;
  auto emit = [&](std::span<const adsb::demod::DemodFrame> frames) {
    for (const auto& f : frames) {
      if (beast) adsb::demod::to_beast(f, cfg.sample_rate_hz, beast_buf);
      if (raw) {
        std::fputc('*', raw);
        for (int i = 0; i < f.len; ++i) std::fprintf(raw, "%02X", f.bytes[i]);
        std::fputs(";\n", raw);
      }
      if (trace && f.position_repaired) {
        std::fprintf(trace, "emitted,%.12f,", f.sample_pos);
        trace_payload(trace, f.bytes);
        std::fprintf(trace, ",,%d,%d,,,,,,,,\n", f.flipped_bits[0], f.flipped_bits[1]);
      }
    }
    if (beast && !beast_buf.empty()) {
      if (std::fwrite(beast_buf.data(), 1, beast_buf.size(), beast) != beast_buf.size()) write_failed = true;
      beast_buf.clear();
    }
  };
  for (;;) {
    const std::size_t got = std::fread(chunk.data() + carry, 1, chunk.size() - carry, in);
    const std::size_t have = carry + got;
    const std::size_t n = have / bps;
    if (n > 0) {
      const auto t0 = std::chrono::steady_clock::now();
      const auto frames = demod.feed(chunk.data(), n, fmt);
      busy_s += std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
      emit(frames);
    }
    carry = have - n * bps;
    if (carry) std::memmove(chunk.data(), chunk.data() + n * bps, carry);
    if (got == 0) break;
  }
  {
    const auto t0 = std::chrono::steady_clock::now();
    const auto frames = demod.flush();
    busy_s += std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    emit(frames);
  }
  const bool read_failed = std::ferror(in) != 0;
  if (in != stdin) std::fclose(in);
  if (raw && std::ferror(raw)) write_failed = true;
  if (beast && beast != stdout && std::fclose(beast) != 0) write_failed = true;
  if (raw && raw != stdout && std::fclose(raw) != 0) write_failed = true;
  if (trace && std::fclose(trace) != 0) write_failed = true;
  if ((beast == stdout || raw == stdout) && std::fflush(stdout) != 0) write_failed = true;
  if (carry) std::fprintf(stderr, "adsb-demod: warning: %zu trailing bytes are not a whole sample (ignored)\n", carry);

  if (!quiet) {
    const auto& s = demod.stats();
    std::fprintf(stderr, "adsb-demod: %llu samples (%.2f s at %.3f MS/s, %s), %llu frames",
                 static_cast<unsigned long long>(s.samples), static_cast<double>(s.samples) / cfg.sample_rate_hz,
                 cfg.sample_rate_hz / 1e6, adsb::demod::format_name(fmt), static_cast<unsigned long long>(s.frames));
    std::fprintf(stderr, ", %llu of them by the sequence detector", static_cast<unsigned long long>(s.sequence_decoded));
    if (cfg.fix_single_bit) {
      std::fprintf(stderr, " (%llu with one bit fixed; %llu fixable dropped: unknown address)",
                   static_cast<unsigned long long>(s.corrected), static_cast<unsigned long long>(s.fix_unknown));
    }
    if (cfg.weak_bits > 0) std::fprintf(stderr, " (%llu by weak-bit flips)", static_cast<unsigned long long>(s.weak_flipped));
    if (cfg.timing_retry) {
      std::fprintf(stderr, " (%llu by timing retry, %llu preambles retried)",
                   static_cast<unsigned long long>(s.timing_recovered), static_cast<unsigned long long>(s.timing_retries));
    }
    if (cfg.coherent_level >= 0) {
      std::fprintf(stderr,
                   "\n  coherent: %llu frames (L0 %llu, L1 %llu, L2 %llu, L3 %llu), %llu superseded by the magnitude path; "
                   "%llu candidates, %llu decodes, %llu carrier estimates",
                   static_cast<unsigned long long>(s.coherent_frames), static_cast<unsigned long long>(s.coherent_by_level[0]),
                   static_cast<unsigned long long>(s.coherent_by_level[1]), static_cast<unsigned long long>(s.coherent_by_level[2]),
                   static_cast<unsigned long long>(s.coherent_by_level[3]),
                   static_cast<unsigned long long>(s.coherent_superseded), static_cast<unsigned long long>(s.coherent_candidates),
                   static_cast<unsigned long long>(s.coherent_tries), static_cast<unsigned long long>(s.coherent_estimates));
    }
    std::fprintf(stderr, "\n  echoes: %llu frames moved to their direct path, %llu duplicates dropped",
                 static_cast<unsigned long long>(s.retimed), static_cast<unsigned long long>(s.duplicates));
    std::fprintf(stderr, "\n  by format:");
    for (int df = 0; df < 32; ++df) {
      if (s.by_df[df]) std::fprintf(stderr, " DF%d %llu", df, static_cast<unsigned long long>(s.by_df[df]));
    }
    if (cfg.mode_ac) {
      std::fprintf(stderr, "\n  Mode A/C: %llu replies (gated %llu positions, %llu under Mode S frames, %llu with a framing pair, "
                   "%llu rejected as garbled)",
                   static_cast<unsigned long long>(s.ac_frames), static_cast<unsigned long long>(s.ac_gated),
                   static_cast<unsigned long long>(s.ac_in_mode_s), static_cast<unsigned long long>(s.ac_framing),
                   static_cast<unsigned long long>(s.ac_garbled));
    }
    std::fprintf(stderr, "\n  noise floor %.5f of full scale (%.1f dBFS)", static_cast<double>(demod.noise_floor()),
                 demod.noise_floor() > 0 ? 20.0 * std::log10(static_cast<double>(demod.noise_floor())) : -999.0);
    std::fprintf(stderr, "\n  gated %llu positions, %llu preambles, %llu failed the check (%llu unknown address)\n",
                 static_cast<unsigned long long>(s.gated), static_cast<unsigned long long>(s.preambles),
                 static_cast<unsigned long long>(s.bad_crc), static_cast<unsigned long long>(s.unknown_address));
    const double ns = s.samples ? busy_s * 1e9 / static_cast<double>(s.samples) : 0.0;
    std::fprintf(stderr, "  throughput: %.2f ns/sample (%.1f MS/s, %.1fx real time; magnitude %s, one thread)\n", ns,
                 ns > 0 ? 1e3 / ns : 0.0, ns > 0 ? 1e9 / ns / cfg.sample_rate_hz : 0.0,
                 adsb::demod::magnitude_name(cfg.magnitude));
  }
  if (read_failed) {
    std::fprintf(stderr, "adsb-demod: read error on %s\n", data_path.c_str());
    return 1;
  }
  if (write_failed) {
    std::fprintf(stderr, "adsb-demod: write error (output incomplete)\n");
    return 1;
  }
  return 0;
}
