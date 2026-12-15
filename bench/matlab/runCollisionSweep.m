function summary = runCollisionSweep(outputDir, workers, models)
%RUNCOLLISIONSWEEP Score paired DF17 overlaps against synthetic ground truth.
% workers = 0 runs serially. A positive value uses a local parallel pool.
arguments
    outputDir (1,1) string
    workers (1,1) double {mustBeInteger, mustBeNonnegative} = 0
    models (1,:) string {mustBeMember(models, ["direct", "two-ray", "rf-compression", "adc-clipping"])} = ...
        ["direct", "two-ray", "rf-compression", "adc-clipping"]
end
if ~isfolder(outputDir)
    mkdir(outputDir);
end
[ok, info] = fileattrib(outputDir);
assert(ok, 'Cannot resolve sweep output directory.');
outputDir = info.Name;
[spacing, ratio, carrier] = ndgrid([-80 -35 0 20 60 105], [5 10 16], [0 80 200]);
cases = [spacing(:), ratio(:), carrier(:)];
summary = cell(size(models));
if workers == 0
    for i = 1:numel(models)
        summary{i} = runModel(models(i), cases, outputDir);
    end
else
    pool = gcp('nocreate');
    if isempty(pool)
        pool = parpool('Processes', workers);
    end
    parfor (i = 1:numel(models), pool.NumWorkers)
        summary{i} = runModel(models(i), cases, outputDir);
    end
end
summary = [summary{:}];
out = fopen(fullfile(outputDir, 'summary.json'), 'w');
assert(out >= 0, 'Cannot write sweep summary.');
closeOut = onCleanup(@() fclose(out));
fprintf(out, '%s\n', jsonencode(summary, PrettyPrint=true));
end

