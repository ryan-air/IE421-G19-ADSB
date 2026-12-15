function testGenerateAdsbFleetSigmf
%TESTGENERATEADSBFLEETSIGMF Check packet encoding, sample rendering and file truth.
root = tempname;
mkdir(root);
cleanup = onCleanup(@() rmdir(root,'s'));

lat = 6 * (8 + 93000/2^17);
lon = 10 * 51372/2^17;
[~, even] = syntheticDf17(hex2dec('40621D'),11,[lat lon 38000*0.3048],[0 0 0],false);
assert(strcmp(even,'8D40621D58C382D690C8AC2863A7'));
lat = (360/59) * (8 + 74158/2^17);
lon = (360/35) * 50194/2^17;
[~, odd] = syntheticDf17(hex2dec('40621D'),11,[lat lon 38000*0.3048],[0 0 0],true);
assert(strcmp(odd,'8D40621D58C386435CC412692AD6'));

% A receding target, a nearby reflector, and an independently offset LO.
fleet = [hex2dec('F00001') 3000 0 1000 120 0 0 50 17000 20; ...
         hex2dec('F00002') 0 3000 1000 0 0 0 47 -16000 0];
full = fullfile(root,'full');
args = {'Aircraft',fleet,'Duration',0.005,'Tail',0,'SampleRate',20e6, ...
    'Reflectors',[100 50 50 8 180],'GroundReflection',-0.3, ...
    'RxLOHz',2000,'RxLODriftHzPerSec',4,'NoisePowerDbm',-Inf};
sched = [0.001 1 11; 0.00104 2 19];
stats = generateAdsbFleetSigmf(full,args{:}, Schedule=sched, ChunkSamples=1993);
meta = readMeta(full);
a = meta.annotations(1);
b = meta.annotations(2);
assert(stats.Messages==2 && stats.Collided==2 && stats.Samples==100000);
assert(meta.global.adsb_stats.samples == stats.Samples);
assert(a.adsb_collided && b.adsb_collided && a.adsb_paths==3);
c = 299792458;
p = [3000.12 0 1000];
rx = [0 0 10];
range = norm(p-rx);
radial = dot(p-rx,[120 0 0])/range;
arrival = 0.001 + range/c;
assert(abs(a.adsb_arrival_s-arrival) < 1e-12);
assert(abs(a.adsb_sample_pos-arrival*20e6) < 1e-8);
assert(abs(a.adsb_doppler_hz + radial * 1090e6/c) < 1e-9);
assert(abs(a.adsb_observed_hz - (17000+20*0.001+a.adsb_doppler_hz-2000-4*arrival)) < 1e-8);
paths = a.adsb_path_details;
assert(abs(paths(1).drift_hz_per_s-16) < 1e-12);
assert(abs(paths(2).excess_delay_s - (norm(p-[0 0 -10])-range)/c) < 1e-12);
r = [100 50 50];
assert(abs(paths(3).excess_delay_s - (norm(p-r)+norm(r-rx)-range)/c) < 1e-12);

solo1 = fullfile(root,'solo1');
solo2 = fullfile(root,'solo2');
generateAdsbFleetSigmf(solo1,args{:}, Schedule=sched(1,:));
generateAdsbFleetSigmf(solo2,args{:}, Schedule=sched(2,:));
mix = readSamples(full);
assert(numel(mix)==stats.Samples);
assert(max(abs(mix-readSamples(solo1)-readSamples(solo2))) < 1e-6);

% Sample the middle of preamble pulses, PPM chips, and the corresponding gaps.
pulse = fullfile(root,'pulse');
generateAdsbFleetSigmf(pulse, Aircraft=fleet, Duration=0.002, Tail=0, ...
    SampleRate=20e6, NoisePowerDbm=-Inf, Doppler=false, Schedule=sched(1,:));
msg = readMeta(pulse).annotations;
iq = readSamples(pulse);
chipCenters = (0:239)*0.5e-6 + 0.25e-6;
levels = abs(iq(round(msg.adsb_sample_pos + 20e6*chipCenters)+1));
bytes = sscanf(msg.adsb_hex,'%2x');
bits = reshape((dec2bin(bytes,8)=='1').',1,[]);
on = [1 3 8 10 17+2*(0:111)+double(~bits)];
assert(min(levels(on)) > 0.99 * max(levels));
assert(all(levels(setdiff(1:240,on))==0));

joined = on(diff([on 242])==1);
boundary = round(msg.adsb_sample_pos + joined*0.5e-6*20e6)+1;
assert(~isempty(boundary) && all(abs(iq(boundary)) > 0.99 * max(levels)));

% Noise-only export has no annotations, and block size does not affect bytes.
noise1 = fullfile(root,'noise1');
noise2 = fullfile(root,'noise2');
generateAdsbFleetSigmf(noise1, Duration=0.004, Schedule=zeros(0,3), Format="cu8", ChunkSamples=451);
generateAdsbFleetSigmf(noise2, Duration=0.004, Schedule=zeros(0,3), Format="cu8");
meta = readMeta(noise1);
assert(isempty(meta.annotations) && strcmp(meta.global.core_datatype,'cu8'));
assert(isequal(readSamples(noise1,'uint8'), readSamples(noise2,'uint8')));

profilePath = fullfile(root,'test-profile.json');
profile = struct('version',1, 'sample_rate_hz',2.4e6, ...
    'quantile_probability',[0; 1], 'rx2',struct('noise_dbfs',-48,'level_dbfs',[-36; -24]), ...
    'carrier_offset_drift',[1000 0.2; 6000 -0.3], 'carrier_source','synthetic test profile');
fid = fopen(profilePath,'w');
assert(fid >= 0);
fwrite(fid,jsonencode(profile),'char');
fclose(fid);
base = fullfile(root,'capture-rx2');
generateAdsbFleetSigmf(base, AircraftCount=3, Duration=0.002, Schedule=[0 2 11], ...
    CaptureProfile=profilePath, CaptureReceiver="rx2");
meta = readMeta(base);
assert(strcmp(meta.global.adsb_capture_profile.receiver,'rx2'));
assert(abs(meta.global.adsb_receiver.noise_dbm - (-45+profile.rx2.noise_dbfs)) < 1e-10);
level = meta.annotations.adsb_power_dbm + 45;
assert(min(profile.rx2.level_dbfs) <= level && level <= max(profile.rx2.level_dbfs));
transmitter = meta.global.adsb_transmitters(2);
assert(ismember([transmitter.offset_hz transmitter.drift_hz_per_s],profile.carrier_offset_drift,'rows'));

clear cleanup
disp('testGenerateAdsbFleetSigmf passed');
end

function meta = readMeta(base)
meta = jsondecode(fileread([base '.sigmf-meta']));
end

function iq = readSamples(base, precision)
if nargin < 2
    precision = 'single';
end
fid = fopen([base '.sigmf-data'],'rb','ieee-le');
cleanup = onCleanup(@() fclose(fid));
data = fread(fid,[2 Inf],precision);
iq = complex(data(1,:),data(2,:));
end
