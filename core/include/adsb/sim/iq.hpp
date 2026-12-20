#pragma once

// Synthetic IQ scenario generator (README_UPDATES.md §5, §22.4).
//
// Turns adsb-synth traffic (synth.hpp, with keep_transmissions) into the
// complex baseband samples a 1090 MHz receiver would record, with per-message
// ground truth. Signal chain, per transmission:
//
//   waveform     Mode S pulse-position modulation: 4-pulse preamble (0, 1,
//                3.5, 4.5 us), then 56 or 112 bits of 1 us; trapezoidal
//                pulses with finite rise and fall times; carrier phase
//                continuous across the message
//   transmitter  per-aircraft power (125-500 W) and carrier offset from
//                1090 MHz, linear drift over time, per-message jitter
//   geometry     WGS-84 positions, free-space path loss, propagation delay,
//                receive-antenna gain (vertical dipole) and optional
//                aircraft transmit-antenna gain, by path elevation
//   Doppler      from each ray's path-length rate: f_rx = f_tx (1 - rdot / c).
//                The ground reflection can also use its own rate.
//   atmosphere   effective-Earth (k-factor, default 4/3) radio horizon;
//                beyond it a diffraction loss per km. Gaseous absorption and
//                rain are below 0.01 dB/km at 1 GHz and are left out
//   multipath    two-ray ground reflection over the same effective Earth
//                (specular point, path difference, divergence factor;
//                |Gamma| with phase pi) and optional fixed specular
//                reflectors (buildings, hills) that add delayed echoes
//   collisions   overlapping replies simply add
//   Mode A/C     optional (IqConfig::modeac_rate_hz): replies to simulated
//                SSR radars (rotating beams, bursts of interrogations),
//                identity or Gillham altitude, 0.45 us pulses 1.45 us apart
//                (modes/mode_ac.hpp); same transmitter, channel and receiver
//                as the Mode S messages
//   receiver     LO and sample-clock error from one crystal (ppm, as on an
//                RTL-SDR), thermal noise from the noise figure, DC offset,
//                IQ gain/phase imbalance, then the ADC: clipping and
//                quantization to cu8 / cs8 / cs16 (cf32 is not quantized)
//
// Each output sample averages `oversample` points over its physical aperture
// (midpoint quadrature for an integrate-and-dump receiver). When the sample
// clock drifts, the aperture boundaries move with the simulated clock.
//
// Deterministic: a config gives the same bytes on every platform and for any
// thread count (portable_math.hpp; noise is seeded per fixed-size chunk).

#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <vector>

#include "adsb/sim/synth.hpp"
#include "adsb/sim/terrain.hpp"

namespace adsb::sim {

inline constexpr double kModeSCarrierHz = 1'090'000'000.0;

enum class IqFormat : std::uint8_t { kCu8, kCs8, kCs16, kCf32 };

[[nodiscard]] const char* iq_format_name(IqFormat f) noexcept;   // "cu8", ...
[[nodiscard]] const char* sigmf_datatype(IqFormat f) noexcept;   // "cu8", "ci8", "ci16_le", "cf32_le"
[[nodiscard]] std::size_t iq_bytes_per_sample(IqFormat f) noexcept;  // per complex sample
[[nodiscard]] std::optional<IqFormat> parse_iq_format(std::string_view s) noexcept;

enum class AntennaPattern : std::uint8_t { kOmni, kDipole };
enum class TxAntenna : std::uint8_t { kOmni, kBottom, kTop };

// A fixed specular reflector. The echo travels transmitter -> reflector ->
// receiver; its power is the free-space budget over that total length minus
// `loss_db`.
struct Reflector {
  double lat = 0.0;
  double lon = 0.0;
  double alt_m = 0.0;     // above mean sea level
  double loss_db = 10.0;
};

struct IqConfig {
  std::uint64_t seed = 1;          // noise, carrier phases, transmitter draws

  // Sampling.
  double sample_rate_hz = 2.4e6;
  double center_hz = kModeSCarrierHz;
  IqFormat format = IqFormat::kCu8;
  int oversample = 8;              // points averaged per output sample (1..64)

