function results = benchmarkCollisionTemplate(outputDir)
%BENCHMARKCOLLISIONTEMPLATE Compare interpreted and MATLAB Coder MEX fits.
if ~isfolder(outputDir)
    mkdir(outputDir);
end
where = pwd;
cleanup = onCleanup(@() cd(where));
source = fullfile(fileparts(mfilename('fullpath')), 'private', 'df17ComplexTemplate.m');
cd(outputDir);
copyfile(source, 'df17ComplexTemplate.m');
bits = mod(0:111, 3).' ~= 0;
args = {300, 5.35, 119600, bits};
codegen('df17ComplexTemplate', '-args', args);
interpreted = df17ComplexTemplate(args{:});
compiled = df17ComplexTemplate_mex(args{:});
maxError = max(abs(interpreted-compiled));
assert(maxError < 1e-12, 'Generated template differs from MATLAB.');
originalTime = timeit(@() df17ComplexTemplate(args{:}));
mexTime = timeit(@() df17ComplexTemplate_mex(args{:}));
results = struct('matlabSeconds', originalTime, 'mexSeconds', mexTime, ...
    'speedup', originalTime/mexTime, 'maxSampleError', maxError);
file = fopen('summary.json', 'w');
assert(file >= 0, 'Cannot write template benchmark summary.');
closeFile = onCleanup(@() fclose(file));
fprintf(file, '%s\n', jsonencode(results, PrettyPrint=true));
end
