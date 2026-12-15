function paths = generateAdsbSigmf(base, messages, options)
%GENERATEADSBSIGMF Render a schedule of DF17 arrivals into a SigMF recording.
% Messages have Hex (28 digits), ArrivalS, Gain (complex amplitude at arrival),
% and FrequencyHz (baseband carrier offset). Optional paired EchoDelayS and
% EchoGain vectors describe excess delays and complex gains relative to Gain.
% DurationS is an optional minimum length. NoiseRms is complex AWGN RMS.

arguments
    base (1,1) string
    messages (:,1) struct
    options.SampleRate (1,1) double {mustBeReal, mustBeFinite, mustBePositive} = 2.4e6
    options.DurationS (1,1) double {mustBeReal, mustBeFinite, mustBeNonnegative} = 0
    options.NoiseRms (1,1) double {mustBeReal, mustBeFinite, mustBeNonnegative} = 0
    options.Seed (1,1) double {mustBeInteger, mustBeInRange(options.Seed, 0, 4294967295)} = 421
end
if ismissing(base) || strlength(base) == 0
    error('adsb:OutputPath', 'Provide an output base path.');
end
paths = struct('Data', base + ".sigmf-data", 'Metadata', base + ".sigmf-meta");
if any(isfile([paths.Data, paths.Metadata]) | isfolder([paths.Data, paths.Metadata]))
    error('adsb:OutputExists', 'Choose a new SigMF output base path.');
end

rate = options.SampleRate;
packetS = 120e-6;
pulseS = 0.5e-6;
annotations = cell(numel(messages), 1);
pulses = cell(numel(messages), 1);
pathStarts = cell(numel(messages), 1);
pathGains = cell(numel(messages), 1);
owners = cell(numel(messages), 1);
recordingEnd = options.DurationS;
if ~isempty(messages)
    [~, order] = sort([messages.ArrivalS]);
    messages = messages(order);
end
hasEchoes = isfield(messages, 'EchoDelayS');
if hasEchoes ~= isfield(messages, 'EchoGain')
    error('adsb:Echo', 'EchoDelayS and EchoGain must be supplied together.');
end