  // Receiver. The site is SynthConfig's receiver; its altitude is the ground.
  double antenna_height_m = 10.0;
  AntennaPattern antenna = AntennaPattern::kDipole;
  double cable_loss_db = 1.0;
  double noise_figure_db = 5.0;
  double full_scale_dbm = -70.0;   // antenna-port power that reaches amplitude 1.0
  bool noise = true;
  double rx_ppm = 0.0;             // LO and sample-clock error (same crystal)
  // LO drift (a receiver warming up): the LO error grows by this many ppm
  // per second from rx_ppm at t = 0. The LO and sampling drift can be set
  // independently for clock-error controls.
  double lo_drift_ppm_per_s = 0.0;
  double sample_clock_drift_ppm_per_s = 0.0;
  double dc_i = 0.0;               // DC offset, fraction of full scale
  double dc_q = 0.0;
  double iq_gain_imbalance = 0.0;  // Q gain is (1 + this)
  double iq_phase_deg = 0.0;       // Q leaks this much of I

  // Transmitters (drawn per aircraft from seed and ICAO address).
  double tx_power_min_dbm = 51.0;  // 125 W
  double tx_power_max_dbm = 57.0;  // 500 W
  double tx_offset_sd_hz = 100e3;  // Gaussian, clamped to the +-1 MHz tolerance
  double tx_drift_sd_hz_per_s = 0.5;
  double tx_jitter_sd_hz = 20.0;   // per message
  // Carrier-offset tail (off when the share is 0): this share of the
  // aircraft transmit at an offset uniform in [tail_min, tail_max] instead
  // of the Gaussian one. On a real capture (core/README, "Who is in the
  // tail") ~29% of the aircraft sat +33...+224 kHz above a main group of sd
  // ~13.5 kHz. Drawn from its own stream: power, drift and the other
  // aircraft's offsets are unchanged by it.
  double tx_offset_tail_share = 0.0;
  double tx_offset_tail_min_hz = 33e3;
  double tx_offset_tail_max_hz = 224e3;
  TxAntenna tx_antenna = TxAntenna::kOmni;
  double tx_shadow_db = 15.0;      // loss on the opposite side of the fuselage
  double rise_us = 0.08;           // pulse edges (10-90%-ish; linear ramps)
  double fall_us = 0.12;
  // Per-pulse transmitter jitter (off when all three sizes are 0). Every
  // pulse of a reply (a merged Mode S pulse: two adjacent half-bits form one
  // 1 us pulse; each Mode A/C pulse) gets its own complex gain: amplitude
  // (1 + pulse_amp_jitter N(0,1)), phase pulse_phase_jitter_rad N(0,1)
  // plus a random walk across the reply of pulse_phase_wander_rad per
  // sqrt(us) between pulse centres. Only pulse_wander_share of the aircraft
  // wander (chosen per aircraft). Independent pulse to pulse (the walk
  // aside), the same on every path, drawn from per-message and per-aircraft
  // streams of their own. Measured on strong isolated DF17s of real
  // captures (core/README, "Synthetic IQ"): 0.06, 0.06, about 0.07 on about
  // a quarter of the aircraft.
  double pulse_amp_jitter = 0.0;
  double pulse_phase_jitter_rad = 0.0;
  double pulse_phase_wander_rad = 0.0;
  double pulse_wander_share = 1.0;
  // Within-pulse shape (off while pulse_edge_sigma_us, pulse_width_error_us,
  // pulse_droop_per_us, pulse_chirp_rad and the four spreads are all 0; then
  // the pulses are the trapezoids above, byte for byte). A pulse [a, b] (a
  // merged 1 us Mode S pulse counts as one) becomes
  //   E(t) (1 - droop (t - a)) exp(j chirp exp(-(t - a) / chirp_us))
  // where E is the rectangle [a, b + width_error] with Gaussian edges of sd
  // edge_sigma (an erf step: the transmitter's edges and the receiver's
  // filter together; trapezoid edges with rise_us/fall_us when edge_sigma is
  // 0), droop the amplitude lost per us since the leading edge and chirp the
  // phase step at turn-on, decaying with chirp_us. Per aircraft (per reply
  // for fruit) each of edge_sigma, width_error, droop and chirp is drawn
  // around its value with the sd below (edge_sigma floored at 0.01 us).
  // Same on every path. Measured on strong isolated DF17s of three Pluto+
  // captures (core/README, "Synthetic IQ"): 0.13, -0.05, 0.10, 0.48, 0.13.
  double pulse_edge_sigma_us = 0.0;
  double pulse_width_error_us = 0.0;
  double pulse_droop_per_us = 0.0;
  double pulse_chirp_rad = 0.0;
  double pulse_chirp_us = 0.13;
  double pulse_edge_sigma_sd_us = 0.0;
  double pulse_width_error_sd_us = 0.0;
  double pulse_droop_sd_per_us = 0.0;
  double pulse_chirp_sd_rad = 0.0;

