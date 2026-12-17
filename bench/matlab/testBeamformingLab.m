function testBeamformingLab
%TESTBEAMFORMINGLAB Check broadside, endfire cancellation, and steering sign.
east = [-.25 .25];
response = receiveArrayResponse(east,[0 0],[0 0],[0 90 180 270 360]);
assert(max(abs(response - [1 0 1 0 1])) < 1e-12);

east = [-.2 .4 .1 -.3];
north = [.3 .15 -.4 -.05];
bearing = 67;
phases = -360 * (east*sind(bearing) + north*cosd(bearing));
response = receiveArrayResponse(east,north,phases,0:360);
assert(abs(response(bearing+1) - 1) < 1e-12);
assert(max(response) < 1+1e-12);
assert(max(abs(response - receiveArrayResponse(east,north,phases+40,0:360))) < 1e-12);
end
