function p = adsbLocalEnu(origin, lla)
% Inverse of the generator's regional spherical geographic projection.
lat0 = deg2rad(origin(1));
lat = deg2rad(lla(:,1));
dlon = deg2rad(mod(lla(:,2)-origin(2)+180,360)-180);
east = cos(lat).*sin(dlon);
north = cos(lat0).*sin(lat)-sin(lat0).*cos(lat).*cos(dlon);
up = sin(lat0).*sin(lat)+cos(lat0).*cos(lat).*cos(dlon);
angle = atan2(hypot(east,north),up);
bearing = atan2(east,north);
distance = 6371008.8*angle;
p = [distance.*sin(bearing), distance.*cos(bearing), lla(:,3)*0.3048-origin(3)];
end