  // Channel.
  bool doppler = true;
  bool ground_bounce_doppler = false;  // use the ground ray's own path-length rate
  double k_factor = 4.0 / 3.0;     // effective Earth radius factor
  double diffraction_db_per_km = 1.0;  // beyond the radio horizon
  double ground_reflection = 0.3;  // |Gamma| of the two-ray ground bounce; 0 = off
  std::vector<Reflector> reflectors;
  std::optional<TerrainGrid> terrain;
  // Diffuse multipath (off when diffuse_echoes is 0): every rendered message
  // also arrives as diffuse_echoes weak copies of its direct path (scattering
  // from many buildings), each delayed by diffuse_min_delay_us plus an
  // exponential delay of mean diffuse_decay_us (cut at 5 means), with a
  // complex Gaussian gain (total mean power diffuse_power_db relative to the
  // direct path) and a frequency offset uniform in +-diffuse_doppler_hz from
  // it (scatterers in other directions see other Doppler). Drawn per message
  // from a stream of its own, so the copies differ from reply to reply as
  // the aircraft moves. Not part of a message's span for collision flags.
  // Calibrated so that the power after the last pulse and the interference
  // cancellation residual of strong replies match the real captures
  // (core/README, "Synthetic IQ"): -15 dB, 6.5 us, 12 copies.
  int diffuse_echoes = 0;
  double diffuse_power_db = -15.0;
  double diffuse_decay_us = 6.5;
  double diffuse_min_delay_us = 0.0;
  double diffuse_doppler_hz = 800.0;

  // Noise-only seconds after the traffic ends (readsb drops about the last
  // second of an input file, so scoring runs add a tail).
  double tail_s = 0.0;

  // Messages weaker than this (direct-path SNR) are neither rendered nor
  // annotated: they would be indistinguishable from noise.
  double min_snr_db = -15.0;

  // Mode A/C replies (off when modeac_rate_hz is 0; then nothing below has
  // any effect and the output is that of a Mode S-only scenario). Every
  // airborne aircraft answers `modeac_radars` rotating SSR radars: each
  // radar (rotation period 4.5-12 s, beam modeac_beam_deg wide; 360 = an
  // interrogator that is always on it) interrogates an aircraft in a burst
  // while its beam passes, at a PRF chosen so that
  // the mean reply rate per aircraft is modeac_rate_hz. Each interrogation
  // asks for Mode C with probability modeac_mode_c_share (else Mode A) and
  // is answered with probability modeac_reply_efficiency. A share of the
  // aircraft (modeac_spi_share) has ident pressed: their Mode A replies
  // carry SPI. Aircraft on the ground do not reply (squat switch). Mode A/C
  // draws use their own random streams: the Mode S messages, their noise
  // and their samples are unchanged by them (only collision flags can
  // change, where a Mode A/C reply overlaps).
  double modeac_rate_hz = 0.0;
  int modeac_radars = 3;
  double modeac_beam_deg = 3.0;
  double modeac_mode_c_share = 0.5;
  double modeac_reply_efficiency = 0.9;
  double modeac_spi_share = 0.0;

