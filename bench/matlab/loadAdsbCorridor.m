function scene = loadAdsbCorridor(path)
%LOADADSBCORRIDOR Load supported observed positions as a MATLAB trajectory.
arguments
    path (1,1) string
end
raw = jsondecode(fileread(path));
assert(raw.version==1 && ~isempty(raw.tracks), 'adsb:Corridor','Specify a version 1 corridor scene.');
window = reshape(raw.window_s,1,[]);
origin = reshape(raw.origin_lla,1,[]);
validateattributes(window, {'double'}, {'size',[1 2],'real','finite','nonnegative','increasing'});
validateattributes(origin, {'double'}, {'size',[1 3],'real','finite'});
assert(abs(origin(1))<89 && abs(origin(2))<=180, 'adsb:Corridor','Invalid geographic origin.');

n = numel(raw.tracks);
tracks = cell(n,1);
aircraft = zeros(n,10);
knots = zeros(n,1);
speedErrorMps = NaN(n,1);
for k = 1:n
    points = raw.tracks(k).position;
    validateattributes(points, {'double'}, {'ncols',4,'finite','real'});
    time = points(:,1);
    step = diff(time);
    assert(numel(time)>=2 && time(1)<=window(1) && time(end)>=window(2) ...
        && all(step>0 & step<=2) && all(abs(points(:,2))<=90 & abs(points(:,3))<=180), ...
        'adsb:Corridor','Track %d lacks continuous support for the window.',k);
    position = adsbLocalEnu(origin,points(:,2:4));
    velocity = diff(position,1,1)./step;
    assert(all(position(:,3)>=0) && all(vecnorm(velocity(:,1:2),2,2)<=430) ...
        && all(abs(velocity(:,3))<=60), 'adsb:Corridor','Track %d has an implausible position step.',k);
    tracks{k} = struct('time',time-window(1),'position',position,'velocity',velocity);
    knots(k) = numel(time);
    [initial,rate] = atTime(k,0);
    aircraft(k,:) = [hex2dec('F00000')+k initial rate 54 0 0];
    observed = raw.tracks(k).velocity;
    if ~isempty(observed)
        inside = observed(:,1)>=time(1) & observed(:,1)<time(end);
        if any(inside)
            idx = discretize(observed(inside,1),time);
            speedErrorMps(k) = median(abs(vecnorm(velocity(idx,1:2),2,2) - observed(inside,2)*1852/3600));
        end
    end
end
provenance = raw.source;
provenance.capture = raw.capture;
provenance.source_window_s = window;
provenance.position_knots = knots;
provenance.median_speed_error_mps = speedErrorMps;
provenance.altitude_model = 'barometric altitude as a geometric proxy';
scene = struct('Aircraft',aircraft, 'TrajectoryFcn',@atTime, 'Duration',diff(window), ...
    'Origin',origin, 'Source',provenance);

    function [pos,vel] = atTime(index,t)
        track = tracks{index};
        assert(t >= track.time(1) && t <= track.time(end), ...
            'adsb:CorridorTime','Transmission falls outside observed track support.');
        interval = discretize(t,track.time);
        vel = track.velocity(interval,:);
        pos = track.position(interval,:) + (t-track.time(interval))*vel;
    end
end
