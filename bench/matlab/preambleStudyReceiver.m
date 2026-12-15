function receiver = preambleStudyReceiver(gate, retryPhases, minContrast, recovery, retrySequence, retimeEchoes)
%PREAMBLESTUDYRECEIVER Compare DF17 preamble gates on the same 2.4 MS/s IQ.
% An independent, toolbox-free receiver for synthetic IQ experiments.
% gate is 'strict' or 'soft'. retryPhases tries up to five starts within the
% selected input sample, in decreasing preamble contrast. minContrast is
% relative to the block median magnitude.
% recovery selects 'hard', 'sequence', 'repair' or 'sequence-and-repair'.
% Repairs only use recent, independently CRC-verified aircraft addresses.
% retrySequence permits a second fit at a phase with a hard DF17 header.
% retimeEchoes verifies earlier arrivals and refines other timestamps by a
% whole-payload fit over adjacent Beast ticks.
% Decode can also return a mask for packets found by hard decisions with
% a valid CRC, for use as cancellation donors.
if nargin < 3
    minContrast = 0.75;
end
if nargin < 4
    recovery = 'hard';
end
if nargin < 5
    retrySequence = false;
end
if nargin < 6
    retimeEchoes = false;
end
gate = validatestring(gate, {'strict', 'soft'});
recovery = validatestring(recovery, {'hard', 'sequence', 'repair', 'sequence-and-repair'});
useSequence = any(strcmp(recovery, {'sequence', 'sequence-and-repair'}));
useRepair = any(strcmp(recovery, {'repair', 'sequence-and-repair'}));
validateattributes(retryPhases, {'logical'}, {'scalar'});
validateattributes(retrySequence, {'logical'}, {'scalar'});
validateattributes(retimeEchoes, {'logical'}, {'scalar'});
validateattributes(minContrast, {'numeric'}, {'scalar', 'real', 'finite', 'positive'});
sampleRate = 2.4e6;
phaseCount = 5;
% At 12 MHz there are five ticks per input sample and six per half-bit.
% Use half-ticks here so sample-window edges stay at integer coordinates.
centers = 10 * (0:289);
preambleOn = [1 3 8 10];
preambleOff = setdiff(1:16, preambleOn);
chipStart = 12 * (0:239).';
weights = cell(1, phaseCount);
contrast = cell(1, phaseCount);
bitWeights = cell(1, phaseCount);
headWeights = cell(1, phaseCount);
sequenceDetector = cell(1, phaseCount);
for phase = 1:phaseCount
    start = chipStart + 2 * (phase - 1);
    overlap = max(0, min(start + 12, centers + 5) - max(start, centers - 5)) / 12;
    weights{phase} = overlap(1:16, 1:21);
    contrast{phase} = mean(weights{phase}(preambleOn, :), 1) - ...
        mean(weights{phase}(preambleOff, :), 1);
    bitWeights{phase} = sparse(overlap(17:2:end, :) - overlap(18:2:end, :));
    % Five bits span offsets 0:33, including the preamble.
    headWeights{phase} = bitWeights{phase}(1:5, 1:34);
    if useSequence
        sequenceDetector{phase} = df17SequenceDetector(round(12 * overlap), preambleOn);
    end
end
if useRepair
    [repairSyndromes, repairBits] = prepareRepairs();
    known = containers.Map('KeyType', 'uint32', 'ValueType', 'double');
end
addressLifetime = 60;
nextAddressPrune = addressLifetime;
historySamples = ceil(sampleRate * 40e-6);
duplicateWindow = 8e-6;
if retimeEchoes
    estimateArrival = df17ArrivalEstimator();
    duplicateWindow = 200e-6;
end

