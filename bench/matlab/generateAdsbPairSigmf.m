function stats = generateAdsbPairSigmf(destination, receivers, varargin)
%GENERATEADSBPAIRSIGMF Write two SigMF recordings from one emission plan.
% Each receiver accepts PositionENU (meters), DelayS, GainDb, PhaseDeg,
% LOHz, LODriftHzPerSec, and NoisePowerDbm. Pass fleet options by name.
assert(isstruct(receivers) && numel(receivers)==2, 'adsb:Receivers','Specify two receivers.');
stats = generateAdsbFleetSigmf(destination, varargin{:}, 'Receivers', receivers);
end
