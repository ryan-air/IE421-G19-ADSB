function stats = generateAdsbFleetSigmf(base, options)
%GENERATEADSBFLEETSIGMF Write synthetic 1090ES complex baseband and SigMF truth.
% See WAVEFORM_GENERATOR.md for the fleet, oscillator, and channel conventions.
arguments
    base (1,1) string
    options.Duration (1,1) double {mustBePositive,mustBeFinite} = 2
    options.SampleRate (1,1) double {mustBeGreaterThanOrEqual(options.SampleRate,2e6),mustBeFinite} = 2.4e6
    options.Seed (1,1) double {mustBeInteger,mustBeInRange(options.Seed,0,4294967295)} = 421
    options.AircraftCount (1,1) double {mustBeInteger,mustBeInRange(options.AircraftCount,1,1048576)} = 20
    options.Aircraft (:,:) double {mustBeReal,mustBeFinite} = []
    options.CaptureProfile (1,1) string = ""
    options.ApplyProfileToAircraft (1,1) logical = false
    options.CaptureReceiver (1,1) string {mustBeMember(options.CaptureReceiver,["rx1","rx2"])} = "rx2"
    options.Schedule (:,:) double {mustBeReal,mustBeFinite} = []
    options.ScheduledPayloads (:,1) string = strings(0,1)
    options.TxJitterSdHz (1,1) double {mustBeNonnegative,mustBeFinite} = 0
    options.TrajectoryFcn = []
    options.Origin (1,3) double {mustBeReal,mustBeFinite} = [40.04 -88.28 230]
    options.ReceiverHeightM (1,1) double {mustBeNonnegative,mustBeFinite} = 10
    options.Reflectors (:,5) double {mustBeReal,mustBeFinite} = zeros(0,5)
    options.GroundReflection (1,1) double {mustBeReal,mustBeInRange(options.GroundReflection,-1,1)} = 0
    options.Propagation (1,1) string {mustBeMember(options.Propagation,["regional","earth"])} = "regional"
    options.Terrain struct = struct([])
    options.KFactor (1,1) double {mustBePositive,mustBeFinite} = 4/3
    options.DiffractionDbPerKm (1,1) double {mustBeNonnegative,mustBeFinite} = 1
    options.TxAntenna (1,1) string {mustBeMember(options.TxAntenna,["omni","bottom","top"])} = "omni"
    options.TxShadowDb (1,1) double {mustBeNonnegative,mustBeFinite} = 15
    options.CableLossDb (1,1) double {mustBeNonnegative,mustBeFinite} = 1
    options.ClockPpm (1,1) double {mustBeInRange(options.ClockPpm,-1000,1000)} = 0
    options.Doppler (1,1) logical = true
    options.GroundDoppler (1,1) logical = true
    options.DcOffset (1,2) double {mustBeReal,mustBeFinite} = [0 0]
    options.IqGainError (1,1) double {mustBeReal,mustBeFinite} = 0
    options.IqPhaseDeg (1,1) double {mustBeReal,mustBeFinite} = 0
    options.RxLOHz (1,1) double {mustBeReal,mustBeFinite} = 0
    options.RxLODriftHzPerSec (1,1) double {mustBeReal,mustBeFinite} = 0
    options.NoisePowerDbm (1,1) double {mustBeReal} = NaN
    options.FullScaleDbm (1,1) double {mustBeReal,mustBeFinite} = -45
    options.Tail (1,1) double {mustBeNonnegative,mustBeFinite} = 0.01
    options.Format (1,1) string {mustBeMember(options.Format,["cf32_le","cu8","ci8","ci16_le"])} = "cf32_le"
    options.ChunkSamples (1,1) double {mustBePositive,mustBeInteger} = 262144
    options.Receivers struct = struct([])
    options.Source (1,1) struct = struct()
end

assert(~ismissing(base) && strlength(base) > 0, 'adsb:OutputPath', 'Specify an output prefix.');
assert(abs(options.Origin(1)) < 89 && abs(options.Origin(2)) <= 180, ...
    'adsb:Origin', 'Use a regional origin below 89 degrees latitude and longitude in [-180,180].');
assert(isempty(options.TrajectoryFcn) || isa(options.TrajectoryFcn,'function_handle'), ...
    'adsb:Trajectory', 'TrajectoryFcn must be a function handle.');
assert(options.NoisePowerDbm ~= Inf && all(options.Reflectors(:,4) >= 0), ...
    'adsb:Power', 'Use finite noise power, -Inf, or automatic noise, and nonnegative reflector losses.');

model = struct('lightSpeed',299792458, 'carrier',1090e6, 'chip',0.5e-6, ...
    'duration',120e-6, 'rise',80e-9, 'fall',120e-9, 'aperturePoints',8);
assert(options.Propagation=="earth" || (isempty(options.Terrain) && options.TxAntenna=="omni"), ...
    'adsb:Propagation','Terrain and mounted antennas require Propagation="earth".');
