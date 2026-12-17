function amplitude = receiveArrayResponse(east,north,phases,bearings)
% Positions in wavelengths. Receive phases and clockwise-from-north bearings in degrees.
projection = east(:)*sind(bearings(:).') + north(:)*cosd(bearings(:).');
amplitude = abs(mean(exp(1i*(2*pi*projection + deg2rad(phases(:)))),1));
end
