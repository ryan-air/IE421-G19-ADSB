function messages = exampleAdsbFleet(options)
%EXAMPLEADSBFLEET Make a seeded moving fleet for generateAdsbSigmf.
% The scene uses local Cartesian coordinates and free-space LOS into one
% receiver. Its DF17 payloads carry an aircraft ID and callsign.

arguments
    options.Aircraft (1,1) double {mustBeInteger, mustBeInRange(options.Aircraft,1,9999)} = 24
    options.DurationS (1,1) double {mustBePositive, mustBeFinite, mustBeReal} = 1
    options.RatePerAircraft (1,1) double {mustBePositive, mustBeFinite, mustBeReal} = 2
    options.Seed (1,1) double {mustBeInteger, mustBeInRange(options.Seed,0,4294967295)} = 421
end

stream = RandStream('mt19937ar', 'Seed', options.Seed);
c = 299792458;
carrier = 1090e6;
period = 1 / options.RatePerAircraft;
n = options.Aircraft;
bearing = 2*pi * rand(stream, n, 1);
distance = 8e3 + 37e3 * rand(stream, n, 1);
height = 1e3 + 9e3 * rand(stream, n, 1);
heading = 2*pi * rand(stream, n, 1);
speed = 100 + 170 * rand(stream, n, 1);
position = [distance .* cos(bearing), distance .* sin(bearing), height];
velocity = [speed .* cos(heading), speed .* sin(heading), zeros(n,1)];
offset = 7500 * randn(stream, n, 1);
drift = 40 * randn(stream, n, 1);
phase = 2*pi * rand(stream, n, 1);

template = struct('Hex',"",'TxS',0,'ArrivalS',0,'Gain',0,'FrequencyHz',0);
perAircraft = cell(n,1);
for k = 1:n
    phaseTime = period * rand(stream);
    times = phaseTime + (0:ceil(options.DurationS/period)-1)*period;
    times = times(times < options.DurationS);
    hex = identificationFrame(k);
    packets = repmat(template, numel(times), 1);
    for j = 1:numel(times)
        time = times(j);
        separation = position(k,:) + time * velocity(k,:);
        range = norm(separation);
        rangeRate = dot(separation, velocity(k,:)) / range;
        oscillatorHz = offset(k) + drift(k)*time;
        receivedPhase = phase(k) + 2*pi*(offset(k)*time + drift(k)*time^2/2 - carrier*range/c);
        % Normalize free-space voltage to 0.35 at a reference distance of 8 km.
        gain = (0.35 * 8000 / range) * exp(1i*receivedPhase);
        packets(j) = struct('Hex',hex,'TxS',time,'ArrivalS',time+range/c, ...
            'Gain',gain,'FrequencyHz',oscillatorHz-carrier*rangeRate/c);
    end
    perAircraft{k} = packets;
end
messages = vertcat(perAircraft{:});
end

function hex = identificationFrame(index)
% DF17, CA=5, synthetic address, TC4 identification, category zero.
% Callsign MATL followed by four digits in the six-bit ADS-B alphabet.
address = hex2dec('A00000') + index;
digits = double(sprintf('%04d', index));
codes = [13, 1, 20, 12, digits];
callsign = reshape(dec2bin(codes, 6).', 8, []).';
bytes = [hex2dec('8D'), floor(address/65536), mod(floor(address/256),256), ...
         mod(address,256), 32, bin2dec(callsign).'];
bits = reshape(dec2bin(bytes, 8).' == '1', 1, []);
crc = uint32(0);
poly = uint32(hex2dec('FFF409'));
for bit = bits
    feedback = xor(bitget(crc, 24), bit);
    crc = bitand(bitshift(crc, 1), uint32(hex2dec('FFFFFF')));
    if feedback
        crc = bitxor(crc, poly);
    end
end
parity = [bitshift(crc,-16), bitand(bitshift(crc,-8),255), bitand(crc,255)];
hex = string(reshape(dec2hex([bytes double(parity)], 2).', 1, []));
end
