function fig = beamformingLab
%BEAMFORMINGLAB Explore an ideal 1090 MHz receive array in a MATLAB window.
%   Run from the repository with bench/matlab on the MATLAB path.
here = fileparts(mfilename('fullpath'));
fig = uifigure(Name="Beamforming lab",Position=[100 100 1100 780]);
grid = uigridlayout(fig,[1 1]);
grid.Padding = [0 0 0 0];
view = uihtml(grid,HTMLEventReceivedFcn=@respond);
view.HTMLSource = fullfile(here,'beamforming','beamforming.html');
end

function respond(view,event)
if strcmp(event.HTMLEventName,'Calculate')
    request = event.HTMLEventData;
    amplitude = receiveArrayResponse(request.east,request.north,request.phases,0:360);
    % Send an event even when consecutive settings have identical magnitudes.
    sendEventToHTMLSource(view,'Response',amplitude);
end
end