function summary = runModel(model, cases, outputDir)
fs = 2.4e6;
stride = 1700;
oversample = 8;
payloads = [hexBits('8DA00001205054D4071820AF1D1C'), hexBits('8DA00002205054D40B2820AB1C7F')];
random = RandStream('mt19937ar', Seed=4720);
t = ((0:stride*oversample-1).' + 0.5) / oversample / fs - 0.5 / fs;
iq = complex(zeros(stride, size(cases, 1)));
stamps = zeros(size(cases, 1), 2);
for i = 1:size(cases, 1)
    local = [220e-6, (220+cases(i,1))*1e-6] + rand(random) / fs;
    first = pulseTrain(t, local(1), payloads(:,1), 48e3, rand(random));
    second = pulseTrain(t, local(2), payloads(:,2), (48-cases(i,3))*1e3, rand(random));
    if model == "two-ray"
        [first, delay1] = propagate(first, oversample*fs, [2800; 0; 800], [-170; 20; 0]);
        [second, delay2] = propagate(second, oversample*fs, [1400; 200; 1000], [120; 90; 0]);
        local = local + [delay1 delay2];
    end
    waveform = .55 * (first + 10^(-cases(i,2)/20) * second);
    iq(:,i) = mean(reshape(waveform, oversample, []), 1).';
    stamps(i,:) = local + (i-1)*stride/fs;
end
iq = iq(:);
if model == "rf-compression"
    iq = compressRf(iq, fs);
end
iq = iq + 0.004 * (randn(random,numel(iq),1) + 1i * randn(random,numel(iq),1));
if model == "adc-clipping"
    % Independent fixed-point ADC with per-component saturation and rounding.
    iq = double(fi(2.8 * iq, true, 8, 7, OverflowAction='Saturate', RoundingMethod='Nearest'));
end
base = preambleStudyReceiver('soft', true, 1, 'sequence-and-repair', true, true);
trial = collisionStudyReceiver();
[baseline, baselineSeconds] = runReceiver(base, single(iq));
[cancelled, cancelSeconds] = runReceiver(trial, single(iq));
[baselineError, baselineUnmatched] = match(stamps, payloads, baseline);
[cancelError, cancelUnmatched] = match(stamps, payloads, cancelled);
preserved = arrayfun(@(packet) any(arrayfun(@(other) isequal(packet, other), cancelled)), baseline);
assert(all(preserved), 'Cancellation must retain the original outputs.');
rows = array2table([cases, baselineError*1e9, cancelError*1e9], VariableNames={ ...
    'weakStartMinusStrongUs', 'powerDifferenceDb', 'carrierDifferenceKHz', ...
    'baselineStrongNs', 'baselineWeakNs', 'cancellationStrongNs', 'cancellationWeakNs'});
writetable(rows, fullfile(outputDir, model + ".csv"));
summary = struct('model', model, 'truth', numel(stamps), 'pairCount', size(stamps,1), ...
    'baseline', metrics(baselineError, baselineUnmatched, baselineSeconds), ...
    'cancellation', metrics(cancelError, cancelUnmatched, cancelSeconds), 'work', trial.Statistics());
fprintf('%s matched %d -> %d, unmatched %d -> %d\n', model, summary.baseline.matched, ...
    summary.cancellation.matched, baselineUnmatched, cancelUnmatched);
end

function [packets, elapsed] = runReceiver(receiver, iq)
fs = receiver.SampleRate;
n = receiver.SamplesPerFrame;
packets = struct('RawBits', {}, 'CRCError', {}, 'Time', {});
t = tic;
for start = 1:n:numel(iq)
    frame = iq(start:min(numel(iq), start+n-1));
    time = (start-1)/fs;
    if start+n > numel(iq) && isfield(receiver, 'DecodeFinal')
        found = receiver.DecodeFinal(frame, time);
    else
        frame(end+1:n,1) = 0;
        found = receiver.Decode(frame, time);
    end
    packets = [packets, found]; %#ok<AGROW>
end
elapsed = toc(t);
end

function [error, unmatched] = match(stamps, payloads, packets)
error = NaN(size(stamps));
unmatched = 0;
for packet = packets
    column = find(all(payloads == packet.RawBits, 1), 1);
    if ~isempty(column)
        [distance, row] = min(abs(stamps(:,column) - packet.Time));
        if distance <= 4/2.4e6 && isnan(error(row,column))
            error(row,column) = packet.Time - stamps(row,column);
            continue;
        end
    end
    unmatched = unmatched + 1;
end
end

function row = metrics(errors, unmatched, seconds)
row = struct('matched', nnz(isfinite(errors)), 'weakMatched', nnz(isfinite(errors(:,2))), ...
    'unmatched', unmatched, 'p99Ns', prctile(abs(errors(isfinite(errors)))*1e9, 99), 'seconds', seconds);
end

function bits = hexBits(payload)
bytes = sscanf(payload, '%2x');
bits = reshape(dec2bin(bytes, 8).' == '1', [], 1);
end

function signal = pulseTrain(t, stamp, bits, hz, phase)
% Raised-cosine edges are independent of the receiver's trapezoid template.
chips = [0 2 7 9 16 + 2*(0:111) + double(~bits).'] * 0.5e-6;
signal = zeros(size(t));
for left = chips + stamp
    inside = t >= left-55e-9 & t <= left+0.58e-6;
    elapsed = t(inside)-left;
    rising = min(1,max(0,(elapsed+55e-9)/110e-9));
    falling = min(1,max(0,(0.58e-6-elapsed)/160e-9));
    signal(inside) = signal(inside) + 0.5-0.5*cos(pi * min(rising, falling));
end
signal = signal .* exp(2i*pi*(hz*(t-stamp) + phase));
end

function [signal, delay] = propagate(waveform, fs, aircraft, velocity)
receiver = [0; 0; 65];
channel = widebandTwoRayChannel(SampleRate=fs, OperatingFrequency=1090e6, ...
    GroundReflectionCoefficient=-0.65, CombinedRaysOutput=false);
rays = channel([waveform waveform], aircraft, receiver, velocity, zeros(3,1));
assert(max(abs(rays(:,1))) > 0, 'The independently propagated direct path is empty.');
signal = sum(rays, 2) * max(abs(waveform)) / max(abs(rays(:,1)));
delay = norm(aircraft-receiver) / physconst('LightSpeed');
end

function output = compressRf(iq, fs)
stage = amplifier(Gain=10, OIP3=4);
budget = rfbudget(stage, 1090e6, -23, fs);
chain = rfsystem(budget, Library='IdealizedBaseband');
modelName = chain.ModelName;
cleanup = onCleanup(@() close_system(modelName, 0));
set_param([modelName '/Thermal noise'], 'NoiseSrc', 'None');
% This single, memoryless amplifier has radial gain in complex baseband.
% Measure its response once with RF Blockset, then apply it to all cases.
radius = abs(iq);
levels = linspace(0, max(radius), 129).';
normalized = chain(repelem(levels, 4) * 0.02) / (0.02 * sqrt(10));
measured = normalized(4:4:end);
assert(numel(measured) == numel(levels) && all(isfinite(measured)), 'Invalid RF amplifier response.');
assert(abs(abs(measured(end)) - levels(end)) > 0.01*levels(end), 'RF amplifier did not compress the waveform.');
output = interp1(levels, measured, radius) .* exp(1i*angle(iq));
release(chain);
end
