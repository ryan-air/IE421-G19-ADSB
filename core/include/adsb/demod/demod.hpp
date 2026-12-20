#pragma once

// Mode S demodulator: complex baseband samples -> CRC-checked frames
// (plan §5.2, Workstream A).
//
// Input is a stream of complex samples at any rate >= 2 MS/s (RTL-SDR
// recordings are 2.0 or 2.4 MS/s) in the usual formats (cu8, cs8, cs16,
// cf32). Magnitudes are taken first, so a carrier offset (transmitter
// tolerance, Doppler, receiver ppm) does not matter.
//
// Algorithm, per sample position t (in samples from the stream start):
//  1. Gate: for each of the four preamble pulses, one of the two windows of
//     floor(chip) + 1 samples that can hold it (for any start in [t, t+1))
//     must sum to gate_ratio of what the weakest accepted pulse gives. Noise
//     passes this ~1% of the time; it is computed for a whole block at once
//     with branch-free loops (vectorized).
//  2. Preamble: for `phases` fractional starts s = t + k/phases, the mean
//     magnitude of the four preamble pulses (0, 1, 3.5, 4.5 us; 0.5 us each)
//     is compared with the quiet parts of the preamble and with the noise
//     floor. A sample covers [k - 0.5, k + 0.5); a pulse's energy is the
//     integral of the piecewise-constant magnitude over the pulse interval,
//     so any sample rate works (2.4 MS/s gives 1.2 samples per half-bit).
//  3. Bits: each data bit is 1 if its first half holds more energy than its
//     second half. The downlink format (first 5 bits) gives the length.
//     At 2.4 MS/s a sample can straddle two half-bits and counts toward
//     both, which costs contrast; when this reading fails the check (3b), a
//     sequence detector fits the preamble's pulse level and noise floor and
//     finds the most likely bits with a 2-state Viterbi over a model of
//     every sample (Impl::detect_sequence).
//  4. Check: DF17/18 need a zero CRC syndrome, DF11 a syndrome below 80
//     (the interrogator code), and the Address/Parity formats (DF0/4/5/16/
//     20/21, whose parity is the address) an address that a verified DF11/17/
//     18 frame showed within `address_ttl_s`. Optionally, a single wrong bit
//     of a DF11/17/18 frame is corrected (readsb's --fix); off by default.
//     The phase whose frame passes with the best bit margins wins.
//  5. Timing: the winner's start is refined with a matched filter (the
//     expected sample magnitudes for a trial start, normalized; a hill
//     climb in 0.04 us steps from the winning phase, then a parabola
//     through the peak), which also gives the pulse amplitude. Scanning
//     normally resumes 16 us before the end. Weak-bit repairs also
//     allow full CRC matches in the last 32 us (see resume_overlap_us).
//
// Mode A/C (optional, DemodConfig::mode_ac; mode_ac.cpp): framing pulse
// pairs 20.3 us apart, then the 12 code pulses and SPI read against the
// framing level; see detect_mode_ac in mode_ac.cpp for the checks.
// Frames have len 2 (the code word of modes/mode_ac.hpp, readsb's
// layout), df 32 and sample_pos at F1's leading edge.
//
// No allocation after construction; feed() takes at most `block_samples`
// per call and returns the frames found so far (a frame near the end of the
// samples is held back until the next call or flush()).

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <span>
#include <string>
#include <vector>

