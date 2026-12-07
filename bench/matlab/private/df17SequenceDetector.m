function decode = df17SequenceDetector(overlap, preambleOn)
%DF17SEQUENCEDETECTOR Fit a two-state PPM sequence to the original samples.
% overlap contains the occupied tenths of each input sample for each chip.
[chips, samples] = find(overlap);
lastChip = accumarray(samples, chips, [size(overlap, 2), 1], @max, 0);
preamble = find(lastChip > 0 & lastChip <= 16);
template = sum(overlap(preambleOn, preamble), 1).' / 10;
centered = template - mean(template);
fitSlope = centered.' / (centered.' * centered);
indices = cell(1, 112);
levels = cell(1, 112);
for bit = 1:112
    % Assign a shared sample to the later bit. Lane order is 00,01,10,11
    % for the last bit and this bit. A zero pulses in the second chip.
    firstChip = 17 + 2 * (bit - 1);
    indices{bit} = find(lastChip == firstChip | lastChip == firstChip + 1);
    first = overlap(firstChip, indices{bit}).';
    second = overlap(firstChip + 1, indices{bit}).';
    prior = (bit > 1) * overlap(firstChip - 1, indices{bit}).';
    levels{bit} = 1 + [second + prior, first + prior, second, first];
end
levelSquared = ((0:10).' / 10) .^ 2;
decode = @decodeFrames;

    function [bits, kept] = decodeFrames(frames)
        amplitude = fitSlope * frames(preamble, :);
        kept = find(amplitude > 0);
        frames = frames(:, kept);
        amplitude = amplitude(kept);
        noise = max(0, mean(frames(preamble, :), 1) - mean(template) * amplitude);
        expected = sqrt(levelSquared * amplitude .^ 2 + noise .^ 2);
        costs = [zeros(1, numel(kept)); inf(1, numel(kept))];
        prefix = zeros(2, numel(kept), 'uint8');
        bits = false(112, 0);
        if isempty(kept)
            return;
        end
        for bit = 1:112
            transitions = costs([1 1 2 2], :);
            sampleIndices = indices{bit};
            sampleLevels = levels{bit};
            for k = 1:numel(sampleIndices)
                residual = frames(sampleIndices(k), :) - expected(sampleLevels(k, :), :);
                transitions = transitions + residual .^ 2;
            end
            fromOne = transitions(3:4, :) < transitions(1:2, :);
            costs = min(transitions(1:2, :), transitions(3:4, :));
            if bit <= 5
                prefix = bitshift(uint8(~fromOne) .* prefix(1, :) + ...
                    uint8(fromOne) .* prefix(2, :), 1) + uint8([0; 1]);
                if bit == 5
                    % A DF17 path must end its format field in state 1.
                    % Its best prefix must already be the survivor there.
                    possible = prefix(2, :) == 17;
                    kept = kept(possible);
                    if isempty(kept)
                        return;
                    end
                    costs = costs(:, possible);
                    frames = frames(:, possible);
                    expected = expected(:, possible);
                    prevZero = false(112, numel(kept));
                    prevOne = false(112, numel(kept));
                end
            else
                prevZero(bit, :) = fromOne(1, :);
                prevOne(bit, :) = fromOne(2, :);
            end
        end

        state = costs(2, :) < costs(1, :);
        bits = false(112, numel(kept));
        for bit = 112:-1:6
            bits(bit, :) = state;
            state = (state & prevOne(bit, :)) | (~state & prevZero(bit, :));
        end
        % A winning path that traces back to state zero has another DF.
        kept = kept(state);
        bits = bits(:, state);
        bits([1 5], :) = true;
    end
end
