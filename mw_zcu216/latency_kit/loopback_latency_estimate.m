function est = loopback_latency_estimate(rx, tx, used_frac)
%LOOPBACK_LATENCY_ESTIMATE  Delay, gain and phase of every (RX, TX) pair of a periodic loopback capture.
%   rx: (N x n_rx) record, N >= L; tx: (L x n_tx) one period (loopback_latency_waveform).
%   est.delay(r,d)     delay in samples, mod L (integer peak + fraction from the phase slope)
%   est.gain_db, est.phase_deg   complex gain at the band centre, delay removed
%   est.snr_db         signal over the period-to-period spread (needs 2 or more whole periods)
%   est.fit_rms_rad    rms of the phase left after the linear fit
%   Same algorithm as loopback_latency.py estimate.
    if nargin < 3 || isempty(used_frac), used_frac = 0.75; end
    L = size(tx, 1);
    K = floor(size(rx, 1) / L);
    assert(K >= 1, 'record shorter than one period');
    n_rx = size(rx, 2); n_tx = size(tx, 2);
    seg = reshape(rx(1:K*L, :), L, K, n_rx);              % (L, K, n_rx)
    m = mean(seg, 2);                                      % coherent average over periods
    Y = fft(reshape(m, L, n_rx));
    if K >= 2
        Ys = fft(seg - m);                                 % FFT along dim 1
        noise_per_bin = reshape(sum(abs(Ys).^2, 2), L, n_rx) / (K - 1) / K;
    else
        noise_per_bin = [];
    end
    X = fft(tx);
    k = loopback_latency_bins(L, used_frac);
    kb = mod(k, L) + 1;
    names = {'delay', 'gain_db', 'phase_deg', 'snr_db', 'fit_rms_rad'};
    for i = 1:numel(names), est.(names{i}) = zeros(n_rx, n_tx); end
    A = [k, ones(size(k))];
    for r = 1:n_rx
        for d = 1:n_tx
            H = Y(kb, r) .* conj(X(kb, d)) ./ abs(X(kb, d)).^2;
            h = zeros(L, 1); h(kb) = H;
            [~, i0] = max(abs(ifft(h)));
            n0 = i0 - 1;                                   % integer delay (mod L)
            Hr = H .* exp(2j*pi*k*n0/L);
            w = abs(Hr).^2;
            ph = unwrap(angle(Hr .* conj(sum(w .* Hr) / sum(w))));
            sw = sqrt(w);
            coef = (A .* sw) \ (ph .* sw);
            frac = -coef(1) * L / (2*pi);
            tau = mod(n0 + frac, L);
            g = mean(H .* exp(2j*pi*k*tau/L));
            resid = ph - A*coef;
            est.delay(r, d) = tau;
            est.gain_db(r, d) = 20*log10(abs(g) + 1e-300);
            est.phase_deg(r, d) = rad2deg(angle(g));
            est.fit_rms_rad(r, d) = sqrt(sum(w .* resid.^2) / sum(w));
            if ~isempty(noise_per_bin)
                est.snr_db(r, d) = 10*log10(sum(abs(Y(kb, r)).^2) / sum(noise_per_bin(kb, r)));
            else
                est.snr_db(r, d) = NaN;
            end
        end
    end
    est.periods = K;
end