namespace adsb::demod {

enum class SampleFormat : std::uint8_t {
  kCu8,   // unsigned 8-bit I/Q, 127.5 = zero (RTL-SDR, readsb UC8)
  kCs8,   // signed 8-bit
  kCs16,  // signed 16-bit little-endian (readsb SC16)
  kSc16q11,  // the same layout holding 12-bit values, full scale 2048 (readsb SC16Q11)
  kCf32,  // 32-bit float little-endian, full scale 1.0
};

[[nodiscard]] std::size_t bytes_per_sample(SampleFormat f) noexcept;  // per complex sample
[[nodiscard]] const char* format_name(SampleFormat f) noexcept;
// Accepts cu8/cs8/cs16/sc16q11/cf32 and the SigMF names (ci8, ci16_le, cf32_le).
[[nodiscard]] bool parse_format(const std::string& s, SampleFormat& out) noexcept;

enum class Magnitude : std::uint8_t {
  kExact,  // sqrt(i^2 + q^2) (vectorizes: one sqrt per sample)
  kLut,    // cu8 only: 64K-entry uint16 table indexed by the two bytes (128 KB)
  kAlphaMaxBetaMin,  // 0.9604 max + 0.3978 min (|error| <= 4%, no sqrt)
};

[[nodiscard]] const char* magnitude_name(Magnitude m) noexcept;

// Magnitudes of n samples, relative to full scale (cu8 127.5 counts, cs8
// 128, cs16 32768, sc16q11 2048, cf32 1.0). kLut applies to cu8 only; other formats use
// kExact for it.
void magnitudes(const std::uint8_t* data, std::size_t n, SampleFormat f, Magnitude m, float* out) noexcept;

struct PositionRepairCandidate {
  std::uint64_t sample;  // scan position, before candidate-dependent timing refinement
  std::uint8_t bytes[14];
  int flipped_bits[2];
  int phase;
  double reference_age_s;
  double east_residual_m;
  double north_residual_m;
  double forecast_variance_m2;     // per horizontal axis
  double measurement_variance_m2;  // per horizontal axis
  double innovation_squared;
  float rf_cost;
  double legacy_penalty;
};

struct DemodConfig {
  double sample_rate_hz = 2.4e6;
  Magnitude magnitude = Magnitude::kExact;
  int phases = 5;                   // fractional starts tried per sample (1..16)
  // Preamble acceptance (magnitude ratios, not dB).
  double min_signal_ratio = 2.0;    // mean pulse magnitude / noise floor (~6 dB)
  double min_pulse_quiet = 1.2;     // each pulse / mean of the quiet parts
  // Step-1 gate: a window around each preamble pulse must hold this share
  // of what a pulse at min_signal_ratio would put there (lower = slower,
  // and only marginally more sensitive).
  double gate_ratio = 0.9;
  // After a frame, scanning resumes this long before its end (a following
  // reply may start under its tail); below 56 us, so no frame repeats.
  // For positive settings below 32 us, scan the last 32 us of a weak-bit
  // repair and require a full CRC before the usual resume point.
  double resume_overlap_us = 16.0;
  // When the half-bit comparison gives no valid frame, try a maximum-
  // likelihood sequence detector that models samples shared between
  // half-bits (step 3b).
  bool sequence_detector = true;
  bool fix_single_bit = false;      // correct one wrong bit in DF11/17/18
  // When every phase and the sequence detector fail, flip up to this many
  // of the least certain bits (smallest |first - second half|) of each
  // failed phase's reading, one at a time and then together (0-2; 0 =
  // off), but only where the preamble fits best within the next
  // microsecond. A flipped frame is accepted only for an address already
  // known (a verified DF11/17/18 within address_ttl_s): DF17/18 and DF11
  // need a zero syndrome (DF11 interrogator code 0). Flipped and fixed
  // frames never make an address known or keep it known. One flip with the
  // earlier two-position pool added 1.2% on one real IQ minute. The
  // track-checked airborne position extension may try two bits even when
  // weak_bits is 1; weak_bits = 0 still disables all weak repairs.
  int weak_bits = 1;
  // Number of least-certain bit positions considered for the bounded CRC
  // search (2..8). 8 is the default; 2 reproduces the original weak-bit
  // search. Larger pools recover errors outside the two weakest positions.
  int weak_pool = 8;
  // Gaussian half-chip bit likelihoods plus a short-lived prior on callsign
  // bits from a previous clean DF17 identification frame of this address.
  // If disabled, rank candidates by raw half-chip margins as before.
  bool probabilistic_bits = true;
  double identity_prior_probability = 0.95;  // P(callsign bit repeats | same ICAO and type code)
  double identity_prior_ttl_s = 30.0;         // prior only from a clean recent DF17 identity
  // A recent position established by CRC-clean airborne DF17 frames can
  // validate one- or two-bit candidates among 16 least-certain bits. The
  // usual eight-position search retains priority; repaired frames never
  // update this position reference.
  bool track_position_prior = true;
  // Experimental veto for extended DF17 repairs. Zero selects the existing
  // spatial ranking alone. A positive threshold must be calibrated by replay.
  double kalman_repair_nis_max = 0.0;
  // Compare eligible same-address extended candidates across phases using
  // RF cost plus half their squared normalized innovation.
  bool kalman_repair_rank = false;
  int kalman_repair_pool = 16;  // extended position pool; expansion requires a positive innovation cutoff
  bool kalman_repair_fallback = false;  // reserve the Kalman veto for candidates outside the legacy pool
  // Optional synchronous observer for extended candidates with a valid
  // Kalman score, before the veto. The caller owns the context.
  void (*position_repair_observer)(void*, const PositionRepairCandidate&) = nullptr;
  void* position_repair_context = nullptr;
  // A cached Address/Parity syndrome alone can assign a damaged reply
  // to a different aircraft, so weak-bit flips for those formats are opt-in.
  bool weak_bits_address_parity = false;
  // After normal decoding fails at a plausible preamble, try up to eight
  // new fractional starts and at most one additional sequence fit.
  // Accept only CRC-clean DF17/18 frames.
  bool timing_retry = false;
  double address_ttl_s = 60.0;      // Address/Parity frames need an address seen this recently
  // Echoes (multipath). A reply can be garbled by its own echo, which
  // arrives a few microseconds later, overlaps it and decodes on its own:
  // the frame then carries the echo's time. When a frame decodes, the
  // preambles that failed up to first_arrival_us before it are tested
  // against it: one whose samples before the echo begins match the frame's
  // pulses (normalized correlation >= first_arrival_match) is the direct
  // path, and the frame takes its time and amplitude (step 6). It must lie
  // at least 5 us earlier (all four preamble pulses before the echo).
  // 0 = off.
  double first_arrival_us = 40.0;
  double first_arrival_match = 0.85;
  // An echo delayed more than a frame decodes as a second copy: a frame
  // identical to one emitted at most duplicate_window_us earlier is
  // dropped. Real repeats of the same bytes are far apart (squitters every
  // 0.2-5 s; replies to different interrogators milliseconds apart).
  // 0 = off.
  double duplicate_window_us = 200.0;
  std::size_t block_samples = 1 << 16;  // most samples per feed() call