  // Mode A/C fruit (off when modeac_fruit_hz is 0): replies from aircraft
  // that are not in the traffic (beyond the decode range, or answering
  // radars this receiver cannot see), modeac_fruit_hz of them per second in
  // total, at Poisson times, a random squawk or altitude code (half each), a
  // carrier offset from the transmitter distribution, one path. The
  // direct-path SNR has a density proportional to 10^(-slope SNR / 10) over
  // [snr_min, snr_max]: slope 1 = emitters spread evenly over the area
  // (received power ~ 1/r^2, so N(> P) ~ 1/P), slope 0 = uniform in dB.
  // Calibration against real captures: core/README, "Synthetic IQ". Own
  // random stream.
  double modeac_fruit_hz = 0.0;
  double modeac_fruit_snr_min_db = 0.0;
  double modeac_fruit_snr_max_db = 30.0;
  double modeac_fruit_slope = 1.0;
  // Mode S fruit (off when modes_fruit_hz is 0): the same for Mode S
  // replies of aircraft outside the traffic (DF0 35%, DF11 35%, DF4 15%,
  // DF17 15%; random address and content, right parity). Own random stream.
  double modes_fruit_hz = 0.0;
  double modes_fruit_snr_min_db = 0.0;
  double modes_fruit_snr_max_db = 30.0;
  double modes_fruit_slope = 1.0;
};

// Checks every field is finite and in a physical range (the renderer assumes
// it: out-of-range values can give infinities). On failure *why says which.
[[nodiscard]] bool validate_iq_config(const IqConfig& cfg, std::string* why = nullptr);

// Receiver site and emitter state for one link (also used by tests).
struct Site {
  double lat = 0.0;
  double lon = 0.0;
  double ground_alt_m = 0.0;
  double antenna_height_m = 10.0;
};

struct Emitter {
  double lat = 0.0;
  double lon = 0.0;
  double alt_m = 0.0;              // above mean sea level
  double vel_east_mps = 0.0;
  double vel_north_mps = 0.0;
  double vel_up_mps = 0.0;
  double power_dbm = 54.0;
  double carrier_offset_hz = 0.0;  // transmitted carrier minus center_hz
};

inline constexpr int kMaxIqPaths = 2 + 6;   // direct, ground bounce, reflectors

struct IqPath {
  double delay_s = 0.0;            // after the direct arrival
  double amplitude = 0.0;          // relative to ADC full scale
  double phase_rad = 0.0;          // relative to the direct path
  double freq_hz = 0.0;            // baseband frequency of this path
};

struct LinkResult {
  double range_m = 0.0;            // slant range, direct path
  double ground_distance_m = 0.0;
  double range_rate_mps = 0.0;     // > 0 receding
  double elevation_deg = 0.0;      // at the receiver, with the k-factor bending
  double horizon_m = 0.0;          // radio horizon distance for this pair
  double path_loss_db = 0.0;       // free space + diffraction
  double antenna_gain_db = 0.0;    // receive antenna, direct path
  double tx_antenna_gain_db = 0.0; // direct path, relative to horizontal EIRP
  std::optional<double> terrain_loss_db;  // extra direct-path loss if profile is covered
  double power_dbm = 0.0;          // direct path at the antenna port, after cable
  double doppler_hz = 0.0;
  double baseband_hz = 0.0;        // direct path: offset + Doppler - LO error
  int n_paths = 0;
  bool has_ground_reflection = false;  // if present, follows the direct ray
  IqPath paths[kMaxIqPaths];
};

[[nodiscard]] LinkResult compute_link(const Site& site, const Emitter& e, const IqConfig& cfg);

// Per-aircraft transmitter (truth for the frequency-stability study, §22.5).
struct IqTransmitter {
  std::uint32_t icao = 0;
  std::uint8_t category = 0;
  double power_dbm = 0.0;
  double offset_hz = 0.0;          // at t = 0
  double drift_hz_per_s = 0.0;
};

// One rendered message and its truth. A Mode A/C reply has len 2, bytes =
// its code word big-endian (modes/mode_ac.hpp), icao = the aircraft that
// sent it and mode_ac 'A' or 'C' (0 for Mode S). sample_pos is F1's leading
// edge.
struct IqMessage {
  std::uint64_t tx_ns = 0;
  std::uint32_t icao = 0;
  std::uint8_t len = 0;
  std::uint8_t bytes[14] = {};
  char mode_ac = 0;
  bool fruit = false;              // fruit (IqConfig::*_fruit_*): no position; Mode A/C icao 0
  double lat = 0.0, lon = 0.0, alt_ft = 0.0;
  double arrival_s = 0.0;          // direct path, true time since the start
  double sample_pos = 0.0;         // direct-path preamble start, in recording samples
  std::int64_t first_sample = 0;   // span touched by any path, inclusive
  std::int64_t last_sample = 0;
  double snr_db = 0.0;             // direct-path power over noise in the full bandwidth
  double tx_offset_hz = 0.0;       // transmitter carrier - center (incl. drift, jitter)
  double observed_hz = 0.0;        // frequency as measured from the recording's samples
  double phase0 = 0.0;             // carrier phase at the preamble start
  LinkResult link;
  bool collided = false;           // overlaps another rendered message
  double interferer_db = -999.0;   // strongest overlapping message relative to this one
};

struct IqPlanStats {
  std::uint64_t transmissions = 0;
  std::uint64_t rendered = 0;
  std::uint64_t too_weak = 0;      // below min_snr_db
  std::uint64_t beyond_horizon = 0;  // rendered or not
  std::uint64_t terrain_covered = 0;  // direct profiles evaluated, rendered or not
  std::uint64_t terrain_attenuated = 0;
  std::uint64_t collided = 0;
  std::uint64_t modeac_replies = 0;  // Mode A/C replies rendered (included in rendered)
  std::uint64_t modeac_too_weak = 0;  // ... below min_snr_db (included in too_weak)
  std::uint64_t modeac_fruit = 0;    // Mode A/C fruit rendered (included in rendered)
  std::uint64_t modes_fruit = 0;     // Mode S fruit rendered (included in rendered)
};

struct IqPlan {
  std::vector<IqMessage> messages;       // sorted by first_sample
  std::vector<IqTransmitter> transmitters;  // one per aircraft
  std::uint64_t total_samples = 0;
  double noise_dbm = 0.0;                // thermal noise over the sample bandwidth
  double noise_sigma = 0.0;              // per component, relative to full scale
  std::int64_t max_span_samples = 0;     // longest rendered span, diffuse tail included (for chunk lookups)
  std::int64_t diffuse_tail_samples = 0; // rendered after last_sample for the diffuse copies (IqConfig::diffuse_*)
  IqPlanStats stats;
};

// Plans the recording from traffic with per-message state and per-aircraft
// metadata. Transmitters are drawn by ICAO unless the caller supplies
// one transmitter for every ICAO address in the traffic. cfg must pass validate_iq_config(). The
// recording lasts the traffic's duration plus the tail, extended so that
// every message (propagation delay and echoes included) ends inside it.
[[nodiscard]] IqPlan plan_iq(const SynthConfig& synth, const SynthOutput& traffic, const IqConfig& cfg,
                             std::span<const IqTransmitter> fixed_transmitters = {});

// Within-pulse shape of one message (IqConfig::pulse_edge_sigma_us etc.),
// after the per-aircraft draws. pulse_shape_on() says whether the shape
// model is on at all; when it is off the trapezoid pulses are rendered.
struct IqPulseShape {
  double edge_sigma_us = 0.0;      // 0 = trapezoid edges (rise_us / fall_us)
  double width_error_us = 0.0;
  double droop_per_us = 0.0;
  double chirp_rad = 0.0;
  double chirp_us = 0.13;
};
[[nodiscard]] bool pulse_shape_on(const IqConfig& cfg) noexcept;
[[nodiscard]] IqPulseShape pulse_shape_of(const IqConfig& cfg, const IqMessage& m);

// Diffuse copies of a message (IqConfig::diffuse_*): writes
// cfg.diffuse_echoes paths into out (delay after the direct arrival,
// amplitude relative to full scale, phase relative to the direct path,
// baseband frequency) and returns their number (0 when off).
int diffuse_paths(const IqConfig& cfg, const IqMessage& m, IqPath* out);
inline constexpr int kMaxDiffuseEchoes = 64;

// Rendering works on fixed chunks so the noise (seeded per chunk) and thus
// the output do not depend on how the caller splits the work.
inline constexpr std::size_t kIqChunkSamples = 1 << 16;

// Renders chunk `chunk` (samples [chunk * kIqChunkSamples, ...)) as
// interleaved I/Q floats relative to full scale, analog impairments
// applied, not yet quantized. `out` holds 2 * kIqChunkSamples floats;
// returns the number of samples in the chunk (fewer for the last one).
// Thread-safe: plan and config are only read.
std::size_t render_iq_chunk(const IqPlan& plan, const IqConfig& cfg, std::uint64_t chunk, float* out);

// ADC: clips to full scale and quantizes n samples into `dst`
// (n * iq_bytes_per_sample(format) bytes). Returns the number of samples
// with a clipped component.
std::uint64_t quantize_iq(const float* iq, std::size_t n, IqFormat format, std::uint8_t* dst);

// SigMF metadata (sigmf.org, v1.0.0) for the plan: global (datatype, rate,
// receiver, the configuration, every transmitter), one capture at
// center_hz, one annotation per rendered message with its truth.
[[nodiscard]] std::string sigmf_meta(const SynthConfig& synth, const IqConfig& cfg, const IqPlan& plan,
                                    bool scheduled = false);

}  // namespace adsb::sim