tail = [];
history = [];
previousPeak = -Inf;
lastPayload = false(112, 0);
lastTime = [];
lastOutputTick = -Inf;
counters = emptyStatistics();
receiver = struct('SampleRate', sampleRate, 'SamplesPerFrame', 2^16, ...
    'Decode', @decode, 'Statistics', @statistics);

    function [packets, hard] = decode(iq, time)
        packets = struct('RawBits', {}, 'CRCError', {}, 'Time', {});
        hard = false(1,0);
        if time == 0
            tail = [];
            history = [];
            previousPeak = -Inf;
            lastPayload = false(112, 0);
            lastTime = [];
            lastOutputTick = -Inf;
            counters = emptyStatistics();
            if useRepair
                known = containers.Map('KeyType', 'uint32', 'ValueType', 'double');
                nextAddressPrune = addressLifetime;
            end
        end
        firstSample = round(time * sampleRate) - numel(tail);
        if useRepair && time >= nextAddressPrune
            addresses = keys(known);
            stamps = values(known, addresses);
            expired = addresses([stamps{:}] < firstSample / sampleRate - addressLifetime);
            if ~isempty(expired)
                remove(known, expired);
            end
            nextAddressPrune = time + addressLifetime;
        end
        magnitude = [tail; double(abs(iq(:)))];
        complete = numel(magnitude) - centers(end) / 10;
        if complete <= 0
            tail = magnitude;
            return;
        end
        % Evaluate one extra preamble to check the last complete start's
        % right neighbor. Retain that start and its incomplete payload.
        scores = zeros(complete + 1, phaseCount);
        for phase = 1:phaseCount
            filtered = conv(magnitude, flip(contrast{phase}(:)), 'valid');
            scores(:, phase) = filtered(1:complete + 1);
        end
        [peak, bestPhase] = max(scores, [], 2);
        % A median amplitude gives a stable noise scale in sparse RF traffic.
        threshold = minContrast * median(magnitude);
        selected = peak(1:complete);
        starts = find(selected > threshold & ...
            selected > [previousPeak; selected(1:end-1)] & selected >= peak(2:end));
        previousPeak = peak(complete);
        tail = magnitude(complete + 1:end);
        counters.Peaks = counters.Peaks + numel(starts);
        winningPhase = zeros(size(starts));
        sequencePhases = zeros(numel(starts), 1 + retrySequence);
        payload = false(112, numel(starts));
        if useRepair
            repairPhase = zeros(size(starts));
            repairedPayload = false(112, numel(starts));
        end
        if retryPhases
            [rankedScores, rankedPhases] = sort(scores(starts, :), 2, 'descend');
        else
            rankedScores = selected(starts);
            rankedPhases = bestPhase(starts);
        end
        % Stop once the strongest CRC-passing phase has been found.
        for rank = 1:size(rankedPhases, 2)
            pending = find(winningPhase == 0 & rankedScores(:, rank) > threshold);
            if isempty(pending)
                break;
            end
            for phase = 1:phaseCount
                trial = pending(rankedPhases(pending, rank) == phase);
                if isempty(trial)
                    continue;
                end
                chips = weights{phase} * magnitude(starts(trial).' + (0:20).');
                on = chips(preambleOn, :);
                off = chips(preambleOff, :);
                offMean = mean(off, 1);
                if strcmp(gate, 'strict')
                    level = (mean(on, 1) + offMean) / 2;
                    accept = all(on > level, 1) & all(off <= level, 1);
                else
                    accept = all(on > offMean, 1);
                end
                trial = trial(accept);
                counters.PreambleTrials = counters.PreambleTrials + numel(trial);
                if useSequence
                    bestGated = trial(sequencePhases(trial, 1) == 0);
                    sequencePhases(bestGated, 1) = phase;
                end
                if isempty(trial)
                    continue;
                end
                % Reject other formats before extracting all 112 bits.
                head = headWeights{phase} * magnitude(starts(trial).' + (0:33).');
                trial = trial(isDf17(head > 0));
                counters.DF17Trials = counters.DF17Trials + numel(trial);
                if useSequence && retrySequence
                    alternate = trial(sequencePhases(trial, 1) ~= phase & sequencePhases(trial, 2) == 0);
                    sequencePhases(alternate, 2) = phase;
                end
                if isempty(trial)
                    continue;
                end
                decisions = bitWeights{phase} * magnitude(starts(trial).' + (0:289).');
                bits = decisions > 0;
                syndrome = crcSyndrome(bits);
                valid = syndrome == 0;
                counters.CRCTrialsPassed = counters.CRCTrialsPassed + nnz(valid);
                winningPhase(trial(valid)) = phase;
                payload(:, trial(valid)) = bits(:, valid);
                if useRepair
                    [possible, locations] = ismember(syndrome, repairSyndromes);
                    for column = reshape(find(possible(:) & repairPhase(trial) == 0), 1, [])
                        flipBits = repairBits(locations(column), :);
                        flipBits = flipBits(flipBits ~= 0);
                        [~, unreliable] = sort(abs(decisions(33:end, column)));
                        if all(ismember(flipBits, unreliable(1:4) + 32))
                            candidate = trial(column);
                            repairPhase(candidate) = phase;
                            repairedPayload(:, candidate) = bits(:, column);
                            repairedPayload(flipBits, candidate) = ~bits(flipBits, column);
                        end
                    end
                end
            end
        end

        hardCandidate = winningPhase ~= 0;
        if useSequence
            % Try the strongest gated phase, then a plausible alternate
            % only if its hard-decision header already indicated DF17.
            for pass = 1:size(sequencePhases, 2)
                for phase = 1:phaseCount
                    trial = find(winningPhase == 0 & sequencePhases(:, pass) == phase);
                    if isempty(trial)
                        continue;
                    end
                    counters.SequenceTrials = counters.SequenceTrials + numel(trial);
                    [bits, kept] = sequenceDetector{phase}(magnitude(starts(trial).' + (0:289).'));
                    counters.SequenceCRCTrials = counters.SequenceCRCTrials + numel(kept);
                    if isempty(kept)
                        continue;
                    end
                    valid = crcSyndrome(bits) == 0;
                    accepted = trial(kept(valid));
                    counters.SequenceAccepted = counters.SequenceAccepted + numel(accepted);
                    counters.SequenceRetryAccepted = counters.SequenceRetryAccepted + (pass == 2) * numel(accepted);
                    winningPhase(accepted) = phase;
                    payload(:, accepted) = bits(:, valid);
                end
            end
        end

        repaired = false(size(starts));
        if useRepair
            repaired = winningPhase == 0 & repairPhase ~= 0;
            winningPhase(repaired) = repairPhase(repaired);
            payload(:, repaired) = repairedPayload(:, repaired);
        end
        if retimeEchoes
            withHistory = [history; magnitude];
            historyTick = 5 * (firstSample - numel(history));
            passed = numel(history) + complete;
            history = withHistory(max(1, passed - historySamples + 1):passed);
        end
        % At most one payload per peak. Suppress nearby copies of a payload,
        % including copies that arrive across an input-frame boundary.
        for index = reshape(find(winningPhase), 1, [])
            decodedTick = 5 * (firstSample + starts(index) - 1) + winningPhase(index) - 1;
            tick = decodedTick;
            bits = payload(:, index);
            if retimeEchoes
                tick = historyTick + estimateArrival(withHistory, decodedTick - historyTick, bits, ...
                    lastOutputTick - historyTick);
            end
            stamp = tick / 12e6;
            if useRepair
                address = uint32((2 .^ (23:-1:0)) * double(bits(9:32)));
                if repaired(index)
                    if ~isKey(known, address) || stamp - known(address) > addressLifetime
                        continue;
                    end
                else
                    known(address) = stamp;
                end
            end
            recent = stamp - lastTime < duplicateWindow;
            lastTime = lastTime(recent);
            lastPayload = lastPayload(:, recent);
            if any(all(lastPayload == bits, 1))
                continue;
            end
            packets(end + 1) = struct('RawBits', bits, 'CRCError', false, 'Time', stamp); %#ok<AGROW>
            if nargout > 1
                hard(end + 1) = hardCandidate(index); %#ok<AGROW>
            end
            lastTime(end + 1) = stamp;
            lastPayload(:, end + 1) = bits;
            lastOutputTick = tick;
            counters.Repaired = counters.Repaired + repaired(index);
            counters.Retimed = counters.Retimed + (decodedTick - tick > 1);
            counters.Refined = counters.Refined + (abs(decodedTick - tick) == 1);
        end
        counters.Frames = counters.Frames + numel(packets);
    end

    function stats = statistics()
        stats = counters;
    end