  // Carrier-aided ("coherent") detection of weak replies from known
  // aircraft (step 7; off by default: -1). Where a preamble passed step 2
  // but nothing decoded, the preamble and the fixed first 32 bits (format,
  // CA, address) of the DF17 and DF11 replies of every aircraft heard
  // recently are correlated coherently at that aircraft's carrier (median
  // of its last 9 estimates from clean frames), and the bits of a match are
  // decided against the carrier's phase (adsb/demod/coherent.hpp, the
  // offline tool adsb-coherent's method, made causal: only past frames
  // build the model). A decoded frame is accepted only for that aircraft:
  // its address, a zero syndrome (DF17) or an interrogator code it used at
  // least twice (DF11, else 0). Levels: 0 every bit decided from the signal;
  // 1 also up to two of coherent_chase_pool least reliable bits flipped;
  // 2 the 32 header bits forced to the aircraft's; 3 both. A frame is held
  // until the scan is 5 samples past it: a frame the magnitude path decodes
  // within 3 samples replaces it. Scanning continues under it (a stronger
  // reply may start there), so no frame of the magnitude path is lost. Needs complex samples: feed() (with
  // feed_magnitudes() the step sees silence). Frames carry coherent_level
  // >= 0, and never make or keep an address known or feed the carrier
  // model.
  int coherent_level = -1;
  double coherent_t_min = 20.0;      // detection statistic |C|^2 / (noise power sum w^2)
  double coherent_rho_min = 0.5;     // squared correlation coefficient
  int coherent_chase_pool = 6;       // least reliable bits tried by levels 1 and 3
  int coherent_min_estimates = 3;    // carrier estimates an aircraft needs before it is searched
  double coherent_window_s = 5.0;    // searched while its last frame is at most this old
  int coherent_max_aircraft = 256;   // aircraft modelled at once (least recently heard replaced)
  // Also try gated positions where no phase passed step 2, when the mean
  // preamble pulse is coherent_loose_ratio x the noise floor and x the
  // preamble's quiet parts (the offline tool's prefilter, 1.3).
  bool coherent_loose = false;
  double coherent_loose_ratio = 1.3;
  bool coherent_control = false;     // test: search unused addresses (every acceptance is false)

