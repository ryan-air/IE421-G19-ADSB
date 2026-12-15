function testGenerateAdsbSigmf
%TESTGENERATEADSBSIGMF Exercise waveform timing, truth and seeded composition.
folder = tempname;
mkdir(folder);
cleanup = onCleanup(@() rmdir(folder, 's'));
message = struct('Hex',"8D40621D58C382D690C8AC2863A7",'ArrivalS',0,'Gain',1,'FrequencyHz',0);
rate = 12e6;
paths = generateAdsbSigmf(fullfile(folder,'aligned'), message, SampleRate=rate);
iq = readIq(paths.Data);
assert(numel(iq) == 1440);
assert(nnz(abs(iq) > 1e-6) == 696);  % Four preamble and 112 payload half-microsecond pulses.
assert(max(abs(abs(iq(abs(iq) > 1e-6))-1)) < 1e-6);
preamble = reshape(iq(1:96), 6, []);
assert(isequal(find(sum(real(preamble),1) > 3), [1 3 8 10]));
positive = sum(real(reshape(iq(97:end),6,[])),1) > 3;
bits = positive(1:2:end);
assert(all(xor(bits, positive(2:2:end))));
bytes = char(reshape(bits,8,[]).' + '0');
assert(strcmp(reshape(dec2hex(bin2dec(bytes),2).',1,[]), message.Hex));

% A rectangular pulse beginning a quarter-sample into a 2.4 MHz aperture
% covers 0.75 of that aperture and 0.45 of the next one.
rate = 2.4e6;
message.ArrivalS = 5.25/rate;
paths = generateAdsbSigmf(fullfile(folder,'fractional'), message, SampleRate=rate);
iq = readIq(paths.Data);
assert(max(abs(iq(6:7)-[0.75;0.45])) < 1e-6);
meta = jsondecode(fileread(paths.Metadata));
assert(meta.annotations.core_sample_start == 5);
assert(abs(meta.annotations.adsb_sample_pos-5.25) < 1e-12);
assert(strcmp(meta.annotations.adsb_hex, message.Hex));
assert(~meta.annotations.adsb_collided);

message.FrequencyHz = 90e3;
message.Gain = 0.4 + 0.3i;
paths = generateAdsbSigmf(fullfile(folder,'tone'), message, SampleRate=rate);
tone = readIq(paths.Data);
omega = 2*pi*message.FrequencyHz/rate;
expected = message.Gain * (exp(1i*omega*0.75)-1)/(1i*omega);
assert(abs(tone(6)-expected) < 1e-6);

message.EchoDelayS = 7/rate;
message.EchoGain = -0.3i;
paths = generateAdsbSigmf(fullfile(folder,'echo'), message, SampleRate=rate);
withEcho = readIq(paths.Data);
expected = [tone; zeros(7,1)] + [zeros(7,1);message.EchoGain*tone];
assert(max(abs(withEcho-expected)) < 1e-6);
meta = jsondecode(fileread(paths.Metadata));
assert(~meta.annotations.adsb_collided);
assert(meta.annotations.adsb_paths == 2);

% This frame overlaps only the first frame's echo and has the same payload.
other = message;
other.ArrivalS = message.ArrivalS + 120e-6 + 2/rate;
other.EchoDelayS = [];
other.EchoGain = [];
paths = generateAdsbSigmf(fullfile(folder,'overlap'), [other;message], SampleRate=rate);
meta = jsondecode(fileread(paths.Metadata));
assert(all([meta.annotations.adsb_collided]));
assert(meta.annotations(1).adsb_sample_pos < meta.annotations(2).adsb_sample_pos);

fleet = exampleAdsbFleet(Aircraft=4, Seed=9);
assert(numel(fleet) == 8);
assert(numel(unique([fleet.Hex])) == 4);
assert(any([fleet.Hex] == "8DA000012034150CC30C31C7862A"));
assert(all([fleet.ArrivalS] > [fleet.TxS]));
a = generateAdsbSigmf(fullfile(folder,'seedA'), fleet, NoiseRms=0.002, Seed=10);
b = generateAdsbSigmf(fullfile(folder,'seedB'), fleet, NoiseRms=0.002, Seed=10);
assert(isequal(readIq(a.Data), readIq(b.Data)));
assert(strcmp(fileread(a.Metadata), fileread(b.Metadata)));

empty = repmat(message, 0, 1);
paths = generateAdsbSigmf(fullfile(folder,'noise'), empty, DurationS=0.1, NoiseRms=0.02);
noise = readIq(paths.Data);
assert(abs(sqrt(mean(abs(noise).^2))/0.02 - 1) < 0.01);
meta = jsondecode(fileread(paths.Metadata));
assert(isempty(meta.annotations));
assert(meta.global.adsb_stats.samples == numel(noise));

try
    generateAdsbSigmf(fullfile(folder,'aligned'), message);
    error('adsb:TestExpectedError', 'An existing output should be rejected.');
catch exception
    assert(strcmp(exception.identifier, 'adsb:OutputExists'));
end
fprintf('MATLAB ADS-B generator tests passed.\n');
end

function iq = readIq(path)
fid = fopen(path, 'r', 'ieee-le');
assert(fid ~= -1);
cleanup = onCleanup(@() fclose(fid));
components = fread(fid, [2 inf], '*single');
iq = complex(components(1,:), components(2,:)).';
end