end

function stats = emptyStatistics()
stats = struct('Peaks', 0, 'PreambleTrials', 0, 'DF17Trials', 0, ...
    'CRCTrialsPassed', 0, 'Frames', 0, 'SequenceTrials', 0, 'SequenceCRCTrials', 0, ...
    'SequenceAccepted', 0, 'SequenceRetryAccepted', 0, 'Repaired', 0, 'Retimed', 0, 'Refined', 0);
end

function df17 = isDf17(bits)
df17 = all(bits(1:5, :) == [true; false; false; false; true], 1);
end

function [syndromes, locations] = prepareRepairs()
% Use the CRC's linearity. A syndrome can uniquely identify a single bit
% or a pair in this list. Preserve the format and ICAO address bits.
positions = (33:112).';
errorBits = false(112, numel(positions));
errorBits(sub2ind(size(errorBits), positions, (1:numel(positions)).')) = true;
single = crcSyndrome(errorBits).';
pairs = nchoosek(1:numel(positions), 2);
allSyndromes = [single; bitxor(single(pairs(:, 1)), single(pairs(:, 2)))];
allLocations = [positions, zeros(size(positions)); positions(pairs)];
[syndromes, first, group] = unique(allSyndromes);
unambiguous = accumarray(group, 1) == 1;
syndromes = syndromes(unambiguous);
locations = allLocations(first(unambiguous), :);
end

function register = crcSyndrome(bits)
persistent table mask
if isempty(table)
    mask = uint32(hex2dec('FFFFFF'));
    polynomial = uint32(hex2dec('FFF409'));
    table = bitshift(uint32(0:255), 16);
    for bit = 1:8
        feedback = uint32(bitget(table, 24));
        table = bitxor(bitand(bitshift(table, 1), mask), polynomial .* feedback);
    end
end
packed = reshape([128 64 32 16 8 4 2 1] * reshape(double(bits), 8, []), 14, []);
register = zeros(1, size(bits, 2), 'uint32');
for byte = 1:14
    index = bitxor(bitshift(register, -16), uint32(packed(byte, :)));
    register = bitxor(bitand(bitshift(register, 8), mask), table(double(index) + 1));
end
end
