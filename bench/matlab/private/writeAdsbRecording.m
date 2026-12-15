function paths = writeAdsbRecording(base, metaText, writeSamples)
dataFile = base + ".sigmf-data";
metaFile = base + ".sigmf-meta";
assert(~any(isfile([dataFile,metaFile]) | isfolder([dataFile,metaFile])), 'adsb:OutputExists', 'Output recording already exists.');
[folder,~,~] = fileparts(base);
if strlength(folder) > 0
    assert(isfolder(folder), 'adsb:OutputDirectory', 'The output directory must already exist.');
end
work = base + ".sigmf-writing";
[ok,msg] = mkdir(work);
assert(ok && isempty(msg), 'adsb:OutputBusy', 'Cannot reserve the output prefix: %s', msg);
removeTemp = onCleanup(@() rmdir(work,'s'));
assert(~any(isfile([dataFile,metaFile]) | isfolder([dataFile,metaFile])), 'adsb:OutputExists', 'Output recording already exists.');

tmpData = fullfile(work, 'samples');
tmpMeta = fullfile(work, 'metadata');
[fid,msg] = fopen(tmpData,'wb','ieee-le');
assert(fid >= 0, 'adsb:OutputOpen', '%s', msg);
closeData = onCleanup(@() fclose(fid));
writeSamples(fid);
clear closeData
[metaId,msg] = fopen(tmpMeta,'wb');
assert(metaId >= 0, 'adsb:OutputOpen', '%s', msg);
closeMeta = onCleanup(@() fclose(metaId));
assert(fprintf(metaId,'%s\n',metaText) == numel(metaText)+1, 'adsb:OutputWrite', 'Incomplete metadata write.');
clear closeMeta
[ok,msg] = movefile(tmpData,dataFile);
assert(ok, 'adsb:OutputMove', '%s', msg);
[ok,msg] = movefile(tmpMeta,metaFile);
if ~ok
    delete(dataFile);
    error('adsb:OutputMove','%s',msg);
end
paths = struct('Data',dataFile, 'Metadata',metaFile);
clear removeTemp
end