model.clockRatio = 1+options.ClockPpm*1e-6;
model.sampleHz = options.SampleRate*model.clockRatio;
sampleCount = max(1, ceil((options.Duration + options.Tail)*model.sampleHz));
assert(isfinite(sampleCount) && sampleCount <= flintmax, 'adsb:SampleCount', 'Capture is too long.');
stream = RandStream('mt19937ar', 'Seed', options.Seed);
aircraft = options.Aircraft;
if isempty(aircraft)
    aircraft = defaultFleet(stream, options.AircraftCount);
end
ids = aircraft(:,1);
assert(size(aircraft,2)==10 && all(ids > 0 & ids < 2^24 & ids==fix(ids)) ...
    && numel(unique(ids))==numel(ids) && (all(aircraft(:,4) >= 0) || ~isempty(options.ScheduledPayloads)), ...
    'adsb:Aircraft', 'Use ten aircraft columns, unique 24-bit addresses and nonnegative heights.');
paired = ~isempty(options.Receivers);
if paired
    receivers = pairOptions(options.Receivers, options);
    profileOptions = receivers(1);
else
    profileOptions = options;
end
[aircraft, noise, profileInfo] = applyCaptureProfile(aircraft, profileOptions, model);
[schedule,order] = planSchedule(stream, size(aircraft,1), options);
if ~isempty(options.ScheduledPayloads)
    assert(~isempty(options.Schedule) && numel(options.ScheduledPayloads)==size(schedule,1), ...
        'adsb:Schedule','Supply one DF17 payload per explicit schedule row.');
    options.ScheduledPayloads = options.ScheduledPayloads(order);
end
phases = rand(stream, size(aircraft,1), 1);
emissions = planEmissions(aircraft, schedule, phases, options);
if paired
    stats = writePair(base, aircraft, emissions, receivers, options.Source, sampleCount, model);
else
    options.NoisePowerDbm = noise;
    [events, annotations] = planEvents(emissions, options, model);
    sampleCount = captureLength(sampleCount, events, options);
    stats = describeRecording(aircraft, annotations, sampleCount);
    writeChannel(base, aircraft, events, annotations, stats, options, model, profileInfo);
end
end

function sampleCount = captureLength(sampleCount, events, options)
if ~isempty(events)
    sampleCount = max(sampleCount, max([events.last]) + 1 + ceil(options.Tail*options.SampleRate*(1+options.ClockPpm*1e-6)));
end
assert(isfinite(sampleCount) && sampleCount <= flintmax, 'adsb:SampleCount', 'Capture is too long.');
end

function stats = describeRecording(aircraft, annotations, sampleCount)
stats = struct('Aircraft', size(aircraft,1), 'Messages', numel(annotations), ...
    'Collided', nnz([annotations.adsb__collided]), 'Samples', sampleCount);
end

function writeChannel(base, aircraft, events, annotations, stats, options, model, profileInfo)
sigmfStats = struct('aircraft',stats.Aircraft, 'transmissions',stats.Messages, ...
    'rendered',stats.Messages, 'collided',stats.Collided, 'samples',stats.Samples);

globalInfo = struct('core__datatype',options.Format, 'core__sample_rate',options.SampleRate, ...
    'core__version','1.0.0', 'core__recorder','generateAdsbFleetSigmf', 'core__num_channels',1, ...
    'adsb__generator',struct('seed',options.Seed, 'duration_s',options.Duration, ...
    'tail_s',options.Tail, 'rise_s',model.rise, 'fall_s',model.fall, ...
    'aperture_points',model.aperturePoints), 'adsb__stats',sigmfStats);
globalInfo.core__extensions = {struct('name','adsb','version','0.1.0','optional',true)};
globalInfo.adsb__receiver = struct('origin_lla',options.Origin, ...
    'height_m',options.ReceiverHeightM, 'lo_offset_hz',options.RxLOHz, ...
    'lo_drift_hz_per_s',options.RxLODriftHzPerSec, 'noise_dbm',options.NoisePowerDbm, ...
    'full_scale_dbm',options.FullScaleDbm);
globalInfo.adsb__channel = struct('doppler',options.Doppler, ...
    'ground_reflection',options.GroundReflection, 'reflectors',options.Reflectors, ...
    'ground_doppler',options.GroundDoppler,'propagation',options.Propagation);
