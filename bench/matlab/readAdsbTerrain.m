function grid = readAdsbTerrain(filename)
%READADSBTERRAIN Read a north-first geographic Esri ASCII grid in metres MSL.
fid = fopen(filename,'rt');
assert(fid >= 0,'adsb:Terrain','Cannot read the terrain file.');
cleanup = onCleanup(@() fclose(fid));
names = strings(5,1);
values = zeros(5,1);
for k = 1:5
    parts = split(strtrim(string(fgetl(fid))));
    assert(numel(parts)==2,'adsb:Terrain','Expected a name and value on each grid header line.');
    names(k) = lower(parts(1));
    values(k) = str2double(parts(2));
end
assert(numel(values)==5 && all(isfinite(values)) && ...
    isequal(names([1 2 5]),["ncols";"nrows";"cellsize"]) && ...
    (isequal(names(3:4),["xllcorner";"yllcorner"]) || isequal(names(3:4),["xllcenter";"yllcenter"])), ...
    'adsb:Terrain','Expected ncols, nrows, xll/yll corner or center and cellsize.');
cols = values(1);
rows = values(2);
step = values(5);
southwest = values(3:4) - double(names(3)=="xllcenter")*step/2;
assert(all([cols rows] >= 2) && all([cols rows]==fix([cols rows])) && step > 0 && ...
    all(southwest >= [-180;-90]) && all(southwest + step*[cols;rows] <= [180;90]), ...
    'adsb:Terrain','Invalid geographic grid dimensions or bounds.');
nodata = -9999;
position = ftell(fid);
line = strtrim(fgetl(fid));
if startsWith(lower(line),'nodata_value')
    nodata = sscanf(extractAfter(line,12),'%f');
    assert(isscalar(nodata) && isfinite(nodata),'adsb:Terrain','Invalid NODATA value.');
else
    fseek(fid,position,'bof');
end
z = fscanf(fid,'%f');
assert(numel(z)==rows*cols && isempty(fscanf(fid,'%s',1)) && ...
    all(abs(z)<=20000 | z==nodata),'adsb:Terrain','Invalid elevation data or cell count.');
z(z==nodata) = NaN;
grid = struct('west',southwest(1),'south',southwest(2),'step',step, ...
    'height',flipud(reshape(z,cols,rows).'));
end