  // Mode A/C replies (off by default: then nothing below matters and the
  // Mode S output is exactly that of a Mode S-only demodulator). With it on,
  // Mode S frames are the same, but a frame can be returned one feed() call
  // later (frames are returned in time order, and Mode A/C replies are
  // decided once the Mode S frames around them are known).
  bool mode_ac = false;
  double ac_min_signal_ratio = 3.0;  // each framing pulse's level / noise floor (~9.5 dB)
  double ac_framing_ratio = 2.0;     // the two framing pulses within this level ratio
  // Pulse decisions, as a share x of the way from the noise floor to the
  // level a pulse would have in that slot: a slot is a pulse above
  // 0.5 + band, empty below 0.5 - band; in between (uncertain) or above
  // ac_max_pulse (a stronger overlapping reply) rejects the reply as
  // garbled, and so does a gap between slots above ac_max_gap of the
  // framing level (another reply's pulse there).
  double ac_decision_band = 0.13;
  double ac_max_pulse = 1.6;
  double ac_max_gap = 0.2;
  // The whole reply's template must explain the samples to within the
  // noise plus this many pulse energies (catches overlapping pulses that
  // straddle a slot's edge, which split between the slot and the gap
  // windows at 2.4 MS/s).
  double ac_max_residual = 0.3;
};

[[nodiscard]] bool validate(const DemodConfig& cfg, std::string* why = nullptr);

struct DemodFrame {
  std::uint8_t bytes[14] = {};
  std::uint8_t len = 0;             // 7 or 14; 2 for a Mode A/C reply (bytes[0..1] = code word)
  std::uint8_t df = 0;              // downlink format; 32 for Mode A/C
  std::uint32_t icao = 0;           // for Address/Parity formats: the matched address
  double sample_pos = 0.0;          // preamble start, samples since the stream start
  float signal = 0.0f;              // pulse amplitude (matched-filter estimate), relative to full scale
  float noise = 0.0f;               // noise floor (mean magnitude) at the time
  float snr_db = 0.0f;              // 20 log10(signal / noise)
  float margin = 0.0f;              // mean |first - second half| / signal over the bits
                                    // (Mode A/C: the smallest distance of a slot from the decision point)
  std::int8_t corrected_bit = -1;   // bit index fixed by fix_single_bit, or -1
  // Bits flipped by weak_bits (bytes hold the flipped frame), or -1.
  std::int8_t flipped_bits[2] = {-1, -1};
  bool position_repaired = false;  // came from the extended position-assisted search
  // Acceptance level of a frame found by the coherent step (0-3), or -1.
  std::int8_t coherent_level = -1;
  // > 0: the decoded copy was an echo this long after the direct path;
  // sample_pos and signal are the direct path's (step 6).
  float echo_delay_us = 0.0f;
};

struct DemodStats {
  std::uint64_t samples = 0;        // fed
  std::uint64_t skipped = 0;        // declared lost with skip()
  std::uint64_t gated = 0;          // positions passing the step-1 gate
  std::uint64_t preambles = 0;      // positions with at least one phase passing step 2
  std::uint64_t frames = 0;         // frames emitted
  std::uint64_t corrected = 0;      // of which one bit was fixed
  std::uint64_t weak_flipped = 0;   // ... of which weak bits were flipped (weak_bits)
  std::uint64_t fix_unknown = 0;    // fixable frames dropped: address not known
  std::uint64_t sequence_decoded = 0;  // ... read by the sequence detector (step 3b)
  std::uint64_t timing_retries = 0;   // positions inspected with the extra timing phases
  std::uint64_t timing_recovered = 0; // emitted by the timing retry
  std::uint64_t bad_crc = 0;        // preambles whose every phase failed the check
  std::uint64_t unknown_address = 0;  // ... of which an Address/Parity frame had an unseen address
  std::uint64_t retimed = 0;        // frames moved to an earlier copy (first arrival, step 6)
  std::uint64_t duplicates = 0;     // copies of a recent frame, dropped (long echoes)
  std::uint64_t by_df[32] = {};     // frames emitted per downlink format
  // Coherent step (coherent_level >= 0).
  std::uint64_t coherent_estimates = 0;   // carrier estimates kept (clean DF17/DF11, coherence > 0.6)
  std::uint64_t coherent_candidates = 0;  // failed preambles screened against the aircraft's templates
  std::uint64_t coherent_tries = 0;       // template matches decoded
  std::uint64_t coherent_frames = 0;      // ... emitted (also counted in frames)
  std::uint64_t coherent_by_level[4] = {};
  std::uint64_t coherent_superseded = 0;  // found, then decoded by the magnitude path within 3 samples
  // Mode A/C (frames above counts Mode S only).
  std::uint64_t ac_gated = 0;       // positions passing the Mode A/C gate
  std::uint64_t ac_in_mode_s = 0;   // ... skipped: a decoded Mode S frame overlaps
  std::uint64_t ac_framing = 0;     // ... with a framing pair (some phase)
  std::uint64_t ac_garbled = 0;     // ... rejected: gaps, uncertain or too strong slots, X/empty slots, residual
  std::uint64_t ac_residual = 0;    // ... of which by the template residual alone
  std::uint64_t ac_frames = 0;      // Mode A/C replies emitted
};

class Demodulator {
 public:
  explicit Demodulator(const DemodConfig& cfg);
  ~Demodulator();
  Demodulator(const Demodulator&) = delete;
  Demodulator& operator=(const Demodulator&) = delete;

