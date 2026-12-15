function testCollisionStudyReceiver()
% A weak overlap straddles a read boundary and is finished at EOF.
receiver = collisionStudyReceiver();
frame = receiver.SamplesPerFrame;
offset = 120;
strong = hexBits('8DA00001205054D4071820AF1D1C');
weak = hexBits('8DA00002205054D40B2820AB1C7F');
first = frame-offset+0.35;
second = first+48.2;
width = offset+400;
window = .55 * df17ComplexTemplate(width, .35, 119600, strong) + ...
    .14i * df17ComplexTemplate(width, 48.55, -79500, weak);
iq = complex(zeros(frame+400,1,'single'));
iq(frame-offset+1:end) = single(window);
% A repeatable, quiet background avoids a zero noise gate.
iq = iq + single(.0005 * exp(2i*pi*((0:numel(iq)-1).')*0.403));
initial = receiver.Decode(iq(1:frame), 0);
final = receiver.DecodeFinal(iq(frame+1:end), frame / receiver.SampleRate);
assert(isempty(initial));
assert(numel(final) == 2 && isequal(final(1).RawBits, strong) && isequal(final(2).RawBits, weak));
assert(all(abs([final.Time]*receiver.SampleRate - [first second]) < 0.6));
stats = receiver.Statistics();
assert(stats.Recovered == 1);

% Exercise the file runner too. Both replies depend on flushing the final
% block, including when the recording ends exactly on a frame boundary.
folder = tempname;
mkdir(folder);
cleanup = onCleanup(@() rmdir(folder, 's'));
base = fullfile(folder, 'overlap');
fid = fopen([base '.sigmf-meta'], 'w');
fprintf(fid, '{"global":{"core:sample_rate":2400000,"core:datatype":"cf32_le"}}');
fclose(fid);
for n = [numel(iq), 2*frame]
    samples = iq;
    samples(end+1:n,1) = 0;
    fid = fopen([base '.sigmf-data'], 'wb', 'ieee-le');
    fwrite(fid, [real(samples).'; imag(samples).'], 'single');
    fclose(fid);
    assert(decodeSigmf([base '.sigmf-meta'], [base '.beast'], collisionStudyReceiver()) == 2);
end

% A clean bypass behaves exactly like the primary profile.
passthrough = collisionStudyReceiver(Cancel=false);
assert(isempty(passthrough.Decode(iq(1:frame), 0)));
expected = passthrough.Decode([iq(frame+1:end); zeros(frame-400,1,'single')], frame / receiver.SampleRate);
assert(numel(expected) == 1 && isequal(expected, final(1)));

dc = collisionStudyReceiver(Cancel=false, DCThreshold=0.20);
dc.DecodeFinal(iq(1:frame), 0);
stats = dc.Statistics();
assert(stats.DcBlocks == 0);
dc.DecodeFinal(iq(1:frame) + .12-.09i, 0);
stats = dc.Statistics();
assert(stats.DcBlocks == 1);
end

function bits = hexBits(payload)
bits = reshape(dec2bin(sscanf(payload, '%2x'), 8).' == '1', [], 1);
end