for k = 1:numel(messages)
    message = messages(k);
    hex = upper(char(message.Hex));
    if ~isrow(hex) || isempty(regexp(hex, '^(8[89A-F])[0-9A-F]{26}$', 'once'))
        error('adsb:DF17', 'Message %d must contain 28 hexadecimal digits with DF17.', k);
    end
    validateattributes(message.ArrivalS, {'numeric'}, {'scalar','real','finite','nonnegative'});
    validateattributes(message.Gain, {'numeric'}, {'scalar','finite'});
    mustBeNonzero(message.Gain);
    validateattributes(message.FrequencyHz, {'numeric'}, {'scalar','real','finite'});
    if abs(message.FrequencyHz) >= rate/2
        error('adsb:Frequency', 'The carrier offset must be inside the sampled band.');
    end
    bits = reshape(dec2bin(hex2dec(hex(:)), 4).' == '1', 1, []);
    pulses{k} = [0, 1, 3.5, 4.5, 8 + (0:111) + 0.5 * ~bits] * 1e-6;
    if hasEchoes
        echoDelay = message.EchoDelayS(:);
        echoGain = message.EchoGain(:);
        if numel(echoDelay) ~= numel(echoGain)
            error('adsb:Echo', 'Each echo delay must have a corresponding gain.');
        end
        validateattributes(echoDelay, {'numeric'}, {'real','finite','positive'});
        validateattributes(echoGain, {'numeric'}, {'finite'});
        enabled = echoGain ~= 0;
        delays = [0; echoDelay(enabled)];
        gains = [message.Gain; message.Gain * echoGain(enabled)];
    else
        delays = 0;
        gains = message.Gain;
    end
    pathStarts{k} = message.ArrivalS + delays;
    pathGains{k} = gains;
    owners{k} = repmat(k, numel(delays), 1);
    recordingEnd = max(recordingEnd, max(pathStarts{k}) + packetS);

    pos = message.ArrivalS * rate;
    sampleStart = floor(pos);
    sampleCount = ceil((message.ArrivalS + packetS) * rate) - sampleStart;
    % A finite ceiling keeps noise-free frames usable by the numeric scorer.
    snr = 300;
    if options.NoiseRms > 0
        snr = min(snr, 20*(log10(abs(message.Gain)) - log10(options.NoiseRms)));
    end
    annotations{k} = containers.Map( ...
        {'core:sample_start','core:sample_count','core:label','adsb:hex','adsb:icao', ...
         'adsb:sample_pos','adsb:arrival_s','adsb:snr_db','adsb:observed_hz','adsb:paths'}, ...
        {sampleStart,sampleCount,'DF17',hex,hex(3:8),pos,message.ArrivalS,snr, ...
         message.FrequencyHz,numel(delays)});
    if isfield(message, 'TxS')
        validateattributes(message.TxS, {'numeric'}, {'scalar','real','finite','nonnegative','<=',message.ArrivalS});
        annotations{k}('adsb:tx_ns') = round(message.TxS * 1e9);
    end
end

sampleCount = ceil(recordingEnd * rate);
if sampleCount == 0
    error('adsb:Duration', 'Provide at least one message or a positive duration.');
end
collided = packetOverlaps(vertcat(pathStarts{:}), vertcat(owners{:}), packetS, numel(messages));
iq = complex(zeros(sampleCount, 1, 'single'));
if options.NoiseRms > 0
    stream = RandStream('mt19937ar', 'Seed', options.Seed);
    scale = single(options.NoiseRms / sqrt(2));
    iq = scale * complex(randn(stream, sampleCount, 1, 'single'), ...
                         randn(stream, sampleCount, 1, 'single'));
end
for k = 1:numel(messages)
    annotations{k}('adsb:collided') = collided(k);
    for path = 1:numel(pathStarts{k})
        pos = pathStarts{k}(path) * rate;
        first = floor(pos);
        last = min(sampleCount, ceil((pathStarts{k}(path) + packetS) * rate));
        tone = messages(k).FrequencyHz / rate;
        rendered = integratePulses(pos-first, pulses{k}*rate, pulseS*rate, tone, last-first);
        iq(first+1:last) = iq(first+1:last) + single(pathGains{k}(path) * rendered);
    end
end
if any(~isfinite(iq))
    error('adsb:Amplitude', 'The resulting recording exceeds the finite cf32 range.');
end

globalMeta = containers.Map( ...
    {'core:version','core:datatype','core:sample_rate','core:num_channels','core:recorder', ...
     'core:description','core:extensions','adsb:stats','adsb:generator'}, ...
    {'1.0.0','cf32_le',rate,1,'generateAdsbSigmf', ...
     'Synthetic MATLAB 1090 MHz baseband recording', ...
     {struct('name','adsb','version','0.1.0','optional',true)}, ...
     struct('samples',sampleCount,'rendered',numel(messages),'collided',nnz(collided)), ...
     struct('seed',options.Seed,'noise_rms',options.NoiseRms,'snr_ceiling_db',300)});
capture = containers.Map({'core:sample_start','core:frequency'}, {0,1090e6});
meta = struct('global',globalMeta,'captures',{{capture}},'annotations',{annotations});
encoded = jsonencode(meta, 'PrettyPrint', true);
paths = writeAdsbRecording(base, encoded, @(fid) writeIq(fid, iq));
end

function output = integratePulses(fraction, pulses, width, tone, count)
% Each recorded sample is the average over a one-sample-wide aperture.
% Integrate the rotating complex carrier over each pulse/aperture intersection.
starts = fraction + pulses;
stops = starts + width;
bins = floor(starts) + (0:ceil(width)).';
left = max(bins, starts);
right = min(bins+1, stops);
valid = right > left & bins < count;
span = right(valid) - left(valid);
if tone == 0
    values = span;
else
    angle = pi * tone * span;
    sincValue = ones(size(angle));
    nonzero = angle ~= 0;
    sincValue(nonzero) = sin(angle(nonzero)) ./ angle(nonzero);
    centre = (left(valid) + right(valid))/2 - fraction;
    values = span .* sincValue .* exp(2i*pi*tone*centre);
end
output = full(sparse(bins(valid)+1, ones(size(values)), values, count, 1));
end

function collided = packetOverlaps(starts, owner, duration, count)
% Mark overlapping packet windows from distinct messages, including echoes.
collided = false(count, 1);
[starts, order] = sort(starts);
owner = owner(order);
active = zeros(numel(starts), 1);
activeCount = 0;
for k = 1:numel(starts)
    prior = active(1:activeCount);
    prior = prior(starts(prior) + duration > starts(k));
    other = owner(prior);
    other = other(other ~= owner(k));
    if ~isempty(other)
        collided([owner(k); other(:)]) = true;
    end
    activeCount = numel(prior)+1;
    active(1:activeCount) = [prior; k];
end
end

function writeIq(fid, iq)
words = [real(iq).'; imag(iq).'];
assert(fwrite(fid, words, 'single') == numel(words), 'adsb:OutputWrite', 'Incomplete IQ write.');
end
