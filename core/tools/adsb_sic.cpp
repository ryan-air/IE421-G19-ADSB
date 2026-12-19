// adsb-sic: successive interference cancellation, offline.
//
//   adsb-sic INPUT [--format F --rate HZ] [--beast FILE] [--additions FILE] [options]
//
// Pass 1 is the normal demodulator. Every frame it decodes is a "donor":
// its bytes say exactly which half-bits carried a pulse, so its waveform can
// be rebuilt and subtracted from the complex samples. A second demodulator
// then reads the residual stream, where replies that were hidden under a
// stronger one may now decode. Frames it finds that pass 1 did not (same
// bytes within --duplicate-us) are the additions.
//
// Donor model (per frame, on the original complex samples):
//   1. carrier frequency f: adsb/demod/carrier.hpp for Mode S; for a Mode
//      A/C reply (--modeac) the peak over a 4 kHz grid plus a parabola;
//   2. the ideal pulse train (Mode S: preamble + one pulse per bit; Mode
//      A/C: the code's slots) times exp(j 2 pi f t), integrated over each
//      sample's interval: x_k;
//   3. y_k ~ g_k sum_m h_m x_{k-m}: a short complex FIR h (2L+1 taps:
//      amplitude, carrier phase, fractional timing, receiver filter) and,
//      with --seg-us > 0, a slowly varying complex gain g (piecewise linear),
//      fitted by alternating least squares, then --robust Huber-weighted
//      refits;
//   4. the model is subtracted from the residual stream.
// Clipped samples (|I| or |Q| >= --clip-level, default 0.99 of full scale)
// are left out of the carrier estimate (CarrierConfig::clip_level, the same
// threshold) and of the fit. The levels are those of to_complex(): integer
// formats are scaled to +-1 full scale, cf32 is taken as it is. A cf32 file
// at another scale (say +-1000) would have nearly every pulse sample above
// 0.99 and cancel nothing, so a run is refused when more than a quarter of
// the first block's samples (or of a shorter input) are at the clip level:
// give such files --clip-level in their own units.
//
// On the professor's November 30 recording the subtraction removes about
// 13 dB of strong replies (25 dB SNR and up) and at most about 20 dB. Real
// transponder pulses jitter from pulse to pulse, about 6 % in amplitude and
// 0.06 rad in phase (strong isolated DF17s, at most 3 per aircraft, Nov 30
// and Dec 14), which no linear model of the reply can follow: that alone
// leaves about -21 dB, close to the best cases. Why typical strong replies
// stop near 13 dB is not established. The slowly varying gain absorbs part
// of a hidden reply, so it is off by default.
//
// --erasures adds a search under each cancelled Mode S donor for a hidden
// DF17 whose half-chips the donor's leftover could swamp: those bits are
// solved from the CRC (adsb/modes/crc_erasure.hpp), and a frame is kept only
// for an address already seen in clean pass-1 DF17/18 frames.
//
// Both demodulators use the same settings. The residual demodulator learns
// addresses only from its own frames, so Address/Parity additions are rare.
// --no-cancel feeds the unchanged samples to pass 2 (control: must add 0).
//
// Output: Beast files (--beast, --additions, --primary) carry no flags, so
// a frame whose bits were solved from the CRC looks as clean as any other
// there. --recording writes the same frames as --beast to an .adsbrec
// (format version 2) whose per-record flags say what was changed upstream:
// erasure frames are marked repaired, demodulator frames keep their own
// marks (single-bit repair, weak bits flipped). The track engine then trusts
// them as little as frames it repaired itself: they never create or confirm
// a track. rx_ns is the frame's end on the sample clock (ns from sample 0),
// radio_ts its start in 12 MHz ticks, as adsb-live --iq records them.

#include <algorithm>
#include <chrono>
#include <cmath>
#include <complex>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <deque>
#include <numbers>
#include <unordered_set>
#include <vector>

#include "adsb/demod/carrier.hpp"
#include "adsb/demod/demod.hpp"
#include "adsb/ingest/iq_source.hpp"
#include "adsb/modes/crc_erasure.hpp"
#include "adsb/modes/mode_ac.hpp"
#include "adsb/record/recording.hpp"

