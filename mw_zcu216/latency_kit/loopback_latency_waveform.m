function x = loopback_latency_waveform(L, n_ch, used_frac, peak)
%LOOPBACK_LATENCY_WAVEFORM  One period of the DAC->ADC loopback test waveform, (L x n_ch) complex.
%   Channel d carries a Zadoff-Chu sequence (root ROOTS(d)) on the used FFT bins (|k| <= used_frac*L/2, DC
%   excluded, Nzc = largest prime of them), so each channel has a flat spectrum and the channels are nearly
%   orthogonal. Peak |I|,|Q| = peak (full scale 1). Same as loopback_latency.py make_waveform.
    if nargin < 1 || isempty(L), L = 4096; end
    if nargin < 2 || isempty(n_ch), n_ch = 4; end
    if nargin < 3 || isempty(used_frac), used_frac = 0.75; end
    if nargin < 4 || isempty(peak), peak = 0.7; end
    roots_ = [1 7 11 13 17 19 23 29];
    [k, nzc] = loopback_latency_bins(L, used_frac);
    n = (0:nzc-1).';
    X = zeros(L, n_ch);
    for d = 1:n_ch
        zc = exp(-1j*pi*roots_(d)*n.*(n+1)/nzc);
        X(mod(k, L) + 1, d) = zc;
    end
    x = ifft(X);
    x = x * (peak / max(abs([real(x(:)); imag(x(:))])));
end
