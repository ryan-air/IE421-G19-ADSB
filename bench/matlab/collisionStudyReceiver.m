function receiver = collisionStudyReceiver(options)
%COLLISIONSTUDYRECEIVER Experimental two-pass DF17 receiver for SigMF IQ.
% Subtract a fitted, independently CRC-verified strong reply, then search
% its residual for an overlapping reply. The original packets always win
% over residual duplicates. Use one fresh receiver per recording.
arguments
    options.Cancel (1,1) logical = true
    options.DCThreshold (1,1) double {mustBePositive} = Inf
end
primary = preambleStudyReceiver('soft', true, 1, 'sequence-and-repair', true, true);
receiver = primary;
if isfinite(options.DCThreshold)
    dc = dsp.DCBlocker(Algorithm='Subtract mean');
end
if ~options.Cancel && isinf(options.DCThreshold)
    return;
end
if options.Cancel
    residualReceiver = preambleStudyReceiver('soft', true, 1, 'sequence', true, true);
    fitOptions = optimoptions('lsqnonlin', Display='off', MaxIterations=20, FiniteDifferenceType='central');
end
fs = primary.SampleRate;
replySamples = round(120e-6 * fs);
guard = 12;
lookAhead = 2 * replySamples + guard;
historySize = 3 * replySamples + 2 * guard;
duplicateWindow = 200e-6;
empty = struct('RawBits', {}, 'CRCError', {}, 'Time', {});
pending = empty;
pendingResidual = false(1, 0);
donors = empty;
recent = empty;
buffer = complex(zeros(0, 1, 'single'));
clipped = false(0, 1);
first = 0;
counts = emptyCounts();
receiver.Decode = @(iq, time) decode(iq, time, false);
receiver.DecodeFinal = @(iq, time) decode(iq, time, true);
receiver.Statistics = @statistics;

    function packets = decode(iq, time, finishing)
        start = round(time * fs);
        if start == 0
            pending = empty;
            pendingResidual = false(1, 0);
            donors = empty;
            recent = empty;
            buffer = complex(zeros(0, 1, 'single'));
            clipped = false(0, 1);
            counts = emptyCounts();
        end
        iq = iq(:);
        if options.Cancel
            rails = abs(real(iq)) >= 0.99 | abs(imag(iq)) >= 0.99;
        end
        if isfinite(options.DCThreshold)
            % Estimate the center robustly so a strong pulsed reply cannot
            % turn on the DC filter by shifting the block mean on its own.
            offset = complex(median(real(iq)), median(imag(iq)));
            noise = median(abs(iq - offset));
            if abs(offset) > options.DCThreshold * noise
                iq = dc(iq);
                counts.DcBlocks = counts.DcBlocks + 1;
            end
        end
        padded = iq;
        padded(end+1:primary.SamplesPerFrame, 1) = 0;
        [original, hard] = primary.Decode(padded, time);
        if ~options.Cancel
            packets = original;
            return;
        end
        first = start - numel(buffer);
        buffer = [buffer; iq];
        clipped = [clipped; rails];
        % A primary decode can follow its residual duplicate in the next
        % block. Keep the primary timestamp when both are still buffered.
        discard = false(size(pendingResidual));
        for i = find(pendingResidual)
            discard(i) = hasDuplicate(pending(i), original);
        end
        pending(discard) = [];
        pendingResidual(discard) = [];
        pending = [pending, original];
        pendingResidual = [pendingResidual, false(size(original))];
        donors = [donors, original(hard)];
        stop = start + numel(iq);
        packets = drain(stop, finishing);
        retain = max(1, numel(buffer) - historySize + 1):numel(buffer);
        buffer = buffer(retain);
        clipped = clipped(retain);
    end

    function packets = drain(stop, finishing)
        last = stop;
        ready = finishing | [donors.Time]*fs + lookAhead < last;
        noise = double(median(abs(buffer)));
        for donor = donors(ready)
            recover(donor, max(noise, eps), last);
        end
        donors = donors(~ready);
        watermark = (last - historySize) / fs;
        if finishing
            watermark = Inf;
        end
        emit = [pending.Time] < watermark;
        packets = pending(emit);
        [~, order] = sort([packets.Time]);
        packets = packets(order);
        counts.Recovered = counts.Recovered + nnz(pendingResidual(emit));
        pending = pending(~emit);
        pendingResidual = pendingResidual(~emit);
        recent = [recent, packets];
        recent = recent([recent.Time] >= watermark - duplicateWindow);
    end

    function recover(donor, noise, last)
        start = donor.Time * fs - first;
        % Fit only the strong reply. Keep the samples just before and after
        % it for decoding weak replies whose preamble or tail extend farther.
        lo = max(0, floor(start)-5);
        hi = min(last-first-1, ceil(start+replySamples)+5);
        if lo > floor(start) || hi < start+replySamples
            return;
        end
        observed = double(buffer(lo+1:hi+1));
        peakAmplitude = max(abs(observed));
        if peakAmplitude < 8 * noise || any(clipped(lo+1:hi+1))
            return;
        end
        counts.StrongDonors = counts.StrongDonors + 1;
        center = start - lo;
        model = @(phase, hz) df17ComplexTemplate(numel(observed), center+phase, hz, donor.RawBits);
        envelope = real(model(0, 0));
        % Look for energy where the verified donor predicts silence. This
        % screens most clean replies before carrier estimation and fitting.
        quiet = envelope < 0.06;
        if nnz(abs(observed(quiet)) > max(2.5*noise, 0.035*peakAmplitude)) < 3
            return;
        end
        fftSize = 4096;
        [~, peak] = max(abs(fftshift(fft(observed .* envelope, fftSize))));
        carrier = (peak - 1 - fftSize/2) * fs / fftSize;
        rough = fitAmplitude(observed, model(0, carrier));
        windowLo = max(0, floor(start)-replySamples-guard);
        windowHi = min(last-first-1, ceil(start)+lookAhead);
        residual = buffer(windowLo+1:windowHi+1);
        fitRange = (lo:hi) - windowLo + 1;
        residual(fitRange) = observed - rough;
        around = (max(windowLo, floor(start)-replySamples):min(windowHi, ceil(start)+replySamples)) - windowLo + 1;
        % An amplitude step can leave a residual on a donor chip. Demand
        % excess energy across several samples before a nonlinear fit.
        if ~any(conv(double(abs(residual(around))).^2, ones(8, 1), 'valid') > 40 * noise^2)
            return;
        end
        counts.Fits = counts.Fits + 1;
        offset = lsqnonlin(@(v) fitResidual(observed, model(v(1), carrier+1000*v(2))), ...
            [0 0], [-0.65 -6], [0.65 6], fitOptions);
        fitted = fitAmplitude(observed, model(offset(1), carrier+1000*offset(2)));
        if sum(abs(observed-fitted).^2) > 0.45 * sum(abs(observed).^2)
            return;
        end
        counts.Subtractions = counts.Subtractions + 1;
        residual(fitRange) = observed - fitted;
        recovered = residualReceiver.Decode(residual, 0);
        for packet = recovered
            cursor = packet.Time * fs;
            packet.Time = packet.Time + (first + windowLo) / fs;
            if cursor + replySamples > numel(residual) || abs(packet.Time-donor.Time) >= 120e-6
                continue;
            end
            if hasDuplicate(packet, [recent, pending])
                continue;
            end
            pending(end+1) = packet;
            pendingResidual(end+1) = true;
        end
    end

    function found = hasDuplicate(packet, candidates)
        sameTime = abs([candidates.Time] - packet.Time) < duplicateWindow;
        found = any(arrayfun(@(p) isequal(p.RawBits, packet.RawBits), candidates(sameTime)));
    end

    function stats = statistics()
        stats = counts;
        stats.Primary = primary.Statistics();
    end
end

function fitted = fitAmplitude(observed, template)
fitted = template * ((template' * observed) / max(template' * template, eps));
end

function residual = fitResidual(observed, template)
error = observed - fitAmplitude(observed, template);
residual = [real(error); imag(error)];
end

function counts = emptyCounts()
counts = struct('DcBlocks', 0, 'StrongDonors', 0, 'Fits', 0, 'Subtractions', 0, 'Recovered', 0);
end