if options.Propagation=="earth"
    globalInfo.adsb__channel.k_factor = options.KFactor;
    globalInfo.adsb__channel.diffraction_db_per_km = options.DiffractionDbPerKm;
    globalInfo.adsb__channel.tx_antenna = options.TxAntenna;
    globalInfo.adsb__channel.tx_shadow_db = options.TxShadowDb;
    globalInfo.adsb__channel.rx_antenna = 'vertical dipole';
    globalInfo.adsb__channel.cable_loss_db = options.CableLossDb;
    globalInfo.adsb__stats.beyond_horizon = nnz([annotations.adsb__beyond_horizon_m]>0);
    if ~isempty(options.Terrain)
        globalInfo.adsb__terrain = struct('model','single-knife-edge','cell_size_deg',options.Terrain.step, ...
            'direct_covered',nnz([annotations.adsb__terrain_covered]), ...
            'direct_attenuated',nnz([annotations.adsb__terrain_loss_db]>0));
    end
end
if ~isempty(profileInfo)
    globalInfo.adsb__capture_profile = profileInfo;
end
if isfield(options,'Receiver')
    globalInfo.adsb__receiver = options.Receiver;
end
globalInfo.adsb__receiver.ppm = options.ClockPpm;
tx = cell(size(aircraft,1),1);
for k = 1:numel(tx)
    tx{k} = struct('icao',dec2hex(aircraft(k,1),6), 'position_enu_m',aircraft(k,2:4), ...
        'velocity_enu_mps',aircraft(k,5:7), 'power_dbm',aircraft(k,8), ...
        'offset_hz',aircraft(k,9), 'drift_hz_per_s',aircraft(k,10));
end
globalInfo.adsb__transmitters = tx;
meta = struct('global',globalInfo, 'captures',{{struct('core__sample_start',0, ...
    'core__frequency',model.carrier)}}, 'annotations',{num2cell(annotations)});
% MATLAB identifiers cannot contain colons. Restore namespace separators in JSON keys.
metaText = regexprep(jsonencode(meta), '"(core|adsb)__([a-z_]+)":', '"$1:$2":');
writeAdsbRecording(base, metaText, @(fid) writeFleetSamples(fid, stats.Samples, events, options, model));
end

function aircraft = defaultFleet(stream, n)
bearing = 360 * rand(stream,n,1);
range = 8000 + 72000 * rand(stream,n,1);
heading = 360 * rand(stream,n,1);
speed = 100 + 155 * rand(stream,n,1);
aircraft = [hex2dec('F00000') + (0:n-1).', range.*sind(bearing), range.*cosd(bearing), ...
    1500 + 10000*rand(stream,n,1), speed.*sind(heading), speed.*cosd(heading), ...
    5*randn(stream,n,1), 54 + 2*randn(stream,n,1), ...
    10000*randn(stream,n,1), 0.5*randn(stream,n,1)];
end

function [aircraft, noise, info] = applyCaptureProfile(aircraft,o,m)
noise = o.NoisePowerDbm;
info = [];
if strlength(o.CaptureProfile) == 0
    if isnan(noise)
        noise = -105;
    end
    return
end
profile = jsondecode(fileread(o.CaptureProfile));
assert(profile.version == 1 && profile.sample_rate_hz == o.SampleRate, ...
    'adsb:CaptureProfile', 'Use a version 1 capture profile at its measured sample rate.');
rx = profile.(o.CaptureReceiver);
if isnan(noise)
    noise = o.FullScaleDbm + rx.noise_dbfs;
end
usesFleetRf = isempty(o.Aircraft) || o.ApplyProfileToAircraft;
if usesFleetRf
    % Keep the default fleet's trajectories and message schedule reproducible
    % when comparing the same scene with and without the measured RF profile.
    rfSeed = double(bitxor(uint32(o.Seed),uint32(hex2dec('6AA44210'))));
    rf = RandStream('mt19937ar','Seed',rfSeed);
    n = size(aircraft,1);
    target = interp1(profile.quantile_probability,rx.level_dbfs,rand(rf,n,1),'linear');
    initial = aircraft(:,2:4);
    if ~isempty(o.TrajectoryFcn)
        for k = 1:n
            position = o.TrajectoryFcn(k,0);
            validateattributes(position, {'double'}, {'size',[1 3],'finite','real'});
            initial(k,:) = position;
        end
    end
    rxPosition = [0 0 o.ReceiverHeightM];
    if isfield(o,'Receiver')
        rxPosition = o.Receiver.position_enu_m;
    end
    range = vecnorm(initial-rxPosition,2,2);
    assert(all(range >= 1), 'adsb:Range', 'Each aircraft must start at least one meter from the receiver.');
    loss = 20*log10(4*pi*range*m.carrier/m.lightSpeed);
    gainDb = 0;
    if isfield(o,'Receiver')
        gainDb = o.Receiver.gain_db;
    end
    aircraft(:,8) = o.FullScaleDbm + target + loss - gainDb;
    fits = profile.carrier_offset_drift;
    aircraft(:,9:10) = fits(randi(rf,size(fits,1),n,1),:);
end
[~,name,ext] = fileparts(o.CaptureProfile);
info = struct('profile',name+ext,'receiver',o.CaptureReceiver, ...
    'carrier_source',profile.carrier_source,'uses_fleet_rf',usesFleetRf);
