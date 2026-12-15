function rays = adsbEarthPaths(tx,velocity,receiver,reflectors,o,lambda)
% WGS-84 slant range and local east/north/up velocity. Refraction changes
% horizon and clearance, while arrival time uses the physical chord.
radius = o.KFactor*6371008.8;
[xyz,v] = earthFrame(tx,velocity);
rx = earthFrame(receiver,[0 0 0]);
direct = leg(receiver,tx,o,radius,lambda);
delta = xyz-rx;
distance = norm(delta);
assert(distance>=1,'adsb:Range','Receiver and transmitter must be at least one metre apart.');
rate = dot(delta,v)/distance;
rays = ray('direct',distance,rate,direct,direct,0,0);
if o.GroundReflection~=0 && ~direct.blocked && direct.beyond_m==0 && ...
        direct.distance>=1 && tx(3)>o.Origin(3) && receiver(3)>o.Origin(3)
    [excess,spread,angle,txLeg] = bounce(direct.distance,direct.fromHeight,direct.toHeight,radius);
    if excess>0
        reflectedRate = rate;
        if o.GroundDoppler
            % Differentiate excess path length including the moving specular point.
            dt = 1e-3;
            speed = angularSpeed(tx,receiver,velocity);
            ahead = bounce(direct.distance+speed*dt,direct.fromHeight,direct.toHeight+velocity(3)*dt,radius);
            behind = bounce(direct.distance-speed*dt,direct.fromHeight,direct.toHeight-velocity(3)*dt,radius);
            reflectedRate = rate + (ahead-behind)/(2*dt);
        end
        reflection = direct;
        reflection.terrain_db = 0;
        reflection.rxAngle = -angle;
        reflection.txAngle = atan2(-direct.toHeight-txLeg^2/(2*radius),txLeg);
        loss = -20*log10(abs(o.GroundReflection)*spread);
        rays(end+1) = ray('ground',distance+excess,reflectedRate,reflection,reflection, ...
            loss,0.5*(o.GroundReflection<0));
    end
end
for k = 1:size(reflectors,1)
    point = reflectors(k,:);
    fixed = earthFrame(point,[0 0 0]);
    incident = xyz-fixed;
    first = norm(incident);
    second = norm(fixed-rx);
    assert(min(first,second)>=1,'adsb:Reflector','A reflector is too close to a path endpoint.');
    txLeg = leg(point,tx,o,radius,lambda);
    rxLeg = leg(receiver,point,o,radius,lambda);
    rays(end+1) = ray('fixed',first+second,dot(incident,v)/first,txLeg,rxLeg, ...
        o.Reflectors(k,4),o.Reflectors(k,5)/360); %#ok<AGROW>
end

    function path = ray(kind,range,radial,transmit,receive,extra,phase)
        terrain = transmit.terrain_db;
        beyond = transmit.beyond_m;
        covered = transmit.covered;
        if strcmp(kind,'fixed')
            terrain = terrain + receive.terrain_db;
            beyond = beyond + receive.beyond_m;
            covered = covered && receive.covered;
        end
        horizonLoss = beyond*o.DiffractionDbPerKm/1000;
        txGain = 0;
        if o.TxAntenna~="omni"
            elevation = transmit.txAngle;
            blockedAngle = elevation;
            if o.TxAntenna=="top"
                blockedAngle = -elevation;
            end
            txGain = dipole(elevation)-10*log10(1.64) ...
                - o.TxShadowDb*min(1,max(0,rad2deg(blockedAngle)/5));
        end
        rxGain = dipole(receive.rxAngle);
        path = struct('kind',kind,'range_m',range,'range_rate_mps',radial, ...
            'loss_db',extra+terrain+horizonLoss+o.CableLossDb-txGain-rxGain, ...
            'phase',phase,'terrain_loss_db',terrain,'terrain_covered',covered, ...
            'beyond_horizon_m',beyond,'horizon_loss_db',horizonLoss, ...
            'tx_gain_db',txGain,'rx_gain_db',rxGain);
    end
end

function gain = dipole(angle)
gain = -40;
if cos(angle)>=1e-3
    gain = max(gain,10*log10(1.64*(cos(pi/2*sin(angle))/cos(angle))^2));
end
end

