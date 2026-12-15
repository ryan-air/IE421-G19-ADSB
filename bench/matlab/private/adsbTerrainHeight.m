function z = adsbTerrainHeight(grid,lat,lon)
% Interpolate between cell centres, extending the outer half cells to the edge.
[rows,cols] = size(grid.height);
x = (lon-grid.west)/grid.step;
y = (lat-grid.south)/grid.step;
outside = x<0 | y<0 | x>cols | y>rows;
x = min(cols,max(1,x+0.5));
y = min(rows,max(1,y+0.5));
i = min(cols-1,floor(x));
j = min(rows-1,floor(y));
dx = x-i;
dy = y-j;
index = j + rows*(i-1);
z = zeros(size(index));
for a = 0:1
    for b = 0:1
        w = (1-abs(dx-a)).*(1-abs(dy-b));
        term = w.*grid.height(index+rows*a+b);
        term(w==0) = 0;
        z = z+term;
    end
end
z(outside) = NaN;
end