end

function [schedule,order] = planSchedule(stream, count, options)
if isequal(size(options.Schedule),[0 0])
    % Independently phase each aircraft's position and velocity streams.
    period = 0.5;
    cycles = 0:ceil(options.Duration / period);
    planes = repmat((1:count).', 2, 1);
    types = [11*ones(count,1); 19*ones(count,1)];
    times = period*(rand(stream,2*count,1) + cycles) ...
        + 0.1*(rand(stream,2*count,numel(cycles)) - 0.5);
    schedule = [times(:), repmat(planes,numel(cycles),1), repmat(types,numel(cycles),1)];
    schedule = schedule(schedule(:,1) >= 0 & schedule(:,1) < options.Duration,:);
else
    schedule = options.Schedule;
    assert(size(schedule,2)==3, 'adsb:Schedule', 'Use [seconds, aircraft row, type code].');
    t = schedule(:,1);
    index = schedule(:,2);
    assert(all(t >= 0 & t < options.Duration) && all(index >= 1 & index <= count & index==fix(index)) ...
        && all(ismember(schedule(:,3),[11 19])), 'adsb:Schedule', ...
        'Schedule rows must be within Duration and use an aircraft row and type code 11 or 19.');
end
[schedule,order] = sortrows(schedule,1);
end

function emissions = planEmissions(aircraft, schedule, phase, o)
emission = struct('time',0, 'aircraft',[], 'position',[], 'velocity',[], ...
    'lla',[], 'type',0, 'hex','', 'chips',[], 'phase',0);
emissions = repmat(emission, size(schedule,1), 1);
odd = false(size(aircraft,1),1);
jitter = zeros(size(schedule,1),1);
if o.TxJitterSdHz > 0
    seed = double(bitxor(uint32(o.Seed),uint32(hex2dec('8A980F21'))));
    rf = RandStream('mt19937ar','Seed',seed);
    jitter = o.TxJitterSdHz * randn(rf,size(jitter));
end
for k = 1:size(schedule,1)
    t = schedule(k,1);
    i = schedule(k,2);
    type = schedule(k,3);
    a = aircraft(i,:);
    velocity = a(5:7);
    p = a(2:4) + t*velocity;
    if ~isempty(o.TrajectoryFcn)
        [p, velocity] = o.TrajectoryFcn(i,t);
        validateattributes(p, {'double'}, {'size',[1 3],'finite','real'});
        validateattributes(velocity, {'double'}, {'size',[1 3],'finite','real'});
    end
    lla = localLla(o.Origin,p);
    if isempty(o.ScheduledPayloads)
        assert(p(3) >= 0, 'adsb:Height', 'Aircraft height below the ground plane at transmission.');
        [bits, hex] = syntheticDf17(a(1),type,lla,velocity,odd(i));
        if type == 11
            odd(i) = ~odd(i);
        end
    else
        hex = upper(char(o.ScheduledPayloads(k)));
        assert(~isempty(regexp(hex,'^8[89A-F][0-9A-F]{26}$','once')) && hex2dec(hex(3:8))==a(1), ...
            'adsb:Schedule','Scheduled DF17 must match its aircraft address.');
        bits = reshape(dec2bin(sscanf(hex,'%2x'),8).'=='1',1,[]);
        assert(isequal(bits(89:end),df17Parity(bits(1:88))), ...
            'adsb:Schedule','Scheduled DF17 must have a valid CRC.');
        type = floor(hex2dec(hex(9:10))/8);
    end
    a(9) = a(9) + jitter(k);
    chips = false(240,1);
    chips([1 3 8 10 17 + 2*(0:111) + double(~bits)]) = true;
    emissions(k) = struct('time',t, 'aircraft',a, 'position',p, 'velocity',velocity, ...
        'lla',lla, 'type',type, 'hex',hex, 'chips',[false; chips; false], 'phase',phase(i));
end
end

function [events, annotations] = planEvents(emissions, o, m)
event = struct('first',0, 'last',0, 'chips',[], 'paths',[]);
annotation = struct('core__sample_start',0, 'core__sample_count',0, 'core__label','DF17', ...
    'adsb__hex','', 'adsb__icao','', 'adsb__type_code',0, 'adsb__tx_ns',0, ...
    'adsb__arrival_s',0, 'adsb__sample_pos',0, 'adsb__snr_db',0, 'adsb__power_dbm',0, ...
    'adsb__range_m',0, 'adsb__range_rate_mps',0, 'adsb__tx_offset_hz',0, ...
    'adsb__doppler_hz',0, 'adsb__observed_hz',0, 'adsb__paths',0, 'adsb__path_details',[], ...
    'adsb__collided',false, 'adsb__interferer_db',NaN, 'adsb__lat',0, 'adsb__lon',0, 'adsb__alt_ft',0);
paired = isfield(o,'Receiver');
rx = [0 0 o.ReceiverHeightM];
if paired
    rx = o.Receiver.position_enu_m;
    annotation.adsb__event_id = 0;
    annotation.adsb__overlaps = {};
end
if o.Propagation=="earth"
    annotation.adsb__terrain_loss_db = 0;
    annotation.adsb__terrain_covered = false;
    annotation.adsb__beyond_horizon_m = 0;
    m.receiverLla = localLla(o.Origin,rx);
    m.reflectorLla = zeros(size(o.Reflectors,1),3);
    for k = 1:size(o.Reflectors,1)
        m.reflectorLla(k,:) = localLla(o.Origin,o.Reflectors(k,1:3));
    end
end
events = repmat(event, size(emissions));
annotations = repmat(annotation, size(emissions));
for k = 1:numel(emissions)
    e = emissions(k);
    t = e.time;
    a = e.aircraft;
    p = e.position;
    lla = e.lla;
    assert(norm(p-rx) >= 1, 'adsb:Range', 'Aircraft must be at least one meter from the receiver.');
    paths = propagationPaths(e,rx,o,m);
    direct = paths(1);
    event.first = min([paths.first]);
    event.last = max([paths.last]);
    event.chips = e.chips;
    event.paths = paths;
    events(k) = event;

    annotation.core__sample_start = event.first;
    annotation.core__sample_count = event.last - event.first + 1;
    annotation.adsb__hex = e.hex;
    annotation.adsb__icao = dec2hex(a(1),6);
    annotation.adsb__type_code = e.type;
    annotation.adsb__tx_ns = round(t*1e9);
    annotation.adsb__arrival_s = direct.arrival_s;
    annotation.adsb__sample_pos = direct.arrival_s * m.sampleHz;
    annotation.adsb__snr_db = direct.power_dbm - o.NoisePowerDbm;
    if o.NoisePowerDbm == -Inf
        % Use a finite high-SNR value for the existing scorer's top band.
        annotation.adsb__snr_db = 98;
    end
    annotation.adsb__power_dbm = direct.power_dbm;
    annotation.adsb__range_m = direct.range_m;
    annotation.adsb__range_rate_mps = direct.range_rate_mps;
    annotation.adsb__tx_offset_hz = a(9) + a(10)*t;
    annotation.adsb__doppler_hz = direct.doppler_hz;
    annotation.adsb__observed_hz = direct.offset_hz/m.clockRatio;
    if o.Propagation=="earth"
        annotation.adsb__terrain_loss_db = direct.terrain_loss_db;
        annotation.adsb__terrain_covered = direct.terrain_covered;
        annotation.adsb__beyond_horizon_m = direct.beyond_horizon_m;
    end
    annotation.adsb__paths = numel(paths);
    if paired
        annotation.adsb__event_id = k;
        annotation.adsb__path_details = num2cell(rmfield(paths, {'first','last'}));
    else
        annotation.adsb__path_details = num2cell(rmfield(paths, {'first','last','amplitude','phase_cycles'}));
    end
    annotation.adsb__lat = lla(1);
    annotation.adsb__lon = lla(2);
    annotation.adsb__alt_ft = lla(3) / 0.3048;
    annotations(k) = annotation;
end

[~, order] = sort([events.first]);
events = events(order);
annotations = annotations(order);
for i = 1:numel(events)
    for j = i+1:numel(events)
        if events(j).first > events(i).last
            break
        end
        a = events(i).paths;
        b = events(j).paths;
        overlap = [a.first].' <= [b.last] & [a.last].' >= [b.first];
        if any(overlap(:))
            annotations(i).adsb__collided = true;
            annotations(j).adsb__collided = true;
            ratio = [b.power_dbm] - [a.power_dbm].';
            pairRatios = ratio(overlap);
            annotations(i).adsb__interferer_db = max([annotations(i).adsb__interferer_db; pairRatios(:)],[],'omitnan');
            annotations(j).adsb__interferer_db = max([annotations(j).adsb__interferer_db; -pairRatios(:)],[],'omitnan');
            if paired
                onset = b(1).arrival_s - a(1).arrival_s;
                record = struct('event_id',annotations(j).adsb__event_id, 'direct_onset_delta_s',onset, ...
                    'interferer_db',max(pairRatios(:)));
                annotations(i).adsb__overlaps{end+1} = record;
                record.event_id = annotations(i).adsb__event_id;
                record.direct_onset_delta_s = -onset;
                record.interferer_db = max(-pairRatios(:));
                annotations(j).adsb__overlaps{end+1} = record;
            end
        end
    end
end
end

function lla = localLla(origin,p)
% Regional tangent plane for paths, spherical destination for CPR coordinates.
distance = hypot(p(1),p(2)) / 6371008.8;
theta = atan2(p(1),p(2));
lat0 = deg2rad(origin(1));
latitude = asin(sin(lat0)*cos(distance) + cos(lat0)*sin(distance)*cos(theta));
dlon = atan2(sin(theta)*sin(distance)*cos(lat0), cos(distance)-sin(lat0)*sin(latitude));
lla = [rad2deg(latitude), mod(origin(2)+rad2deg(dlon)+180,360)-180, origin(3)+p(3)];
end

function [pathRange,rate,loss,phaseShift,kind] = regionalPaths(p,v,rx,o)
delta = p-rx;
distance = norm(delta);
ground = o.GroundReflection ~= 0 && p(3) >= 0;
fixedCount = size(o.Reflectors,1);
pathRange = zeros(1,1+ground+fixedCount);
rate = pathRange;
loss = pathRange;
phaseShift = pathRange;
kind = [{'direct'}, repmat({'ground'},1,ground), repmat({'fixed'},1,fixedCount)];
pathRange(1) = distance;
rate(1) = dot(delta,v)/distance;
if ground
    delta = p - [rx(1:2) -rx(3)];
    reflected = norm(delta);
    pathRange(2) = reflected;
    rate(2) = rate(1);
    if o.GroundDoppler
        rate(2) = dot(delta,v)/reflected;
    end
    loss(2) = -20*log10(abs(o.GroundReflection));
    phaseShift(2) = 0.5 * (o.GroundReflection < 0);
end
for k = 1:fixedCount
    r = o.Reflectors(k,:);
    delta = p-r(1:3);
    leg = norm(delta);
    toReceiver = norm(rx-r(1:3));
    assert(leg >= 1 && toReceiver >= 1, 'adsb:Reflector', ...
        'Scatterers must be at least one meter from the transmitter and receiver.');
    index = 1+ground+k;
    pathRange(index) = leg + toReceiver;
    rate(index) = dot(delta,v)/leg;
    loss(index) = r(4);
    phaseShift(index) = r(5)/360;
end
end

function paths = propagationPaths(e,rx,o,m)
a = e.aircraft;
t = e.time;
phase = e.phase;
if o.Propagation=="earth"
    lambda = m.lightSpeed/(m.carrier+a(9)+a(10)*t);
    rays = adsbEarthPaths(e.lla,e.velocity,m.receiverLla,m.reflectorLla,o,lambda);
    pathRange = [rays.range_m];
    rate = [rays.range_rate_mps];
    loss = [rays.loss_db];
    phaseShift = [rays.phase];
    kind = {rays.kind};
else
    lambda = m.lightSpeed/m.carrier;
    [pathRange,rate,loss,phaseShift,kind] = regionalPaths(e.position,e.velocity,rx,o);
end
distance = pathRange(1);
delay = 0;
gainDb = 0;
phaseCycles = 0;
if isfield(o,'Receiver')
    delay = o.Receiver.group_delay_s;
    gainDb = o.Receiver.gain_db;
    phaseCycles = o.Receiver.phase_deg/360;
end
for k = 1:numel(pathRange)
    antennaArrival = t + pathRange(k)/m.lightSpeed;
    arrival = antennaArrival + delay;
    doppler = -double(o.Doppler) * rate(k)/lambda;
    power = a(8) - 20*log10(4*pi*pathRange(k)/lambda) - loss(k) + gainDb;
    baseband = a(9) + a(10)*t + doppler - (o.RxLOHz + o.RxLODriftHzPerSec*antennaArrival);
    cycles = phase + (a(9)+0.5*a(10)*t)*t ...
        - (o.RxLOHz+0.5*o.RxLODriftHzPerSec*antennaArrival)*antennaArrival ...
        - pathRange(k)*m.carrier/m.lightSpeed + phaseShift(k) + phaseCycles;
    % Store inclusive sample bounds including the pulse edges and ADC aperture.
    first = max(0,ceil((arrival-m.rise/2)*m.sampleHz-0.5));
    last = floor((arrival+m.duration+m.fall/2)*m.sampleHz+0.5);
    path = struct('kind',kind{k}, 'arrival_s',arrival, ...
        'excess_delay_s',(pathRange(k)-distance)/m.lightSpeed, 'range_m',pathRange(k), ...
        'range_rate_mps',rate(k), 'power_dbm',power, 'doppler_hz',doppler, 'offset_hz',baseband, ...
        'drift_hz_per_s',a(10)-o.RxLODriftHzPerSec, ...
        'first',first, 'last',last, 'amplitude',10^((power-o.FullScaleDbm)/20), ...
        'phase_cycles',mod(cycles,1));
    if o.Propagation=="earth"
        path.terrain_loss_db = rays(k).terrain_loss_db;
        path.terrain_covered = rays(k).terrain_covered;
        path.beyond_horizon_m = rays(k).beyond_horizon_m;
        path.horizon_loss_db = rays(k).horizon_loss_db;
        path.tx_gain_db = rays(k).tx_gain_db;
        path.rx_gain_db = rays(k).rx_gain_db;
    end
    if isfield(o,'Receiver')
        path.antenna_arrival_s = antennaArrival;
    end
    paths(k) = path; %#ok<AGROW>
end
end

function writeFleetSamples(fid, count, events, o, m)
noiseSeed = double(bitxor(uint32(o.Seed),uint32(hex2dec('B1334210'))));
if isfield(o,'Receiver') && o.Receiver.channel == 2
    noiseSeed = double(bitxor(uint32(noiseSeed),uint32(hex2dec('4E8A0D72'))));
end
noise = RandStream('mt19937ar', 'Seed', noiseSeed);
sigma = 10^((o.NoisePowerDbm-o.FullScaleDbm)/20) / sqrt(2);
allStarts = [events.first];
allEnds = [events.last];
for first = 0:o.ChunkSamples:count-1
    last = min(count-1, first+o.ChunkSamples-1);
    n = last-first+1;
    iq = complex(zeros(1,n));
    if sigma > 0
        white = randn(noise,2,n);
        iq = complex(white(1,:),white(2,:)) * sigma;
    end
    for k = reshape(find(allStarts <= last & allEnds >= first),1,[])
        for path = events(k).paths
            indexes = max(first,path.first):min(last,path.last);
            if ~isempty(indexes)
                elapsed = indexes/m.sampleHz - path.arrival_s;
                waveform = renderPath(elapsed, events(k).chips, path, m);
                slots = indexes-first+1;
                iq(slots) = iq(slots) + waveform;
            end
        end
    end
    inPhase = real(iq);
    quadrature = imag(iq);
    if o.IqGainError ~= 0 || o.IqPhaseDeg ~= 0
        quadrature = (1 + o.IqGainError) * ...
            (quadrature*cosd(o.IqPhaseDeg) + inPhase*sind(o.IqPhaseDeg));
    end
    words = [inPhase; quadrature] + o.DcOffset(:);
    assert(all(isfinite(words),'all'), 'adsb:Amplitude', 'The resulting IQ is nonfinite.');
    switch o.Format
        case "cu8"
            written = fwrite(fid,uint8(round(127.5*(1 + max(-1,min(1,words))))),'uint8');
        case "ci8"
            written = fwrite(fid,int8(floor(words*127 + 0.5)),'int8');
        case "ci16_le"
            written = fwrite(fid,int16(floor(words*32767 + 0.5)),'int16');
        case "cf32_le"
            words = single(words);
            assert(all(isfinite(words),'all'), 'adsb:Amplitude','The resulting IQ exceeds the finite cf32 range.');
            written = fwrite(fid,words,'single');
    end
    assert(written == 2*n, 'adsb:OutputWrite', 'Incomplete IQ write.');
end
end

function channels = pairOptions(receivers, o)
assert(numel(receivers)==2 && isfield(receivers,'PositionENU'), ...
    'adsb:Receivers','Specify two receivers with PositionENU rows.');
defaults = struct('DelayS',0,'GainDb',0,'PhaseDeg',0,'LOHz',o.RxLOHz, ...
    'LODriftHzPerSec',o.RxLODriftHzPerSec,'NoisePowerDbm',o.NoisePowerDbm);
allowed = [{'PositionENU'}; fieldnames(defaults)];
assert(all(ismember(fieldnames(receivers),allowed)), 'adsb:Receivers', 'Unknown receiver setting.');
channels = cell(1,2);
for k = 1:2
    r = defaults;
    for name = fieldnames(receivers).'
        if ~isempty(receivers(k).(name{1}))
            r.(name{1}) = receivers(k).(name{1});
        end
    end
    validateattributes(r.PositionENU, {'double'}, {'size',[1 3],'real','finite'});
    validateattributes([r.DelayS r.GainDb r.PhaseDeg r.LOHz r.LODriftHzPerSec], ...
        {'double'}, {'size',[1 5],'real','finite'});
    validateattributes(r.NoisePowerDbm, {'double'}, {'scalar','real'});
    assert(r.DelayS >= 0 && r.PositionENU(3) >= 0 && r.NoisePowerDbm ~= Inf, ...
        'adsb:Receivers','Use nonnegative delay and height and valid noise power.');
    channel = o;
    channel.ReceiverHeightM = r.PositionENU(3);
    channel.RxLOHz = r.LOHz;
    channel.RxLODriftHzPerSec = r.LODriftHzPerSec;
    channel.NoisePowerDbm = r.NoisePowerDbm;
    channel.CaptureReceiver = "rx" + k;
    channel.Receiver = struct('channel',k, 'origin_lla',o.Origin, ...
        'position_enu_m',r.PositionENU, 'height_m',r.PositionENU(3), ...
        'group_delay_s',r.DelayS, 'gain_db',r.GainDb, 'phase_deg',r.PhaseDeg, ...
        'lo_offset_hz',r.LOHz,'lo_drift_hz_per_s',r.LODriftHzPerSec, ...
        'full_scale_dbm',o.FullScaleDbm);
    channels{k} = channel;
end
channels = [channels{:}];
end

function stats = writePair(base, aircraft, emissions, receivers, source, sampleCount, m)
[parent, stem, ext] = fileparts(base);
if strlength(parent)==0
    parent = ".";
end
assert(isfolder(parent) && strlength(stem+ext)>0, 'adsb:OutputPath', ...
    'Specify a new destination directory with an existing parent.');
assert(~isfolder(base) && ~isfile(base), 'adsb:OutputExists', 'Paired output already exists.');
reservation = base + ".sigmf-writing";
[ok,msg] = mkdir(reservation);
assert(ok && isempty(msg), 'adsb:OutputBusy','Cannot reserve the output directory: %s',msg);
cleanup = onCleanup(@() rmdir(reservation,'s'));
staging = fullfile(reservation,'pair');
mkdir(staging);
outputs = cell(1,2);
for k = 1:2
    o = receivers(k);
    % Use the already planned shared RF parameters while selecting per-channel noise.
    profileOptions = o;
    profileOptions.Aircraft = aircraft;
    profileOptions.ApplyProfileToAircraft = false;
    [~, o.NoisePowerDbm, profileInfo] = applyCaptureProfile(aircraft,profileOptions,m);
    if ~isempty(profileInfo)
        profileInfo.uses_fleet_rf = isempty(o.Aircraft) || o.ApplyProfileToAircraft;
        profileInfo.fleet_reference_receiver = "rx1";
    end
    o.Receiver.noise_dbm = o.NoisePowerDbm;
    [events, annotations] = planEvents(emissions, o, m);
    sampleCount = captureLength(sampleCount, events, o);
    outputs{k} = struct('events',events,'annotations',annotations,'options',o,'profile',profileInfo);
end
files = cell(1,2);
stats = cell(1,2);
for k = 1:2
    channel = outputs{k};
    stats{k} = describeRecording(aircraft, channel.annotations, sampleCount);
    name = "rx" + k;
    writeChannel(fullfile(staging,name), aircraft, channel.events, channel.annotations, ...
        stats{k}, channel.options, m, channel.profile);
    files{k} = struct('data',name+".sigmf-data",'metadata',name+".sigmf-meta", ...
        'receiver',channel.options.Receiver,'stats',stats{k});
end
manifest = struct('version',1,'seed',receivers(1).Seed,'origin_lla',receivers(1).Origin, ...
    'sample_rate_hz',receivers(1).SampleRate,'samples',sampleCount,'source',source, ...
    'recordings',{files});
if ~isempty(outputs{1}.profile)
    manifest.capture_profile = outputs{1}.profile;
end
text = jsonencode(manifest,'PrettyPrint',true);
[fid,msg] = fopen(fullfile(staging,'manifest.json'),'w','n','UTF-8');
assert(fid >= 0, 'adsb:OutputOpen','%s',msg);
closeManifest = onCleanup(@() fclose(fid));
encoded = unicode2native([text newline],'UTF-8');
assert(fwrite(fid,encoded,'uint8') == numel(encoded), 'adsb:OutputWrite','Incomplete pair manifest.');
clear closeManifest
assert(~isfolder(base) && ~isfile(base), 'adsb:OutputExists', 'Paired output already exists.');
[ok,msg] = movefile(staging,base);
assert(ok, 'adsb:OutputMove','%s',msg);
stats = [stats{:}];
clear cleanup
end

function iq = renderPath(elapsed,chips,path,m)
% Adjacent half-chips can both contribute near their pulse edges.
aperture = ((0:m.aperturePoints-1).' + 0.5)/m.aperturePoints - 0.5;
t = elapsed + aperture/m.sampleHz;
chip = floor(t/m.chip);
envelope = zeros(size(t));
for neighbor = -1:1
    pulse = chip+neighbor;
    x = t-pulse*m.chip;
    rise = x/m.rise+0.5;
    fall = (m.chip-x)/m.fall+0.5;
    % Adjacent active chips form a continuous 1 us pulse.
    before = chips(max(1,min(242,pulse+1)));
    after = chips(max(1,min(242,pulse+3)));
    rise(before) = x(before) >= 0;
    fall(after) = x(after) < m.chip;
    height = max(0,min(1,min(rise,fall)));
    envelope = envelope + height.*chips(max(1,min(242,pulse+2)));
end
% Freeze path range rate over one burst and integrate oscillator drift.
cycles = path.phase_cycles + (path.offset_hz + 0.5*path.drift_hz_per_s*t).*t;
iq = path.amplitude * mean(envelope.*exp(2i*pi*cycles),1);
end
