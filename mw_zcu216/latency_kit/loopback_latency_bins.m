function [k, nzc] = loopback_latency_bins(L, used_frac)
%LOOPBACK_LATENCY_BINS  FFT bins of the loopback waveform: |k| <= used_frac*L/2, DC excluded, nzc (prime) of them.
%   k is a column of signed bin numbers in ascending order. Same as loopback_latency.py used_bins.
    if nargin < 2 || isempty(used_frac), used_frac = 0.75; end
    kmax = floor(used_frac * L / 2);
    nzc = 2 * kmax;
    while ~isprime(nzc), nzc = nzc - 1; end
    pos = (1:floor(nzc/2)).';
    neg = -(1:(nzc - numel(pos))).';
    k = sort([neg; pos]);
end
