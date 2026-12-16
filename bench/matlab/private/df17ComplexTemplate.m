function waveform = df17ComplexTemplate(sampleCount, start, hz, bits)
%DF17COMPLEXTEMPLATE Generate complex sample averages for a decoded reply.
% start is the preamble index relative to the first sample (indexed from 0).
fs = 2.4e6;
chipStarts = start + 1.2 * [0 2 7 9 16 + 2 * (0:111) + double(~bits(:)).'];
waveform = complex(zeros(sampleCount, 1));
for left = chipStarts
    % A 0.5 us chip and its edge ramps can overlap at most these four
    % sample apertures. Average each aperture on eight sub-sample centers.
    for n = max(0, floor(left)-1):min(sampleCount-1, floor(left)+2)
        value = complex(0);
        for point = 1:8
            sample = n + (point - 0.5) / 8 - 0.5;
            elapsed = (sample - left) / fs;
            height = max(0, min(1, min(elapsed / 80e-9 + 0.5, (0.5e-6 - elapsed) / 120e-9 + 0.5)));
            value = value + height * exp(2i * pi * hz * (sample - start) / fs);
        end
        waveform(n+1) = waveform(n+1) + value / 8;
    end
end
end
