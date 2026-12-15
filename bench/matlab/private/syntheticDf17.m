function [bits, hex] = syntheticDf17(icao, typeCode, lla, velocity, odd)
%SYNTHETICDF17 Encode airborne position or ground-referenced velocity.
% lla is [latitude deg, longitude deg, altitude m], velocity is ENU m/s.
if typeCode == 11
    altitude = round((lla(3) / 0.3048 + 1000) / 25);
    if altitude >= 0 && altitude <= 2047
        % The Q bit splits the 11-bit, 25-foot altitude code.
        altitude = 32 * floor(altitude / 16) + 16 + mod(altitude, 16);
    else
        altitude = 0;
    end
    zones = 59;
    if abs(lla(1)) == 87
        zones = 2;
    elseif abs(lla(1)) > 87
        zones = 1;
    elseif lla(1) ~= 0
        zones = floor(2*pi / acos(1 - (1 - cos(pi/30)) / cosd(lla(1))^2));
    end
    steps = [360/(60-odd), 360/max(zones-odd, 1)];
    cpr = mod(floor(0.5 + 2^17 * mod(lla(1:2), steps) ./ steps), 2^17);
    me = [field(11,5), false(1,3), field(altitude,12), false, odd, ...
        field(cpr(1),17), field(cpr(2),17)];
else
    speed = velocity(1:2) * (3600 / 1852);
    vertical = velocity(3) * (60 / 0.3048);
    mag = min(round(abs(speed)), 1021) + 1;
    vert = min(round(abs(vertical) / 64), 510) + 1;
    me = [field(19,5), field(1,3), false(1,5), speed(1)<0, field(mag(1),10), ...
        speed(2)<0, field(mag(2),10), false, vertical<0, field(vert,9), false(1,10)];
end
bits = [field(141,8), field(icao,24), me];
bits = [bits, df17Parity(bits)];
if nargout > 1
    bytes = (2.^(7:-1:0)) * reshape(bits, 8, []);
    hex = reshape(dec2hex(bytes, 2).', 1, []);
end
end

function bits = field(value, width)
bits = logical(bitget(uint32(value), width:-1:1));
end
