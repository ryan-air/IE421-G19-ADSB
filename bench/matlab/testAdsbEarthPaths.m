function testAdsbEarthPaths
%TESTADSBEARTHPATHS Test physics both in path truth and in rendered complex samples.
root = string(tempname);
mkdir(root);
cleanup = onCleanup(@() rmdir(root,'s'));
gridPath = fullfile(root,"terrain.asc");
fid = fopen(gridPath,'wt');
fprintf(fid,'ncols 7\nnrows 3\nxllcenter -0.01\nyllcenter -0.01\ncellsize 0.01\nNODATA_value -9999\n');
fprintf(fid,'0 0 0 380 0 0 0\n0 0 0 380 0 0 0\n0 0 0 380 0 0 0\n');
fclose(fid);
grid = readAdsbTerrain(gridPath);
assert(adsbTerrainHeight(grid,0,0)==0 && abs(adsbTerrainHeight(grid,0,0.015)-190)<1e-9);
assert(isnan(adsbTerrainHeight(grid,0,1)));
fleet = [hex2dec('F00001') 4448 0 120 250 0 2 49 120000 2];
args = {'Propagation',"earth",'Origin',[0 0 0],'Aircraft',fleet,'Schedule',[0 1 11], ...
    'Duration',0.002,'Tail',0,'NoisePowerDbm',-Inf,'Format',"cf32_le"};
clearPath = channel("clear");
ridge = channel("ridge",'Terrain',grid);
assert(ridge.adsb_terrain_covered && ridge.adsb_terrain_loss_db>30);
assert(abs(clearPath.adsb_power_dbm-ridge.adsb_power_dbm-ridge.adsb_terrain_loss_db)<1e-8);
assert(abs(20*log10(norm(samples("clear"))/norm(samples("ridge")))-ridge.adsb_terrain_loss_db)<1e-4);
flat = grid;
flat.height(:) = 0;
channel("flat",'Terrain',flat);
assert(isequal(samples("clear"),samples("flat")));
missing = grid;
missing.height(:,4) = NaN;
gap = channel("gap",'Terrain',missing);
assert(~gap.adsb_terrain_covered && isequal(samples("clear"),samples("gap")));
reflected = channel("echo",'GroundReflection',-0.4,'Reflectors',[200 100 50 15 180]);
blocked = channel("blocked",'Terrain',grid,'GroundReflection',-0.4,'Reflectors',[200 100 50 15 180]);
assert(reflected.adsb_paths==3 && blocked.adsb_paths==2);
assert(blocked.adsb_path_details(2).terrain_loss_db>0);
assert(reflected.adsb_path_details(2).excess_delay_s>0);
assert(reflected.adsb_path_details(2).doppler_hz~=reflected.adsb_doppler_hz);
assert(abs(clearPath.adsb_doppler_hz+909)<2);
approaching = fleet;
approaching(5:7) = -fleet(5:7);
away = channel("approaching",'TrajectoryFcn',@(i,t) deal(approaching(2:4),approaching(5:7)));
assert(abs(clearPath.adsb_doppler_hz+away.adsb_doppler_hz)<1e-9);
without = channel("noDoppler",'Doppler',false);
assert(without.adsb_doppler_hz==0 && without.adsb_observed_hz==120000);
iq = samples("clear");
% Two preamble pulses one microsecond apart have the same chip phase.
% Use an aperture-aligned high rate below for a direct frequency estimate.
assert(all(isfinite(iq)));
tone = channel("tone",'SampleRate',20e6);
iq = samples("tone");
idx = round(tone.adsb_sample_pos)+6;
measured = angle(iq(idx+20)*conj(iq(idx)))/(2*pi*1e-6);
assert(abs(measured-tone.adsb_observed_hz)<0.1);
clock = channel("clock",'ClockPpm',12,'RxLOHz',13080);
assert(abs(clock.adsb_sample_pos-clock.adsb_arrival_s*2.4e6*1.000012)<1e-8);
assert(abs(clock.adsb_observed_hz-(clearPath.adsb_observed_hz-13080)/1.000012)<1e-6);
top = channel("top",'TxAntenna',"top");
bottom = channel("belly",'TxAntenna',"bottom");
assert(top.adsb_power_dbm<bottom.adsb_power_dbm);
far = @(i,t) deal([101000 0 258],[0 0 0]);
standard = channel("normal",'TrajectoryFcn',far,'GroundReflection',-0.4);
refracted = channel("extended",'TrajectoryFcn',far,'GroundReflection',-0.4,'KFactor',3);
assert(standard.adsb_beyond_horizon_m>20000 && refracted.adsb_beyond_horizon_m==0);
assert(standard.adsb_paths==1 && refracted.adsb_paths==2);
assert(refracted.adsb_power_dbm-standard.adsb_power_dbm>20);
disp('testAdsbEarthPaths passed');

    function a = channel(name,varargin)
        base = fullfile(root,name);
        generateAdsbFleetSigmf(base,args{:},varargin{:});
        meta = jsondecode(fileread(base+".sigmf-meta"));
        a = meta.annotations;
    end

    function iq = samples(name)
        file = fopen(fullfile(root,name+".sigmf-data"),'rb','ieee-le');
        data = fread(file,[2 Inf],'single');
        fclose(file);
        iq = complex(data(1,:),data(2,:));
    end
end