  // Feeds n <= block_samples samples. The returned frames (in time order)
  // stay valid until the next call.
  std::span<const DemodFrame> feed(const std::uint8_t* data, std::size_t n, SampleFormat f);
  // The same with magnitudes already computed (relative to full scale;
  // NaN and infinity count as silence, as in feed()).
  std::span<const DemodFrame> feed_magnitudes(const float* mag, std::size_t n);
  // End of stream: scans the held-back samples (a message cut off by the end
  // is not reported).
  std::span<const DemodFrame> flush();
  // A gap: `n` samples were lost (a dropped SDR block). Scans what is held
  // as at the end of a stream, then continues at absolute sample index
  // pos + n, so frame positions stay on the original sample clock. Returns
  // the frames found before the gap. skip(0) does nothing.
  std::span<const DemodFrame> skip(std::uint64_t n);
  // Absolute index of the next sample feed() takes.
  [[nodiscard]] std::uint64_t position() const noexcept { return pos_; }

  [[nodiscard]] const DemodStats& stats() const noexcept { return stats_; }
  [[nodiscard]] const DemodConfig& config() const noexcept { return cfg_; }
  // Noise floor (mean magnitude of the noise) of the latest complete block.
  [[nodiscard]] float noise_floor() const noexcept { return noise_; }
  // Samples per microsecond.
  [[nodiscard]] double spu() const noexcept { return spu_; }

 private:
  struct Impl;
  void append(std::size_t n);
  void scan(bool final);
  // Mode A/C (mode_ac.cpp): set up in the constructor when enabled; the
  // scan runs after the Mode S scan over the same samples and merges both
  // into out_. Returns the first buffer index it still needs.
  struct ModeAc;
  struct ModeAcDelete {
    void operator()(ModeAc* p) const noexcept;
  };
  void init_mode_ac();
  std::ptrdiff_t scan_mode_ac(bool final, std::ptrdiff_t end);
  std::unique_ptr<ModeAc, ModeAcDelete> ac_;

  DemodConfig cfg_;
  double spu_ = 2.4;
  std::vector<float> buf_;          // magnitudes, buf_[0] = sample base_
  std::uint64_t base_ = 0;
  std::size_t valid_ = 0;
  std::uint64_t next_ = 0;          // next position to scan (global)
  std::vector<DemodFrame> out_;
  std::size_t n_out_ = 0;
  // Noise floor per 1024-sample block (see noise_for()).
  static constexpr std::size_t kNoiseBlock = 1024;
  static constexpr std::size_t kNoiseWindow = 16;     // samples per window mean
  static constexpr std::size_t kNoiseHistory = 8;     // blocks the floor looks back
  [[nodiscard]] float noise_for(std::uint64_t block, bool final) const noexcept;
  void finish_noise_block() noexcept;
  float noise_ = 0.0f;                                // latest floor (for noise_floor())
  std::vector<float> block_est_;                      // ring by (absolute) block number
  std::vector<std::uint64_t> block_id_;               // which block each slot holds (~0 = none)
  bool have_block_ = false;                           // any block complete yet
  std::uint64_t last_block_ = 0;                      // the latest complete block
  std::uint64_t pos_ = 0;                             // absolute index of the next sample fed
  std::array<float, kNoiseBlock / kNoiseWindow> sub_{};  // window means of this block
  std::size_t n_sub_ = 0;
  std::array<float, kNoiseWindow> win_buf_{};          // a window collected across calls
  std::size_t win_count_ = 0;
  DemodStats stats_;
  std::unique_ptr<Impl> impl_;
};

// Beast binary frame (type '2' or '3') for a demodulated frame: 12 MHz
// timestamp from the sample position, signal byte from the level. Appends to
// `out`; returns the number of bytes added. A Mode A/C reply is type '1'
// with its 2-byte code word, timestamped at F2 (20.3 us after F1) as readsb
// and the Beast/Radarcape do.
std::size_t to_beast(const DemodFrame& f, double sample_rate_hz, std::vector<std::uint8_t>& out);

}  // namespace adsb::demod