function [p,v] = earthFrame(lla,enu)
sl = sind(lla(1)); cl = cosd(lla(1));
so = sind(lla(2)); co = cosd(lla(2));
e2 = 6.6943799901413165e-3;
n = 6378137/sqrt(1-e2*sl^2);
p = [(n+lla(3))*cl*co (n+lla(3))*cl*so (n*(1-e2)+lla(3))*sl];
v = enu*[-so co 0; -sl*co -sl*so cl; cl*co cl*so sl];
end

function speed = angularSpeed(tx,rx,v)
% Derivative of great-circle ground distance in metres per second.
dlon = rx(2)-tx(2);
east = cosd(rx(1))*sind(dlon);
north = cosd(tx(1))*sind(rx(1))-sind(tx(1))*cosd(rx(1))*cosd(dlon);
e2 = 6.6943799901413165e-3;
w = 1-e2*sind(tx(1))^2;
n = 6378137/sqrt(w);
meridian = n*(1-e2)/w;
speed = -6371008.8*(east*v(1)/(n+tx(3))+north*v(2)/(meridian+tx(3)))/max(eps,hypot(east,north));
end

function [excess,spread,angle,d2] = bounce(d,hr,ht,radius)
% Equal grazing angles on an effective sphere, solved by bisection.
lo = 0;
hi = d;
for iteration = 1:48
    d1 = (lo+hi)/2;
    d2 = d-d1;
    a = hr-d1^2/(2*radius);
    b = ht-d2^2/(2*radius);
    if a*d2 > b*d1
        lo = d1;
    else
        hi = d1;
    end
end
excess = 4*max(0,a)*max(0,b)/(hypot(d,b-a)+hypot(d,b+a));
spread = 1/sqrt(1+2*d1*d2/(radius*max(eps,a+b)));
angle = atan2(a+b,d);
end

function path = leg(a,b,o,radius,lambda)
ground = o.Origin(3);
h1 = max(0.5,a(3)-ground);
h2 = max(0.5,b(3)-ground);
haversine = sind((a(1)-b(1))/2)^2+cosd(a(1))*cosd(b(1))*sind((a(2)-b(2))/2)^2;
d = 2*6371008.8*asin(min(1,sqrt(haversine)));
path = struct('distance',d,'fromHeight',h1,'toHeight',h2, ...
    'rxAngle',atan2(h2-h1-d^2/(2*radius),max(d,1e-3)), ...
    'txAngle',atan2(h1-h2-d^2/(2*radius),max(d,1e-3)), ...
    'beyond_m',max(0,d-sqrt(2*radius*h1)-sqrt(2*radius*h2)), ...
    'covered',false,'blocked',false,'terrain_db',0);
grid = o.Terrain;
if isempty(grid) || d<=0 || abs(b(2)-a(2))>180
    return
end
if any(isnan(adsbTerrainHeight(grid,[a(1) b(1)],[a(2) b(2)])))
    return
end
% Sample every half cell and include raster centres so narrow ridges count.
cells = ([a(1:2);b(1:2)]-[grid.south grid.west])/grid.step-0.5;
span = cells(2,:)-cells(1,:);
steps = max(2,ceil(2*max(abs(span))));
t = (1:steps-1)/steps;
for axis = 1:2
    if span(axis)~=0
        centres = floor(min(cells(:,axis)))+1:ceil(max(cells(:,axis)))-1;
        t = [t (centres-cells(1,axis))/span(axis)]; %#ok<AGROW>
    end
end
t = t(t>0 & t<1);
z = adsbTerrainHeight(grid,a(1)+t*(b(1)-a(1)),a(2)+t*(b(2)-a(2)));
if any(isnan(z))
    return
end
product = d^2*t.*(1-t);
line = a(3)+t*(b(3)-a(3))-product/(2*radius);
scale = sqrt(2*d./(lambda*product));
peak = max((z-line).*scale);
flat = max((ground-line).*scale);
path.covered = true;
path.blocked = peak>0;
% ITU-R P.526 single edge, incremental to the smooth Earth horizon model.
path.terrain_db = max(0,knifeLoss(peak)-knifeLoss(flat));
end

function db = knifeLoss(v)
db = 0;
if v > -0.78
    db = 6.9+20*log10(hypot(v-0.1,1)+v-0.1);
end
end
