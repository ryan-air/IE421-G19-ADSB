function testGenerateAdsbPairSigmf
%TESTGENERATEADSBPAIRSIGMF Check the paired sample and emission contracts.
root = tempname;
mkdir(root);
cleanup = onCleanup(@() rmdir(root,'s'));
rx = struct('PositionENU',{[0 0 10],[0 0 10]});
aircraft = [hex2dec('F00001') 3000 1000 1000 120 0 0 50 0 0];
schedule = [0.001 1 19; 0.003 1 19];
opts = {'Aircraft',aircraft,'Schedule',schedule,'Duration',0.005,'Tail',0};
identical = fullfile(root,'identical');
generateAdsbPairSigmf(identical,rx,opts{:},NoisePowerDbm=-Inf);
a = samples(identical,'rx1');
assert(isequal(a,samples(identical,'rx2')));
single = fullfile(root,'single');
generateAdsbFleetSigmf(single,opts{:},NoisePowerDbm=-Inf);
assert(isequal(a,readData([single '.sigmf-data'])));

rotated = fullfile(root,'rotated');
rx(2).PhaseDeg = 90;
generateAdsbPairSigmf(rotated,rx,opts{:},NoisePowerDbm=-Inf);
phaseCheck = reshape(samples(rotated,'rx2'),2,[]);
reference = reshape(a,2,[]);
assert(max(abs(phaseCheck(1,:)+reference(2,:))) < 1e-6);
assert(max(abs(phaseCheck(2,:)-reference(1,:))) < 1e-6);

bent = fullfile(root,'offset');
rx(2).PositionENU = [150 -20 10];
rx(2).DelayS = 0.7e-6;
rx(2).PhaseDeg = 60;
rx(2).GainDb = -3;
generateAdsbPairSigmf(bent,rx,opts{:},NoisePowerDbm=-Inf,GroundReflection=-0.3);
left = metadata(bent,'rx1');
right = metadata(bent,'rx2');
assert(isequal([left.annotations.adsb_event_id],[1 2]));
assert(isequal([left.annotations.adsb_event_id],[right.annotations.adsb_event_id]));
assert(isequal({left.annotations.adsb_hex},{right.annotations.adsb_hex}));
assert(strcmp(left.annotations(1).adsb_hex,left.annotations(2).adsb_hex));
assert(numel(left.annotations(1).adsb_path_details)==2);
c = 299792458;
wavelength = c/1090e6;
p = aircraft(2:4) + schedule(1,1)*aircraft(5:7);
delta1 = p-rx(1).PositionENU;
delta2 = p-rx(2).PositionENU;
r1 = norm(delta1);
r2 = norm(delta2);
path1 = left.annotations(1).adsb_path_details(1);
path2 = right.annotations(1).adsb_path_details(1);
assert(abs(path2.arrival_s-path1.arrival_s-((r2-r1)/c+rx(2).DelayS)) < 1e-12);
assert(abs(path2.antenna_arrival_s-path1.antenna_arrival_s-(r2-r1)/c) < 1e-12);
assert(abs(path2.doppler_hz+dot(delta2,aircraft(5:7))/r2/wavelength) < 1e-9);
assert(abs(path2.power_dbm-path1.power_dbm+20*log10(r2/r1)-rx(2).GainDb) < 1e-9);
expected = -(r2-r1)/wavelength + rx(2).PhaseDeg/360;
assert(abs(exp(2i*pi*(path2.phase_cycles-path1.phase_cycles-expected))-1) < 1e-8);
assert(numel(samples(bent,'rx1'))==numel(samples(bent,'rx2')));

noise = fullfile(root,'noise');
noiseAgain = fullfile(root,'noise-again');
noiseOptions = {'Duration',0.001,'Tail',0,'Schedule',zeros(0,3)};
generateAdsbPairSigmf(noise,rx,noiseOptions{:},ChunkSamples=97);
generateAdsbPairSigmf(noiseAgain,rx,noiseOptions{:});
assert(~isequal(samples(noise,'rx1'),samples(noise,'rx2')));
assert(isequal(samples(noise,'rx1'),samples(noiseAgain,'rx1')));
assert(isequal(samples(noise,'rx2'),samples(noiseAgain,'rx2')));

clear cleanup
disp('testGenerateAdsbPairSigmf passed');
end

function iq = samples(folder,name)
iq = readData(fullfile(folder,[name '.sigmf-data']));
end

function iq = readData(path)
fid = fopen(path,'rb','ieee-le');
closeFile = onCleanup(@() fclose(fid));
iq = fread(fid,Inf,'*single');
end

function meta = metadata(folder,name)
meta = jsondecode(fileread(fullfile(folder,[name '.sigmf-meta'])));
end
