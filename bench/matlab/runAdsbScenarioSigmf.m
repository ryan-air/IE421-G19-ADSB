function stats = runAdsbScenarioSigmf(settingsPath, output, profilePath)
%RUNADSBSCENARIOSIGMF Render the normalized workbench JSON into one SigMF pair.
arguments
    settingsPath (1,1) string
    output (1,1) string
    profilePath (1,1) string = ""
end
s = jsondecode(fileread(settingsPath));
assert(s.version==1, 'adsb:Scenario','Unsupported scenario JSON version.');
origin = [s.latitude s.longitude s.receiver_altitude];
if strcmp(s.mode,'seeded')
    aircraft = seededAircraft(s);
    schedule = [];
    payloads = strings(0,1);
    trajectory = [];
else
    [aircraft,schedule,payloads,trajectory] = scheduledAircraft(s,origin);
end
reflectors = zeros(numel(s.reflectors),5);
for k = 1:numel(s.reflectors)
    r = s.reflectors(k);
    reflectors(k,:) = [adsbLocalEnu(origin,[r.lat r.lon r.alt/0.3048]),r.loss,0];
end
formats = struct('cu8',"cu8",'cs8',"ci8",'cs16',"ci16_le",'cf32',"cf32_le");
profile = "";
receiver = "rx2";
if isfield(s,'capture_profile') && string(s.capture_profile) ~= "none"
    assert(isfile(profilePath),'adsb:CaptureProfile','Specify the local capture profile for this scenario.');
    profile = profilePath;
    receiver = string(s.capture_profile);
end
noise = -Inf;
if s.noise
    if strlength(profile) == 0
        noise = -174 + 10*log10(s.rate) + s.noise_figure;
    else
        noise = NaN;
    end
end
stats = generateAdsbFleetSigmf(output, Aircraft=aircraft, Schedule=schedule, ...
    ScheduledPayloads=payloads, TrajectoryFcn=trajectory, Origin=origin, ...
    Duration=s.duration, Seed=s.seed, Tail=s.tail, SampleRate=s.rate, ...
    Format=formats.(s.format), ReceiverHeightM=s.antenna_height, ...
    FullScaleDbm=s.full_scale, NoisePowerDbm=noise, GroundReflection=s.ground_reflection, ...
    CaptureProfile=profile, CaptureReceiver=receiver, ApplyProfileToAircraft=strcmp(s.mode,'seeded'), ...
    GroundDoppler=s.ground_doppler, Doppler=s.doppler, Reflectors=reflectors, ...
    TxJitterSdHz=s.tx_jitter_sd, RxLODriftHzPerSec=s.lo_drift*1090, ...
    DcOffset=[s.dc_i s.dc_q], IqGainError=s.iq_gain, IqPhaseDeg=s.iq_phase);
end

function aircraft = seededAircraft(s)
n = s.aircraft;
stream = RandStream('mt19937ar','Seed',s.seed);
azimuth = 360*rand(stream,n,1);
distance = 1852*s.max_range*(0.1+0.9*rand(stream,n,1));
heading = 360*rand(stream,n,1);
speed = 100+155*rand(stream,n,1);
height = 1500+10000*rand(stream,n,1);
climb = 5*randn(stream,n,1);
power = s.tx_min_power + (s.tx_max_power-s.tx_min_power)*rand(stream,n,1);
offset = s.tx_offset_sd*randn(stream,n,1);
drift = s.tx_drift_sd*randn(stream,n,1);
aircraft = [(hex2dec('F00000')+(0:n-1)).', distance.*sind(azimuth), distance.*cosd(azimuth), ...
    height, speed.*sind(heading), speed.*cosd(heading), climb, power, offset, drift];
end

function [aircraft,schedule,payloads,trajectory] = scheduledAircraft(s,origin)
rows = s.schedule(:);
payloads = string({rows.hex}).';
ids = cellfun(@(hex) hex2dec(hex(3:8)),{rows.hex}).';
[icao, first, index] = unique(ids,'stable');
position = adsbLocalEnu(origin,[[rows.lat_deg].' [rows.lon_deg].' [rows.alt_ft].']);
speed = [rows.speed_kt].' * 1852/3600;
track = [rows.track_deg].';
velocity = [speed.*sind(track) speed.*cosd(track) [rows.vertical_rate_fpm].'*0.3048/60];
times = round([rows.tx_us].'*1000)*1e-9;
aircraft = [icao position(first,:) velocity(first,:) [rows(first).power_dbm].' ...
    [rows(first).offset_hz].' [rows(first).drift_hz_per_s].'];
schedule = [times, index, 11*ones(size(times))];
[sorted, order] = sortrows([index,times],[1 2]);
trajectory = @positionAt;

    function [p,v] = positionAt(k,t)
        found = order(sorted(:,1)==k & sorted(:,2)==t);
        assert(isscalar(found),'adsb:Schedule','Expected one state for the scheduled reception.');
        p = position(found,:);
        v = velocity(found,:);
    end
end
