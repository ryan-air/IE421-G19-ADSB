function testPreambleStudyReceiver()
% A valid frame crossing the input boundary and a CRC failure after it.
receiver = preambleStudyReceiver('soft', true);
frame = receiver.SamplesPerFrame;
payload = uint8([141 64 98 29 88 195 130 214 144 200 172 40 99 167]);
bits = reshape(dec2bin(payload, 8).' - '0', [], 1) > 0;
invalid = bits;
invalid(50) = ~invalid(50);
start = frame - 40 + 0.4;
continuous = pulseTrain(bits, start, 2 * frame) + pulseTrain(invalid, frame + 400.2, 2 * frame);

assert(isempty(receiver.Decode(continuous(1:frame), 0)));
packets = receiver.Decode(continuous(frame + 1:end), frame / receiver.SampleRate);
assert(numel(packets) == 1);
assert(isequal(packets.RawBits, bits) && ~packets.CRCError);
assert(abs(packets.Time * receiver.SampleRate - start) <= 1);
stats = receiver.Statistics();
assert(stats.DF17Trials > stats.CRCTrialsPassed && stats.Frames == 1);

assert(isempty(receiver.Decode(zeros(frame, 1), 0)));
stats = receiver.Statistics();
assert(stats.Peaks == 0 && stats.Frames == 0);
strict = preambleStudyReceiver('strict', false);
assert(isempty(strict.Decode(pulseTrain(invalid, 100.2, frame), 0)));

% A spurious pulse in an otherwise quiet preamble chip leaves the payload
% intact. The soft gate keeps the candidate and the strict gate drops it.
start = 400.2;
left = start + 13 * 1.2;
sample = (0:frame - 1).';
extra = max(0, min(sample + 0.5, left + 1.2) - max(sample - 0.5, left));
distorted = pulseTrain(bits, start, frame) + extra;
assert(isempty(strict.Decode(distorted, 0)));
recovered = receiver.Decode(distorted, 0);
assert(numel(recovered) == 1 && isequal(recovered.RawBits, bits));

testSequence(bits);
testRepair(bits, invalid, frame);
testFirstArrival(bits);
end

function testSequence(bits)
phase = 0.4;
center = 10 * (0:289);
start = 12 * (0:239).' + 10 * phase;
weights = max(0, min(start + 12, center + 5) - max(start, center - 5));
decode = df17SequenceDetector(weights, [1 3 8 10]);
otherFormat = bits;
otherFormat(5) = false;
frames = [pulseTrain(bits, phase, 290), pulseTrain(otherFormat, phase, 290)];
[decoded, kept] = decode(frames);
assert(isequal(kept, 1) && isequal(decoded, bits));
end

function testRepair(bits, invalid, frame)
% An untrusted address cannot be learned from a low-margin CRC repair.
early = pulseTrain(invalid, 100.2, frame, 50);
clean = pulseTrain(bits, 1000.2, frame);
late = pulseTrain(invalid, 2000.2, frame, 50);
receiver = preambleStudyReceiver('soft', true, 1, 'repair');
assert(isempty(receiver.Decode(early, 0)));
packets = receiver.Decode(early + clean + late, 0);
assert(numel(packets) == 2);
assert(all([packets.Time] * receiver.SampleRate > 990));
assert(isequal(packets(1).RawBits, bits) && isequal(packets(2).RawBits, bits));
statistics = receiver.Statistics();
assert(statistics.Repaired == 1);
assert(isempty(receiver.Decode(late, 61)));
end

function testFirstArrival(bits)
estimate = df17ArrivalEstimator();
direct = 500;
echo = 785;
samples = 0.3 * pulseTrain(bits, direct / 5, 750) + pulseTrain(bits, echo / 5, 750);
assert(abs(estimate(samples, echo, bits, -Inf) - direct) <= 2);
assert(estimate(samples, echo, bits, echo - 108) == echo);
other = bits;
other(17:2:end) = ~other(17:2:end);
overlap = 0.3 * pulseTrain(other, direct / 5, 750) + pulseTrain(bits, echo / 5, 750);
assert(estimate(overlap, echo, bits, -Inf) == echo);
directOnly = pulseTrain(bits, direct / 5, 750);
assert(estimate(directOnly, direct + 1, bits, -Inf) == direct);
assert(estimate(directOnly, direct + 1, bits, direct + 1) == direct + 1);
end

function iq = pulseTrain(bits, start, sampleCount, weakBit)
% Ideal half-microsecond pulses averaged over the receiver's input samples.
chip = 1.2;
on = [0 2 7 9 16 + 2 * (0:111) + double(~bits).'];
amplitudes = ones(size(on));
if nargin == 4
    amplitudes(4 + weakBit) = 0.25;
end
sample = (0:sampleCount - 1).';
iq = zeros(sampleCount, 1);
for pulse = 1:numel(on)
    left = start + chip * on(pulse);
    indices = find(sample + 0.5 > left & sample - 0.5 < left + chip);
    iq(indices) = iq(indices) + amplitudes(pulse) * ...
        (min(sample(indices) + 0.5, left + chip) - max(sample(indices) - 0.5, left));
end
end
