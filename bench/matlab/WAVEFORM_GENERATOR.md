# MATLAB ADS-B IQ generation

Run from the repository root in base MATLAB. Each output channel has a
SigMF IQ file and a truth file. Use a fresh output prefix for each run.

```matlab
addpath(fullfile(pwd, 'bench', 'matlab'));
stats = generateAdsbFleetSigmf(tempname, AircraftCount=150, Duration=2, Seed=421, ...
    GroundReflection=-0.4, Reflectors=[200 -100 80 12 180]);
testGenerateAdsbSigmf
testGenerateAdsbFleetSigmf
testGenerateAdsbPairSigmf
```

The fleet generator emits DF17 airborne position and velocity messages.
It models regional Cartesian propagation, Doppler, transmitter carrier
offset and drift, flat-ground and fixed-reflector paths, receiver
oscillator error and noise. Aircraft can follow seeded paths or a user
trajectory. Overlapping bursts add coherently. Annotated truth includes
payloads, fractional sample positions, channel power, carrier and paths.

| Input | Meaning |
| --- | --- |
| `AircraftCount`, `Seed` | Size and seed of the default fleet. |
| `Aircraft` | Optional rows `[ICAO, east, north, up, vEast, vNorth, vUp, TxPowerDbm, TxOffsetHz, TxDriftHzPerSec]`. Positions are in meters and velocity is in m/s. |
| `Schedule` | Optional rows `[transmitSeconds, aircraftRow, typeCode]`, with type 11 for position or 19 for velocity. An accompanying `ScheduledPayloads` column supplies exact DF17 hex. Set `Schedule=zeros(0,3)` for noise only. |
| `TrajectoryFcn` | Optional callback `[position,velocity] = f(aircraftRow,transmitSeconds)`. It returns two 1-by-3 ENU rows. |
| `Origin`, `ReceiverHeightM` | Regional `[latitudeDeg, longitudeDeg, groundAltitudeM]` origin and the receiver height in meters above that ground plane. |
| `Reflectors`, `GroundReflection` | Reflector rows `[eastM, northM, upM, excessLossDb, phaseDeg]` and a signed coefficient for the ground reflection. |
| `CaptureProfile`, `CaptureReceiver` | Optional local 2.4 MS/s RF profile and `"rx1"` or `"rx2"`. An explicit aircraft array supplies its own RF settings unless `ApplyProfileToAircraft=true`. |
| `NoisePowerDbm`, `FullScaleDbm` | Total complex noise power and power for unit peak complex voltage. Use `NoisePowerDbm=-Inf` for a noise-free fixture. |
| `Format` | SigMF `cf32_le`, `cu8`, `ci8` or `ci16_le`. |

The shaped renderer averages each sample aperture and joins adjacent active
half-chips into a continuous pulse. Its waveforms use an ideal ADC sample
clock and a simple regional propagation model. The file-based workflow is
suited to offline receiver experiments.

## Workbench scenario

Start the [IQ workbench](../iq-gui/README.md) with `--matlab PATH` and
choose **MATLAB** under **IQ generator**. Both backends accept the same
explicit scheduled replies and write SigMF for the common decoder and
scorer. Each has its own model for seeded traffic.

A downloaded MATLAB request also works directly in base MATLAB.

```matlab
stats = runAdsbScenarioSigmf("matlab-scenario.json", tempname);
```

For a request selecting a local capture profile, supply that profile as
the third argument. The workbench uses the file configured with
`--capture-profile`. To fit a local profile, pass per-aircraft carrier
fits from `carrier-study.py --aircraft-out` to
[`fitCaptureProfile.py`](fitCaptureProfile.py), along with one or more
`--pair LABEL RX1 RX2` windows in SC16Q11 and optional `--holdout` windows.

## Paired receivers and observed tracks

`generateAdsbPairSigmf` evaluates the transmissions once, then applies
receiver-specific positions, gain, phase, group delay, oscillator and
noise settings. Both recordings carry a common event ID for each
emission and retain channel-specific arrival and overlap truth. The
writer publishes two ordinary SigMF recordings and a manifest.

```matlab
antennas = struct('PositionENU',{[0 0 10],[1.5 0 10]});
stats = generateAdsbPairSigmf(tempname, antennas, AircraftCount=4, Duration=1);
```

To replay local tracks, use `exportCorridorScene.py` with a decoded clean
DF17 union, its per-receiver Beast witnesses, a specified capture-relative
window and the selected aircraft. Pass the scene to `loadAdsbCorridor` or
to `generateAdsbCorridorFixtures` with a local capture profile. The fixture
runner writes normal traffic, controlled overlaps, and a weak-only control.
Use `scoreAdsbCorridorPair.py` on a sample-aligned paired recording to compare
individual C++ decodes, their union, and magnitude diversity. A real antenna
study requires measured baseline geometry and relative RF calibration.

## Explicit sample-aperture fixtures

Use `generateAdsbSigmf` when the DF17 payload, receive time, and complex
gain are known. It integrates rectangular pulses and the rotating
carrier over each sample aperture. Optional echo vectors add delayed
copies with separate complex gains.

```matlab
msg = struct('Hex',"8D40621D58C382D690C8AC2863A7", 'ArrivalS',40e-6, ...
    'Gain',0.3, 'FrequencyHz',20000, 'EchoDelayS',1.3e-6, 'EchoGain',-0.3i);
paths = generateAdsbSigmf(tempname, msg, SampleRate=2.4e6, NoiseRms=0.002);
```

MathWorks' SoC transceiver example provides a variable-rate packet source.
The Communications Toolbox example decodes captured or live IQ.
The project's waveform producer and receiver adapters exchange samples
through SigMF.
[MathWorks SoC transceiver](https://www.mathworks.com/help/soc/ug/ADSB.html) ·
[MathWorks ADS-B receiver](https://www.mathworks.com/help/comm/ug/airplane-tracking-using-ads-b-signals.html)