namespace {

using adsb::demod::DemodFrame;
using adsb::demod::SampleFormat;
using cd = std::complex<double>;

void usage() {
  std::fprintf(stderr,
               "usage: adsb-sic INPUT [options]\n"
               "  INPUT                NAME.sigmf-data / NAME.sigmf-meta, a raw IQ file, or - (stdin)\n"
               "  --format F           cu8, cs8, cs16, sc16q11, cf32 (raw input)\n"
               "  --rate HZ            sample rate (raw input; default 2.4e6)\n"
               "  --beast FILE         pass-1 frames plus additions, in time order (Beast binary)\n"
               "  --additions FILE     additions only (Beast binary)\n"
               "  --primary FILE       pass-1 frames only (Beast binary)\n"
               "  --recording FILE     the --beast frames as an .adsbrec (v2) with upstream flags:\n"
               "                       erasure frames marked repaired (Beast has no flag field)\n"
               "  --clip-level F       samples with |I| or |Q| >= F are clipped: not used in the carrier\n"
               "                       estimate or the fit (default 0.99; cf32 at another scale: its units)\n"
               "  --donor-csv FILE     one row per fitted donor (diagnostics)\n"
               "  --residual FILE      write the residual stream (cf32) pass 2 reads\n"
               "  --taps L             FIR half-length of the donor model (0..8, default 2)\n"
               "  --seg-us US          knot spacing of the slowly varying gain (0 = constant, the default)\n"
               "  --iterations N       alternating fits of filter and gain (default 3)\n"
               "  --known FILE         extra known addresses, one hex per line (tests)\n"
               "  --erasures           also search under each cancelled donor with CRC erasure filling\n"
               "  --max-erasures N     most CRC-solved bits per hidden frame (default 12, at most 24)\n"
               "  --leftover F         expected leftover share of a cancelled donor (default 0.25)\n"
               "  --erase-share F      erase a half-chip when leftover exceeds F x the hidden amplitude (default 0.25)\n"
               "  --robust N           Huber-weighted refits (default 2; 0 = plain least squares)\n"
               "  --huber C            Huber threshold in robust sigmas (default 1.5)\n"
               "  --min-donor-snr DB   only frames at least this strong are cancelled (default 0)\n"
               "  --duplicate-us US    an addition must differ from pass-1 frames within US (default 200)\n"
               "  --weak-bits N        demodulator weak-bit flips, both passes (0..2, default 1)\n"
               "  --modeac             also demodulate Mode A/C replies (both passes) and cancel them\n"
               "  --no-cancel-ac       with --modeac: decode Mode A/C but cancel only Mode S\n"
               "  --no-cancel          control: pass 2 reads the unchanged samples\n");
}

bool parse_number(const char* v, double& out) {
  char* end = nullptr;
  out = std::strtod(v, &end);
  return end != v && *end == '\0' && std::isfinite(out);
}

// Solves the n x n complex system a x = b in place (partial pivoting).
bool solve(std::vector<cd>& a, std::vector<cd>& b, int n) {
  const auto at = [&](int r, int c) -> cd& { return a[static_cast<std::size_t>(r * n + c)]; };
  for (int c = 0; c < n; ++c) {
    int p = c;
    for (int r = c + 1; r < n; ++r)
      if (std::abs(at(r, c)) > std::abs(at(p, c))) p = r;
    if (std::abs(at(p, c)) < 1e-300) return false;
    if (p != c) {
      for (int k = 0; k < n; ++k) std::swap(at(p, k), at(c, k));
      std::swap(b[static_cast<std::size_t>(p)], b[static_cast<std::size_t>(c)]);
    }
    for (int r = c + 1; r < n; ++r) {
      const cd f = at(r, c) / at(c, c);
      if (f == cd{}) continue;
      for (int k = c; k < n; ++k) at(r, k) -= f * at(c, k);
      b[static_cast<std::size_t>(r)] -= f * b[static_cast<std::size_t>(c)];
    }
  }
  for (int r = n - 1; r >= 0; --r) {
    cd s = b[static_cast<std::size_t>(r)];
    for (int k = r + 1; k < n; ++k) s -= at(r, k) * b[static_cast<std::size_t>(k)];
    b[static_cast<std::size_t>(r)] = s / at(r, r);
  }
  return true;
}

struct Cand {
  std::uint8_t bytes[14];
  double pos, amp;
  int erased;
};

struct Stats {
  std::uint64_t searched = 0, preambles = 0, too_many = 0, inconsistent = 0, solved = 0, unknown_icao = 0, erasure_frames = 0;
  std::uint64_t donors = 0, ac_donors = 0, fitted = 0, no_carrier = 0, too_late = 0, singular = 0, echo = 0, weak = 0;
  std::vector<double> cancel_db;  // energy before / after over each fitted span
};

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2) {
    usage();
    return 2;
  }
  const std::string input = argv[1];
  if (input == "-h" || input == "--help") {
    usage();
    return 0;
  }
  adsb::demod::DemodConfig dcfg;
  std::string format_arg, beast_path, add_path, primary_path, donor_csv, dump_path, known_path, rec_path;
  bool rate_given = false, cancel = true, cancel_ac = true;
  int taps = 2, iterations = 3, robust = 2, max_erasures = 12;
  bool erasures = false;
  double leftover = 0.25, erase_share = 0.25, min_ratio = 3.0;
  double huber = 1.5;
  double clip_level = 0.99;
  double seg_us = 0.0;
  double min_snr = 0.0, dup_us = 200.0;
  for (int i = 2; i < argc; ++i) {
    const std::string a = argv[i];
    auto next = [&]() -> const char* {
      if (i + 1 >= argc) {
        std::fprintf(stderr, "adsb-sic: %s needs a value\n", a.c_str());
        std::exit(2);
      }
      return argv[++i];
    };
    auto num = [&]() {
      const char* v = next();
      double d;
      if (!parse_number(v, d)) {
        std::fprintf(stderr, "adsb-sic: bad number for %s: %s\n", a.c_str(), v);
        std::exit(2);
      }
      return d;
    };
    auto int_in = [&](int lo_v, int hi_v) {
      const double d = num();
      if (!(d >= lo_v && d <= hi_v && d == std::floor(d))) {
        std::fprintf(stderr, "adsb-sic: %s must be an integer %d..%d\n", a.c_str(), lo_v, hi_v);
        std::exit(2);
      }
      return static_cast<int>(d);
    };
    if (a == "--format") format_arg = next();
    else if (a == "--rate") { dcfg.sample_rate_hz = num(); rate_given = true; }
    else if (a == "--beast") beast_path = next();
    else if (a == "--additions") add_path = next();
    else if (a == "--primary") primary_path = next();
    else if (a == "--recording") rec_path = next();
    else if (a == "--clip-level") clip_level = num();
    else if (a == "--donor-csv") donor_csv = next();
    else if (a == "--residual") dump_path = next();
    else if (a == "--taps") {
      const double t = num();
      if (!(t >= 0 && t <= 8 && t == std::floor(t))) {
        std::fprintf(stderr, "adsb-sic: --taps must be an integer 0..8\n");
        return 2;
      }
      taps = static_cast<int>(t);
    }
    else if (a == "--seg-us") seg_us = num();
    else if (a == "--iterations") iterations = int_in(1, 20);
    else if (a == "--robust") robust = int_in(0, 10);
    else if (a == "--erasures") erasures = true;
    else if (a == "--known") known_path = next();
    else if (a == "--max-erasures") max_erasures = int_in(0, 24);
    else if (a == "--leftover") leftover = num();
    else if (a == "--erase-share") erase_share = num();
    else if (a == "--huber") huber = num();
    else if (a == "--min-donor-snr") min_snr = num();
    else if (a == "--duplicate-us") dup_us = num();
    else if (a == "--weak-bits") {
      const double w = num();
      if (!(w >= 0 && w <= 2 && w == std::floor(w))) {
        std::fprintf(stderr, "adsb-sic: --weak-bits must be 0, 1 or 2\n");
        return 2;
      }
      dcfg.weak_bits = static_cast<int>(w);
    }
    else if (a == "--no-cancel") cancel = false;
    else if (a == "--modeac") dcfg.mode_ac = true;
    else if (a == "--no-cancel-ac") cancel_ac = false;
    else { std::fprintf(stderr, "adsb-sic: unknown option %s\n", a.c_str()); usage(); return 2; }
  }
  if (!(max_erasures >= 0 && max_erasures <= 24) || !(iterations >= 1 && iterations <= 20) || !(robust >= 0 && robust <= 10) ||
      !(huber > 0 && huber <= 100) || !(seg_us >= 0 && seg_us <= 120) || !(leftover >= 0 && leftover <= 10) ||
      !(erase_share > 0 && erase_share <= 10) || !(clip_level > 0 && clip_level <= 1e9)) {
    std::fprintf(stderr, "adsb-sic: an option is out of range (see --help)\n");
    return 2;
  }
  if (!(dup_us >= 0 && dup_us <= 10000)) {
    std::fprintf(stderr, "adsb-sic: --duplicate-us must be in [0, 10000]\n");
    return 2;
  }

  SampleFormat fmt = SampleFormat::kCu8;
  std::string data_path = input;
  const bool sigmf = input.size() > 11 && (input.compare(input.size() - 11, 11, ".sigmf-meta") == 0 ||
                                           input.compare(input.size() - 11, 11, ".sigmf-data") == 0);
  if (sigmf) {
    double rate = 0.0;
    std::string err;
    if (!adsb::ingest::read_sigmf(input, data_path, fmt, rate, &err)) {
      std::fprintf(stderr, "adsb-sic: %s\n", err.c_str());
      return 1;
    }
    if (!rate_given) dcfg.sample_rate_hz = rate;
  }
  if (!format_arg.empty() && !adsb::demod::parse_format(format_arg, fmt)) {
    std::fprintf(stderr, "adsb-sic: unknown format %s\n", format_arg.c_str());
    return 2;
  }
  if (!sigmf && format_arg.empty()) {
    std::fprintf(stderr, "adsb-sic: raw input needs --format\n");
    return 2;
  }
  adsb::demod::CarrierConfig ccfg;
  ccfg.sample_rate_hz = dcfg.sample_rate_hz;
  ccfg.clip_level = clip_level;
  std::string why;
  if (!adsb::demod::validate(dcfg, &why) || !adsb::demod::validate(ccfg, &why)) {
    std::fprintf(stderr, "adsb-sic: %s\n", why.c_str());
    return 2;
  }

  FILE* in = data_path == "-" ? stdin : std::fopen(data_path.c_str(), "rb");
  if (!in) {
    std::fprintf(stderr, "adsb-sic: cannot read %s\n", data_path.c_str());
    return 1;
  }

  adsb::demod::Demodulator pass1(dcfg), pass2(dcfg);
  adsb::demod::CarrierEstimator est(ccfg);
  const double fs = dcfg.sample_rate_hz;
  const double spu = fs / 1e6;
  const std::size_t block = dcfg.block_samples;
  const std::size_t bps = adsb::demod::bytes_per_sample(fmt);
  // History of original (orig) and residual (res) complex samples, absolute
  // index base .. base + n. Pass-1 frames can come out one feed() later
  // than the samples that hold them, so residual samples are released to
  // pass 2 only `hold` samples behind pass 1.
  const std::size_t hold = 3 * block;
  const std::size_t cap = 8 * block;
  std::vector<float> orig(2 * cap), res(2 * cap), mod(cap), mag1(cap), mag(block);
  std::int64_t base = 0;
  std::size_t n_hist = 0;
  std::int64_t released = 0;  // pass 2 has read samples < released

  std::vector<std::uint8_t> chunk(block * bps);
  std::vector<float> cplx(2 * block);
  std::vector<DemodFrame> f1, f2, fe;
  std::vector<Cand> cands;
  std::unordered_set<std::uint32_t> known;
  std::deque<std::pair<double, double>> search_q;
  if (!known_path.empty()) {
    FILE* kf = std::fopen(known_path.c_str(), "r");
    if (!kf) {
      std::fprintf(stderr, "adsb-sic: cannot read %s\n", known_path.c_str());
      return 1;
    }
    unsigned v = 0;
    while (std::fscanf(kf, "%x%*[^\n]", &v) == 1) known.insert(v & 0xFFFFFFu);
    std::fclose(kf);
  }
  Stats st;
  double ab[116], bb[116];
  std::vector<cd> x, ata, atb, h, gain, z, rowbuf, ac_y;
  std::vector<double> ac_t, wts, resid;
  const int ntap = 2 * taps + 1;
  FILE* csv = nullptr;
  if (!donor_csv.empty()) {
    if (!(csv = std::fopen(donor_csv.c_str(), "w"))) {
      std::fprintf(stderr, "adsb-sic: cannot write %s\n", donor_csv.c_str());
      return 1;
    }
    std::fprintf(csv, "sample_pos,df,snr_db,freq_hz,sigma_hz,coherence,phase_rms_rad,cancel_db\n");
  }

  auto sample = [](const std::vector<float>& v, std::size_t k) {
    return cd(static_cast<double>(v[2 * k]), static_cast<double>(v[2 * k + 1]));
  };
  auto clipped = [&](std::size_t k) {
    return std::fabs(static_cast<double>(orig[2 * k])) >= clip_level ||
           std::fabs(static_cast<double>(orig[2 * k + 1])) >= clip_level;
  };

  // Donors are fitted on the original samples. Fitting on the residual
  // (what earlier donors left) gave byte-identical output on a 400-aircraft
  // scene and on planted real replies: decoded donors rarely overlap.
  const std::vector<float>& fit_src = orig;
  auto cancel_frame = [&](const DemodFrame& f) {
    ++st.donors;
    if (f.echo_delay_us > 0.0f) { ++st.echo; return; }
    if (static_cast<double>(f.snr_db) < min_snr) { ++st.weak; return; }
    const bool ac = f.len == 2;
    int np = 0;
    double span = 0.0;
    if (!ac) {
      np = adsb::demod::CarrierEstimator::pulse_intervals_us(f.bytes, f.len, ab, bb);
      span = (8.0 + 8.0 * f.len) * spu;
    } else {
      // Mode A/C: pulses 0.45 us wide in slots 1.45 us apart from F1.
      const auto code = static_cast<std::uint16_t>(f.bytes[0] << 8 | f.bytes[1]);
      const std::uint32_t pulses = adsb::modes::mode_ac_pulses(code);
      for (int k = 0; k < adsb::modes::kModeAcSlots; ++k) {
        if ((pulses >> k & 1u) == 0) continue;
        ab[np] = k * adsb::modes::kModeAcSlotUs;
        bb[np] = ab[np] + adsb::modes::kModeAcPulseUs;
        ++np;
      }
      span = adsb::modes::mode_ac_duration_us(code) * spu;
      ++st.ac_donors;
    }
    const auto lo = static_cast<std::int64_t>(std::floor(f.sample_pos)) - taps - 1;
    const auto hi = static_cast<std::int64_t>(std::ceil(f.sample_pos + span)) + taps + 1;
    if (lo < std::max(base, released) || hi >= base + static_cast<std::int64_t>(n_hist)) { ++st.too_late; return; }
    adsb::demod::CarrierEstimate e;
    if (!ac) {
      e = est.estimate(orig.data(), base, n_hist, f);
    } else {
      // Too few pulses for the Mode S estimator: the peak of the sum over
      // the samples mostly inside a pulse on a 4 kHz grid, then a parabola.
      ac_y.clear();
      ac_t.clear();
      for (int p = 0; p < np; ++p) {
        const auto k0 = static_cast<std::int64_t>(std::ceil(f.sample_pos + ab[p] * spu));
        const auto k1 = static_cast<std::int64_t>(std::floor(f.sample_pos + bb[p] * spu));
        for (std::int64_t k = k0; k <= k1; ++k) {
          const auto hk = static_cast<std::size_t>(k - base);
          if (clipped(hk)) continue;
          ac_y.push_back(sample(orig, hk));
          ac_t.push_back(static_cast<double>(k) - f.sample_pos);
        }
      }
      if (ac_y.size() >= 3) {
        const double step = 4000.0;
        const int half = static_cast<int>(fs / 2 / step);
        auto power = [&](double hz) {
          cd sum{};
          const double ww = 2.0 * std::numbers::pi * hz / fs;
          for (std::size_t i = 0; i < ac_y.size(); ++i) sum += ac_y[i] * std::exp(cd(0.0, -ww * ac_t[i]));
          return std::norm(sum);
        };
        int best = 0;
        double pb = -1.0;
        for (int g = -half; g < half; ++g) {
          const double pw = power(g * step);
          if (pw > pb) { pb = pw; best = g; }
        }
        const double pm = power((best - 1) * step), pp = power((best + 1) * step);
        const double den = pm - 2 * pb + pp;
        e.freq_hz = best * step + (den < 0 ? step * std::clamp(0.5 * (pm - pp) / den, -0.5, 0.5) : 0.0);
        e.ok = true;
      }
    }
    if (!e.ok) { ++st.no_carrier; return; }
    // x over [lo - taps, hi + taps]: each sample k covers [k - 0.5, k + 0.5).
    const double w = 2.0 * std::numbers::pi * e.freq_hz / fs;  // rad per sample
    const std::int64_t xlo = lo - taps, xhi = hi + taps;
    x.assign(static_cast<std::size_t>(xhi - xlo + 1), cd{});
    for (int p = 0; p < np; ++p) {
      const double a = ab[p] * spu, b = bb[p] * spu;  // samples from the preamble start
      const auto k0 = static_cast<std::int64_t>(std::floor(f.sample_pos + a + 0.5));
      const auto k1 = static_cast<std::int64_t>(std::floor(f.sample_pos + b + 0.5));
      for (std::int64_t k = k0; k <= k1; ++k) {
        if (k < xlo || k > xhi) continue;
        const double u0 = std::max(a, static_cast<double>(k) - 0.5 - f.sample_pos);
        const double u1 = std::min(b, static_cast<double>(k) + 0.5 - f.sample_pos);
        if (u1 <= u0) continue;
        cd v;
        if (std::fabs(w) < 1e-12) v = cd(u1 - u0, 0.0);
        else v = (std::exp(cd(0.0, w * u1)) - std::exp(cd(0.0, w * u0))) / cd(0.0, w);
        x[static_cast<std::size_t>(k - xlo)] += v;
      }
    }
    // Model m_k = g_k * sum_m h_m x_{k-m}: a short FIR h (filter shape,
    // timing, amplitude, phase) and a slowly varying complex gain g
    // (piecewise linear, knots every seg samples) for amplitude droop and
    // phase wander within the reply. Fitted by alternating least squares
    // over rows k in [lo, hi] (unclipped samples).
    const auto rows = static_cast<std::size_t>(hi - lo + 1);
    const auto xat = [&](std::int64_t j) { return j < xlo || j > xhi ? cd{} : x[static_cast<std::size_t>(j - xlo)]; };
    const double seg = seg_us * spu;
    const int nknot = seg > 0 ? static_cast<int>(std::ceil(static_cast<double>(rows - 1) / seg)) + 1 : 1;
    const auto hat = [&](std::int64_t k, int s) {
      if (seg <= 0) return 1.0;
      const double u = static_cast<double>(k - lo) / seg - s;
      return std::max(0.0, 1.0 - std::fabs(u));
    };
    gain.assign(rows, cd(1.0, 0.0));
    h.assign(static_cast<std::size_t>(ntap), cd{});
    z.assign(rows, cd{});
    double before = 0.0;
    for (std::int64_t k = lo; k <= hi; ++k) {
      const auto hk = static_cast<std::size_t>(k - base);
      if (!clipped(hk)) before += std::norm(sample(res, hk));
    }
    // Normal equations for columns col(k, c), c < ncol; the solution lands in atb.
    const auto fit = [&](int ncol, const auto& col) {
      ata.assign(static_cast<std::size_t>(ncol * ncol), cd{});
      atb.assign(static_cast<std::size_t>(ncol), cd{});
      std::vector<cd>& row = rowbuf;
      row.assign(static_cast<std::size_t>(ncol), cd{});
      for (std::int64_t k = lo; k <= hi; ++k) {
        const auto hk = static_cast<std::size_t>(k - base);
        if (clipped(hk)) continue;
        const double wk = wts[static_cast<std::size_t>(k - lo)];
        if (wk <= 0) continue;
        const cd y = sample(fit_src, hk);
        for (int c = 0; c < ncol; ++c) row[static_cast<std::size_t>(c)] = col(k, c);
        for (int r = 0; r < ncol; ++r) {
          const cd cr = wk * std::conj(row[static_cast<std::size_t>(r)]);
          if (cr == cd{}) continue;
          atb[static_cast<std::size_t>(r)] += cr * y;
          for (int c = 0; c < ncol; ++c) ata[static_cast<std::size_t>(r * ncol + c)] += cr * row[static_cast<std::size_t>(c)];
        }
      }
      // A little ridge keeps unused knots (all-clipped stretches) solvable.
      for (int c = 0; c < ncol; ++c) ata[static_cast<std::size_t>(c * ncol + c)] += 1e-12;
      return solve(ata, atb, ncol);
    };
    wts.assign(rows, 1.0);
    bool ok = true;
    const auto run_fit = [&]() {
      for (int it = 0; it < (seg > 0 ? iterations : 1) && ok; ++it) {
        ok = fit(ntap, [&](std::int64_t k, int c) { return gain[static_cast<std::size_t>(k - lo)] * xat(k - (c - taps)); });
        if (!ok) break;
        h = atb;
        if (seg <= 0) break;
        for (std::int64_t k = lo; k <= hi; ++k) {
          cd v{};
          for (int t = 0; t < ntap; ++t) v += h[static_cast<std::size_t>(t)] * xat(k - (t - taps));
          z[static_cast<std::size_t>(k - lo)] = v;
        }
        ok = fit(nknot, [&](std::int64_t k, int c) { return hat(k, c) * z[static_cast<std::size_t>(k - lo)]; });
        if (!ok) break;
        for (std::int64_t k = lo; k <= hi; ++k) {
          cd g{};
          for (int c = 0; c < nknot; ++c) {
            const double b = hat(k, c);
            if (b > 0) g += b * atb[static_cast<std::size_t>(c)];
          }
          gain[static_cast<std::size_t>(k - lo)] = g;
        }
      }
    };
    run_fit();
    // Robust refits (Huber weights): samples the donor model cannot explain,
    // such as the pulses of a weaker reply underneath, are down-weighted so
    // the fit does not absorb them.
    for (int round = 0; round < robust && ok; ++round) {
      resid.clear();
      for (std::int64_t k = lo; k <= hi; ++k) {
        const auto hk = static_cast<std::size_t>(k - base);
        cd m{};
        for (int t = 0; t < ntap; ++t) m += h[static_cast<std::size_t>(t)] * xat(k - (t - taps));
        m *= gain[static_cast<std::size_t>(k - lo)];
        const double r = std::abs(sample(fit_src, hk) - m);
        z[static_cast<std::size_t>(k - lo)] = cd(r, 0.0);
        if (!clipped(hk)) resid.push_back(r);
      }
      if (resid.empty()) break;
      std::nth_element(resid.begin(), resid.begin() + static_cast<std::ptrdiff_t>(resid.size() / 2), resid.end());
      const double scale = 1.4826 * resid[resid.size() / 2] * huber;
      for (std::size_t i = 0; i < rows; ++i) {
        const double r = z[i].real();
        wts[i] = r > scale && scale > 0 ? scale / r : 1.0;
      }
      run_fit();
    }
    if (!ok) { ++st.singular; return; }
    double after = 0.0;
    for (std::int64_t k = xlo; k <= xhi; ++k) {
      if (k < base || k >= base + static_cast<std::int64_t>(n_hist) || k < released) continue;
      cd m{};
      for (int t = 0; t < ntap; ++t) m += h[static_cast<std::size_t>(t)] * xat(k - (t - taps));
      m *= gain[static_cast<std::size_t>(std::clamp<std::int64_t>(k, lo, hi) - lo)];
      const auto hk = static_cast<std::size_t>(k - base);
      res[2 * hk] = static_cast<float>(static_cast<double>(res[2 * hk]) - m.real());
      res[2 * hk + 1] = static_cast<float>(static_cast<double>(res[2 * hk + 1]) - m.imag());
      mod[hk] += static_cast<float>(std::abs(m));
      if (k >= lo && k <= hi && !clipped(hk)) after += std::norm(sample(res, hk));
    }
    ++st.fitted;
    if (erasures && f.len == 14)
      search_q.push_back({f.sample_pos - 120.0 * spu, f.sample_pos + span});
    if (before > 0 && after > 0) st.cancel_db.push_back(10.0 * std::log10(before / after));
    if (csv)
      std::fprintf(csv, "%.2f,%d,%.1f,%.1f,%.1f,%.3f,%.3f,%.2f\n", f.sample_pos, f.df, static_cast<double>(f.snr_db),
                   e.freq_hz, e.sigma_hz, e.coherence, e.phase_rms_rad,
                   before > 0 && after > 0 ? 10.0 * std::log10(before / after) : 0.0);
  };

  bool write_failed = false;
  FILE* dump = nullptr;
  if (!dump_path.empty() && !(dump = std::fopen(dump_path.c_str(), "wb"))) {
    std::fprintf(stderr, "adsb-sic: cannot write %s\n", dump_path.c_str());
    return 1;
  }
  // Erasure decoding of a hidden DF17 under a cancelled donor. Candidate
  // starts every 0.2 samples over [from, to). Per half-chip the residual
  // magnitude at its centre sample is read; it is erased where the donor
  // model there, times the expected leftover share, exceeds erase_share of
  // the hidden reply's amplitude. Bits with both halves clean compare them;
  // with one clean half, that half is compared with A/2; with none, the bit
  // is erased. The DF bits are fixed to 17; the erased bits are solved from
  // the CRC (linear over GF(2)); if the remaining bits are inconsistent, the
  // least confident decided bits are erased too, two at a time, up to
  // max_erasures. A frame is kept only when its address is already known
  // from clean pass-1 DF17/18 frames.
  const adsb::modes::SyndromeTable syn;
  auto search = [&](double from, double to) {
    ++st.searched;
    const double noise = static_cast<double>(pass1.noise_floor());
    std::vector<Cand>& found = cands;
    found.clear();
    const auto last = base + static_cast<std::int64_t>(n_hist);
    double lev[240], con[240], conf[112];
    int pos_e[32], order[112];
    const double hc = 0.5 * spu;  // samples per half-chip
    for (double sp = std::floor(from); sp < to; sp += hc / 6.0) {
      // Pulse half-chips of the preamble first (cheap rejection).
      bool inside = true;
      auto at = [&](int j, double& l, double& c) {
        const auto k = static_cast<std::int64_t>(std::floor(sp + hc * j + 0.5 * hc + 0.5));
        if (k < base || k >= last) { inside = false; l = c = 0; return; }
        const auto hk = static_cast<std::size_t>(k - base);
        l = std::abs(sample(res, hk));
        c = leftover * static_cast<double>(mod[hk]);
      };
      static constexpr int kPulse[4] = {0, 2, 7, 9};
      static constexpr int kQuiet[12] = {1, 3, 4, 5, 6, 8, 10, 11, 12, 13, 14, 15};
      double a_sum = 0;
      int a_n = 0;
      for (int j : kPulse) {
        at(j, lev[j], con[j]);
        if (con[j] < 0.3 * lev[j]) { a_sum += lev[j]; ++a_n; }
      }
      if (!inside || a_n < 2) continue;
      const double A = a_sum / a_n;
      if (A < min_ratio * noise) continue;
      double q_sum = 0;
      int q_n = 0;
      bool bad = false;
      for (int j : kPulse)
        if (con[j] <= erase_share * A && lev[j] < 0.5 * A) bad = true;
      for (int j : kQuiet) {
        at(j, lev[j], con[j]);
        if (con[j] > erase_share * A) continue;
        if (lev[j] > 0.5 * A) bad = true;
        q_sum += lev[j];
        ++q_n;
      }
      if (bad || !inside || q_n < 6 || A < 2.0 * (q_sum / q_n)) continue;
      ++st.preambles;
      // Bits.
      std::uint8_t bytes[14] = {};
      int n_erased = 0, n_dec = 0;
      for (int i = 0; i < 112 && inside; ++i) {
        const int ja = 16 + 2 * i, jb = ja + 1;
        at(ja, lev[ja], con[ja]);
        at(jb, lev[jb], con[jb]);
        const bool ca = con[ja] <= erase_share * A, cb = con[jb] <= erase_share * A;
        int bit = -1;
        double c = 0;
        if (ca && cb) { bit = lev[ja] > lev[jb]; c = std::fabs(lev[ja] - lev[jb]) / A; }
        else if (ca) { bit = lev[ja] > 0.5 * A; c = std::fabs(lev[ja] - 0.5 * A) / A; }
        else if (cb) { bit = lev[jb] < 0.5 * A; c = std::fabs(lev[jb] - 0.5 * A) / A; }
        if (i < 5) { bit = (0x11 >> (4 - i)) & 1; c = 1e9; }  // DF 17
        if (bit < 0) {
          if (n_erased == 32) { inside = false; break; }
          pos_e[n_erased++] = i;
          conf[i] = -1;
        } else {
          if (bit) bytes[i / 8] = static_cast<std::uint8_t>(bytes[i / 8] | (0x80u >> (i % 8)));
          conf[i] = c;
          order[n_dec++] = i;
        }
      }
      if (!inside) continue;
      if (n_erased > max_erasures) { ++st.too_many; continue; }
      std::sort(order, order + n_dec, [&](int a, int b) { return conf[a] < conf[b]; });
      bool done = false;
      int extra = 0;
      while (!done && n_erased <= max_erasures) {
        std::uint8_t trial[14];
        std::memcpy(trial, bytes, 14);
        for (int u = 0; u < n_erased; ++u) trial[pos_e[u] / 8] = static_cast<std::uint8_t>(trial[pos_e[u] / 8] & ~(0x80u >> (pos_e[u] % 8)));
        std::uint32_t sol = 0;
        if (adsb::modes::solve_erasures(syn, pos_e, n_erased, adsb::modes::crc24_syndrome(trial, 14), &sol)) {
          for (int u = 0; u < n_erased; ++u)
            if (sol >> u & 1u) trial[pos_e[u] / 8] = static_cast<std::uint8_t>(trial[pos_e[u] / 8] | (0x80u >> (pos_e[u] % 8)));
          ++st.solved;
          const std::uint32_t icao = static_cast<std::uint32_t>(trial[1]) << 16 | static_cast<std::uint32_t>(trial[2]) << 8 | trial[3];
          if (known.count(icao) == 0) { ++st.unknown_icao; done = true; break; }
          Cand cnd;
          std::memcpy(cnd.bytes, trial, 14);
          cnd.pos = sp;
          cnd.amp = A;
          cnd.erased = n_erased;
          found.push_back(cnd);
          done = true;
          break;
        }
        // Erase the two least confident decided bits (never the DF bits).
        int added = 0;
        while (added < 2 && extra < n_dec && n_erased < 32) {
          const int b = order[extra++];
          if (b < 5) continue;
          bytes[b / 8] = static_cast<std::uint8_t>(bytes[b / 8] & ~(0x80u >> (b % 8)));
          pos_e[n_erased++] = b;
          ++added;
        }
        if (added == 0) break;
      }
      if (!done) ++st.inconsistent;
    }
    // One frame per distinct payload in this window (neighbouring starts
    // find the same reply): the one with the fewest erasures.
    for (std::size_t i = 0; i < found.size(); ++i) {
      bool keep = true;
      for (std::size_t j = 0; j < found.size() && keep; ++j)
        if (j != i && std::memcmp(found[i].bytes, found[j].bytes, 14) == 0 &&
            (found[j].erased < found[i].erased || (found[j].erased == found[i].erased && j < i)))
          keep = false;
      if (!keep) continue;
      DemodFrame g{};
      std::memcpy(g.bytes, found[i].bytes, 14);
      g.len = 14;
      g.df = 17;
      g.icao = static_cast<std::uint32_t>(g.bytes[1]) << 16 | static_cast<std::uint32_t>(g.bytes[2]) << 8 | g.bytes[3];
      g.sample_pos = found[i].pos;
      g.signal = static_cast<float>(found[i].amp);
      g.noise = static_cast<float>(noise);
      g.snr_db = static_cast<float>(20.0 * std::log10(found[i].amp / std::max(noise, 1e-12)));
      fe.push_back(g);
    }
  };

  // Feeds residual samples [released, upto) to pass 2.
  auto release = [&](std::int64_t upto) {
    while (!search_q.empty() && search_q.front().second + 1 < static_cast<double>(upto)) {
      const auto w = search_q.front();
      search_q.pop_front();
      if (w.first - 1 >= static_cast<double>(base)) search(w.first, w.second);
    }
    while (released < upto) {
      const auto n = static_cast<std::size_t>(std::min<std::int64_t>(upto - released, static_cast<std::int64_t>(block)));
      const auto off = static_cast<std::size_t>(released - base);
      for (std::size_t k = 0; k < n; ++k) {
        const double i = static_cast<double>(res[2 * (off + k)]), q = static_cast<double>(res[2 * (off + k) + 1]);
        // Untouched samples keep pass 1's own magnitudes (same method and
        // rounding), so pass 2 differs from pass 1 only where a donor was
        // subtracted.
        mag[k] = mod[off + k] != 0.0f ? static_cast<float>(std::sqrt(i * i + q * q)) : mag1[off + k];
      }
      if (dump && std::fwrite(res.data() + 2 * off, sizeof(float), 2 * n, dump) != 2 * n) write_failed = true;
      for (const auto& f : pass2.feed_magnitudes(mag.data(), n)) f2.push_back(f);
      released += static_cast<std::int64_t>(n);
    }
  };

  auto take1 = [&](std::span<const DemodFrame> frames) {
    for (const auto& f : frames) {
      f1.push_back(f);
      if (f.len == 14 && (f.df == 17 || f.df == 18) && f.flipped_bits[0] < 0 && f.corrected_bit < 0 &&
          !f.position_repaired)
        known.insert(static_cast<std::uint32_t>(f.bytes[1]) << 16 | static_cast<std::uint32_t>(f.bytes[2]) << 8 | f.bytes[3]);
      if (cancel && (f.len >= 7 || (f.len == 2 && cancel_ac))) cancel_frame(f);
    }
  };

  // Input scale check (see the header): share of clipped samples in the
  // first block, or in a shorter input.
  std::uint64_t scale_samples = 0, scale_clipped = 0;
  bool scale_checked = false;
  auto scale_ok = [&]() {
    scale_checked = true;
    if (scale_clipped * 4 <= scale_samples) return true;
    std::fprintf(stderr,
                 "adsb-sic: %.0f%% of the first %llu samples have |I| or |Q| >= the clip level %g: the input is not "
                 "scaled to +-1 full scale, so nearly every pulse would be left out (cf32 at another scale: "
                 "--clip-level in its units)\n",
                 100.0 * static_cast<double>(scale_clipped) / static_cast<double>(scale_samples),
                 static_cast<unsigned long long>(scale_samples), clip_level);
    return false;
  };

  const auto t0 = std::chrono::steady_clock::now();
  std::size_t carry = 0;
  bool read_failed = false;
  for (;;) {
    const std::size_t got = std::fread(chunk.data() + carry, 1, chunk.size() - carry, in);
    const std::size_t have = carry + got;
    const std::size_t n = have / bps;
    if (n > 0) {
      adsb::demod::to_complex(chunk.data(), n, fmt, cplx.data());
      if (!scale_checked) {
        for (std::size_t k = 0; k < n && scale_samples < block; ++k, ++scale_samples)
          if (std::fabs(static_cast<double>(cplx[2 * k])) >= clip_level ||
              std::fabs(static_cast<double>(cplx[2 * k + 1])) >= clip_level)
            ++scale_clipped;
        if (scale_samples >= block && !scale_ok()) return 2;
      }
      if (n_hist + n > cap) {  // drop the oldest (already released) samples
        const std::size_t drop = n_hist + n - cap;
        if (base + static_cast<std::int64_t>(drop) > released) release(base + static_cast<std::int64_t>(drop));
        std::memmove(orig.data(), orig.data() + 2 * drop, 2 * (n_hist - drop) * sizeof(float));
        std::memmove(res.data(), res.data() + 2 * drop, 2 * (n_hist - drop) * sizeof(float));
        std::memmove(mod.data(), mod.data() + drop, (n_hist - drop) * sizeof(float));
        std::memmove(mag1.data(), mag1.data() + drop, (n_hist - drop) * sizeof(float));
        n_hist -= drop;
        base += static_cast<std::int64_t>(drop);
      }
      std::memcpy(orig.data() + 2 * n_hist, cplx.data(), 2 * n * sizeof(float));
      std::memcpy(res.data() + 2 * n_hist, cplx.data(), 2 * n * sizeof(float));
      std::fill(mod.begin() + static_cast<std::ptrdiff_t>(n_hist), mod.begin() + static_cast<std::ptrdiff_t>(n_hist + n), 0.0f);
      adsb::demod::magnitudes(chunk.data(), n, fmt, dcfg.magnitude, mag1.data() + n_hist);
      n_hist += n;
      take1(pass1.feed(chunk.data(), n, fmt));
      const auto safe = static_cast<std::int64_t>(pass1.position()) - static_cast<std::int64_t>(hold);
      if (safe > released) release(safe);
    }
    carry = have - n * bps;
    if (carry) std::memmove(chunk.data(), chunk.data() + n * bps, carry);
    if (got == 0) break;
  }
  read_failed = std::ferror(in) != 0;
  if (!scale_checked && scale_samples > 0 && !scale_ok()) return 2;
  if (in != stdin) std::fclose(in);
  take1(pass1.flush());
  release(base + static_cast<std::int64_t>(n_hist));
  for (const auto& f : pass2.flush()) f2.push_back(f);
  if (csv && std::fclose(csv) != 0) std::fprintf(stderr, "adsb-sic: cannot write %s\n", donor_csv.c_str());
  const double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

  // Additions: pass-2 and erasure frames with no pass-1 frame (or earlier
  // addition) of the same bytes within --duplicate-us.
  const double dup = dup_us * spu;
  auto by_pos = [](const DemodFrame& fa, const DemodFrame& fb) { return fa.sample_pos < fb.sample_pos; };
  std::stable_sort(f1.begin(), f1.end(), by_pos);
  std::vector<std::pair<DemodFrame, bool>> cand;  // frame, from the erasure search
  for (const auto& g : f2) cand.emplace_back(g, false);
  for (const auto& g : fe) cand.emplace_back(g, true);
  std::stable_sort(cand.begin(), cand.end(), [](const auto& ca, const auto& cb) { return ca.first.sample_pos < cb.first.sample_pos; });
  std::vector<DemodFrame> adds;
  std::vector<bool> add_erasure_flag;  // per addition: bits solved from the CRC
  std::size_t dups = 0, add_erasure = 0, add_pass2 = 0;
  auto near = [&](const std::vector<DemodFrame>& v, const DemodFrame& g) {
    DemodFrame key{};
    key.sample_pos = g.sample_pos - dup;
    for (auto it = std::lower_bound(v.begin(), v.end(), key, by_pos); it != v.end() && it->sample_pos <= g.sample_pos + dup; ++it)
      if (it->len == g.len && std::memcmp(it->bytes, g.bytes, g.len) == 0) return true;
    return false;
  };
  for (const auto& [g, er] : cand) {
    if (near(f1, g) || near(adds, g)) { ++dups; continue; }
    adds.push_back(g);
    add_erasure_flag.push_back(er);
    ++(er ? add_erasure : add_pass2);
  }

  if (dump && std::fclose(dump) != 0) write_failed = true;
  auto write = [&](const std::string& path, std::vector<DemodFrame> frames) {
    if (path.empty()) return;
    std::stable_sort(frames.begin(), frames.end(),
                     [](const DemodFrame& a, const DemodFrame& b) { return a.sample_pos < b.sample_pos; });
    FILE* out = path == "-" ? stdout : std::fopen(path.c_str(), "wb");
    if (!out) {
      std::fprintf(stderr, "adsb-sic: cannot write %s\n", path.c_str());
      write_failed = true;
      return;
    }
    std::vector<std::uint8_t> buf;
    for (const auto& f : frames) adsb::demod::to_beast(f, fs, buf);
    if (std::fwrite(buf.data(), 1, buf.size(), out) != buf.size()) write_failed = true;
    if (out != stdout ? std::fclose(out) != 0 : std::fflush(out) != 0) write_failed = true;
  };
  std::vector<DemodFrame> merged = f1;
  merged.insert(merged.end(), adds.begin(), adds.end());
  write(beast_path, merged);
  write(add_path, adds);
  write(primary_path, f1);
  if (!rec_path.empty()) {
    // The --beast frames, flagged, in rx_ns (frame end) order: a short
    // reply can end before an overlapping longer one that started first.
    std::vector<adsb::record::Record> recs;
    recs.reserve(f1.size() + adds.size());
    auto add_rec = [&](const DemodFrame& f, bool solved) {
      double end_sample = 0.0;
      adsb::record::Record r = adsb::ingest::frame_record(f, fs, 0, end_sample);
      r.rx_ns = static_cast<std::uint64_t>(std::llround(std::max(0.0, end_sample) * 1e9 / fs));
      if (solved) r.flags |= adsb::record::record_flags::kRepaired;
      recs.push_back(r);
    };
    for (const auto& f : f1) add_rec(f, false);
    for (std::size_t i = 0; i < adds.size(); ++i) add_rec(adds[i], add_erasure_flag[i]);
    std::stable_sort(recs.begin(), recs.end(), [](const adsb::record::Record& a, const adsb::record::Record& b) {
      return a.rx_ns < b.rx_ns;
    });
    adsb::record::RecordingInfo info;
    info.source = "adsb-sic";
    adsb::record::RecordingWriter rw;
    std::string err;
    if (!rw.open(rec_path, info, &err)) {
      std::fprintf(stderr, "adsb-sic: %s\n", err.c_str());
      write_failed = true;
    } else {
      bool rec_ok = true;
      for (const auto& r : recs) rec_ok = rw.append(r) && rec_ok;
      rec_ok = rw.close() && rec_ok;
      if (!rec_ok) {
        std::fprintf(stderr, "adsb-sic: cannot write %s\n", rec_path.c_str());
        write_failed = true;
      }
    }
  }

  std::uint64_t by_df[33] = {};
  for (const auto& f : adds) ++by_df[std::min<int>(f.df, 32)];
  std::sort(st.cancel_db.begin(), st.cancel_db.end());
  auto pct = [&](double q) {
    return st.cancel_db.empty() ? 0.0 : st.cancel_db[static_cast<std::size_t>(q * static_cast<double>(st.cancel_db.size() - 1))];
  };
  const auto samples = pass1.stats().samples;
  std::fprintf(stderr, "adsb-sic: %llu samples (%.1f s) in %.1f s, %s\n",
               static_cast<unsigned long long>(samples), static_cast<double>(samples) / fs, secs,
               cancel ? "cancelling" : "control (no cancellation)");
  std::fprintf(stderr, "  pass 1: %zu frames; donors %llu, fitted %llu (no carrier %llu, echo %llu, below snr %llu, "
                       "late %llu, singular %llu)\n",
               f1.size(), static_cast<unsigned long long>(st.donors), static_cast<unsigned long long>(st.fitted),
               static_cast<unsigned long long>(st.no_carrier), static_cast<unsigned long long>(st.echo),
               static_cast<unsigned long long>(st.weak), static_cast<unsigned long long>(st.too_late),
               static_cast<unsigned long long>(st.singular));
  if (dcfg.mode_ac) std::fprintf(stderr, "  Mode A/C donors %llu\n", static_cast<unsigned long long>(st.ac_donors));
  std::fprintf(stderr, "  cancellation over the donor span: p10 %.1f, p50 %.1f, p90 %.1f dB\n", pct(0.1), pct(0.5), pct(0.9));
  for (const auto* d : {&pass1, &pass2})
    std::fprintf(stderr, "  %s: noise %.5f, gated %llu, preambles %llu, bad crc %llu (unknown address %llu)\n",
                 d == &pass1 ? "pass 1" : "pass 2", static_cast<double>(d->noise_floor()),
                 static_cast<unsigned long long>(d->stats().gated), static_cast<unsigned long long>(d->stats().preambles),
                 static_cast<unsigned long long>(d->stats().bad_crc), static_cast<unsigned long long>(d->stats().unknown_address));
  std::fprintf(stderr, "  pass 2: %zu frames; erasure search: %llu windows, %llu preambles, %llu solved (%llu unknown address, %llu inconsistent, %llu too many erasures), %zu frames\n",
               f2.size(), static_cast<unsigned long long>(st.searched), static_cast<unsigned long long>(st.preambles),
               static_cast<unsigned long long>(st.solved), static_cast<unsigned long long>(st.unknown_icao),
               static_cast<unsigned long long>(st.inconsistent), static_cast<unsigned long long>(st.too_many), fe.size());
  std::fprintf(stderr, "  additions %zu (pass 2 %zu, erasure %zu); %zu duplicates dropped\n", adds.size(), add_pass2, add_erasure, dups);
  std::fprintf(stderr, "  additions by format:");
  for (int d = 0; d < 33; ++d)
    if (by_df[d]) std::fprintf(stderr, " DF%d %llu", d, static_cast<unsigned long long>(by_df[d]));
  std::fprintf(stderr, "\n");
  if (read_failed) {
    std::fprintf(stderr, "adsb-sic: read error\n");
    return 1;
  }
  return write_failed ? 1 : 0;
}
