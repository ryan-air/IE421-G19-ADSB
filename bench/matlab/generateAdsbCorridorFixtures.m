function results = generateAdsbCorridorFixtures(destination, scenePath, options)
%GENERATEADSBCORRIDORFIXTURES Render a capture-derived corridor at two receivers.
arguments
    destination (1,1) string
    scenePath (1,1) string
    options.Seed (1,1) double {mustBeInteger,mustBeInRange(options.Seed,0,4294967295)} = 421
    options.Receivers struct = struct('PositionENU',{[0 0 10],[1.5 0 10]})
    options.CaptureProfile (1,1) string = ""
end
assert(isfolder(destination),'adsb:CorridorOutput','Create the fixture output directory first.');
scene = loadAdsbCorridor(scenePath);
assert(size(scene.Aircraft,1)>=2 && scene.Duration>=0.1, ...
    'adsb:Corridor','The fixtures need at least two supported aircraft and 0.1 seconds.');

assert(isfile(options.CaptureProfile), 'adsb:CaptureProfile', 'Specify a local capture profile file.');
profile = jsondecode(fileread(options.CaptureProfile));
assert(profile.version==1 && profile.sample_rate_hz==2.4e6, ...
    'adsb:CaptureProfile','Use a version 1 profile measured at 2.4 MS/s.');
assert(numel(options.Receivers)==2 && isfield(options.Receivers,'PositionENU'), ...
    'adsb:Receivers','Specify two receiver positions.');
rx = options.Receivers(1).PositionENU;
gainDb = 0;
if isfield(options.Receivers,'GainDb') && ~isempty(options.Receivers(1).GainDb)
    gainDb = options.Receivers(1).GainDb;
end
delay = 0;
if isfield(options.Receivers,'DelayS') && ~isempty(options.Receivers(1).DelayS)
    delay = options.Receivers(1).DelayS;
end
fullScale = -45;
lightSpeed = 299792458;
wavelength = lightSpeed/1090e6;

natural = scene.Aircraft;
stream = RandStream('mt19937ar','Seed',options.Seed);
levels = interp1(profile.quantile_probability,profile.rx1.level_dbfs, ...
    rand(stream,size(natural,1),1),'linear');
setPower = @(p,level) fullScale + level - gainDb + 20*log10(4*pi*vecnorm(p-rx,2,2)/wavelength);
natural(:,8) = setPower(natural(:,2:4),levels);
fits = profile.carrier_offset_drift;
natural(:,9:10) = fits(randi(stream,size(fits,1),size(natural,1),1),:);
source = scene.Source;
source.fixture = 'natural_cadence';
source.aircraft_level_reference = 'rx1 capture profile';
results.Natural = generateAdsbPairSigmf(fullfile(destination,'natural'),options.Receivers, ...
    Aircraft=natural, Duration=scene.Duration, TrajectoryFcn=scene.TrajectoryFcn, ...
    Origin=scene.Origin, Seed=options.Seed, CaptureProfile=options.CaptureProfile, Source=source);

% Place three isolated collisions at known arrival spacings on RX1.
fixtureTime = scene.Duration/2;
trajectory = @(aircraft,t) scene.TrajectoryFcn(aircraft,fixtureTime+t);
collision = natural(1:2,:);
for k = 1:2
    [position,velocity] = trajectory(k,0);
    collision(k,2:7) = [position velocity];
end
targets = [-4; -22];
collision(:,8) = setPower(collision(:,2:4),targets);
offsets = [0.75; 40; 90]*1e-6;
onsets = [0.004; 0.009; 0.014];
schedule = zeros(2*numel(onsets),3);
for k = 1:numel(onsets)
    schedule(2*k-1,:) = [transmitAt(1,onsets(k)),1,11];
    schedule(2*k,:) = [transmitAt(2,onsets(k)+offsets(k)),2,11];
end
source.fixture = 'forced_collision';
source.aircraft_level_reference = 'controlled rx1 levels';
source.source_window_s = scene.Source.source_window_s(1) + fixtureTime + [0 0.02];
source.rx1_intended_strong_weak_db = targets(1)-targets(2);
source.rx1_intended_onset_delta_s = offsets;
fixtureOptions = {'Aircraft',collision,'Duration',0.02,'TrajectoryFcn',trajectory, ...
    'Origin',scene.Origin,'Seed',options.Seed,'CaptureProfile',options.CaptureProfile};
results.Collision = generateAdsbPairSigmf(fullfile(destination,'collision'),options.Receivers, ...
    fixtureOptions{:}, Schedule=schedule, Source=source);
source = rmfield(source,{'rx1_intended_strong_weak_db','rx1_intended_onset_delta_s'});
source.fixture = 'weak_only';
results.WeakOnly = generateAdsbPairSigmf(fullfile(destination,'weak-only'),options.Receivers, ...
    fixtureOptions{:}, Schedule=schedule(2:2:end,:), Source=source);

    function tx = transmitAt(index,arrival)
        tx = arrival-delay;
        for iteration = 1:3
            p = trajectory(index,tx);
            tx = arrival-delay-norm(p-rx)/lightSpeed;
        end
    end
end
