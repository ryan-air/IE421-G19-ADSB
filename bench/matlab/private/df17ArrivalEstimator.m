function estimate = df17ArrivalEstimator()
%DF17ARRIVALESTIMATOR Look for the same payload before a decoded echo.
frameOffsets = (0:289).';
prefixOffsets = frameOffsets(1:97);
center = 10 * frameOffsets;
chipStart = 12 * (0:239);
phaseWeights = cell(1, 5);
for phase = 1:5
    edges = chipStart + 2 * (phase - 1);
    phaseWeights{phase} = max(0, min(edges + 12, center + 5) - max(edges, center - 5)) / 10;
end
% Require nine microseconds of evidence before the stronger arrival. The
% window extends through 40 microseconds, as in the C++ receiver.
lookback = 108:480;
estimate = @estimateArrival;

    function tick = estimateArrival(magnitude, decodedTick, payload, lastOutputTick)
        tick = decodedTick;
        pulseChips = [1 3 8 10 17 + 2 * (0:111) + double(~payload).'];
        template = zeros(numel(frameOffsets), 5);
        for phase = 1:5
            template(:, phase) = sum(phaseWeights{phase}(:, pulseChips), 2);
        end
        earlier = decodedTick - lookback;
        earlier = earlier(earlier >= 0 & earlier > lastOutputTick);
        firstSample = floor(earlier / 5);
        phases = mod(earlier, 5) + 1;
        % Use only input samples whose averaging window ends before the echo.
        mask = prefixOffsets < floor((decodedTick - 5 * firstSample - 3) / 5) + 1;
        quality = correlation(magnitude(firstSample + prefixOffsets + 1), template(1:97, phases), mask);
        [ranked, order] = sort(quality, 'descend');
        echoStart = floor(decodedTick / 5);
        echoTemplate = template(:, mod(decodedTick, 5) + 1);
        for candidate = order(ranked >= 0.9)
            % Before the decoded copy and during its quiet half-bits, the
            % earlier copy must explain the data as well as the preamble.
            offsets = firstSample(candidate) + frameOffsets - echoStart;
            quiet = offsets < 0 | echoTemplate(max(0, offsets) + 1) == 0;
            observed = magnitude(firstSample(candidate) + frameOffsets + 1);
            if correlation(observed, template(:, phases(candidate)), quiet) >= 0.85
                tick = earlier(candidate);
                return;
            end
        end
        % The bit detector's best phase need not be the best timestamp.
        % Test the adjacent Beast ticks using the whole verified payload.
        % Omitting the final sample leaves room for a phase across an input
        % sample boundary, including at the end of a decode block.
        nearby = decodedTick + [0 -1 1];
        nearby = nearby(nearby >= 0 & nearby >= lastOutputTick);
        if ~isempty(nearby)
            localOffsets = frameOffsets(1:end-1);
            localSamples = magnitude(floor(nearby / 5) + localOffsets + 1);
            localTemplate = template(1:end-1, mod(nearby, 5) + 1);
            [~, winner] = max(correlation(localSamples, localTemplate, true(size(localSamples))));
            tick = nearby(winner);
        end
    end
end

function fit = correlation(observed, expected, mask)
count = sum(mask, 1);
observed = (observed - sum(observed .* mask, 1) ./ count) .* mask;
expected = (expected - sum(expected .* mask, 1) ./ count) .* mask;
scale = sqrt(sum(observed .^ 2, 1) .* sum(expected .^ 2, 1));
fit = sum(observed .* expected, 1) ./ max(scale, eps);
end
