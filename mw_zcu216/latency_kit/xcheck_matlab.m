function xcheck_matlab(d)
%XCHECK_MATLAB  Compare the MATLAB waveform and estimator with the Python ones (files of xcheck_export.py).
    dims = sscanf(fileread(fullfile(d, 'dims.txt')), '%d');
    L = dims(1); n = dims(2); N = dims(3);
    rdc = @(f, r, c) reshape(complex_from(fread(fopen_r(fullfile(d, f)), inf, 'float64', 0, 'l')), r, c);
    tx = rdc('tx.bin', L, n);
    rx = rdc('rx.bin', N, n);
    f = fopen_r(fullfile(d, 'py_est.bin')); pe = fread(f, inf, 'float64', 0, 'l'); fclose(f);
    pe = reshape(pe, n*n, 5);
    fclose('all');
    txm = loopback_latency_waveform(L, n);
    fprintf('waveform: max |MATLAB - Python| = %.3g (peak 0.7)\n', max(abs(txm(:) - tx(:))));
    est = loopback_latency_estimate(rx, tx);
    fields = {'delay', 'gain_db', 'phase_deg', 'snr_db', 'fit_rms_rad'};
    worst = 0;
    [~, best] = max(est.gain_db, [], 1);
    main = sub2ind([n n], best, 1:n);          % the loopback pairs; the others are noise
    for i = 1:numel(fields)
        pm = reshape(pe(:, i), n, n).';        % Python wrote (rx, tx) row-major
        dm = est.(fields{i}) - pm;
        if strcmp(fields{i}, 'phase_deg'), dm = mod(dm + 180, 360) - 180; end
        fprintf('%-12s max |MATLAB - Python|: loopback pairs %.3g, all pairs %.3g\n', fields{i}, ...
            max(abs(dm(main))), max(abs(dm(:))));
        worst = max(worst, max(abs(dm(main))));
    end
    for dd = 1:n
        fprintf('ml DAC%d->ADC%d: delay %.6f  gain %.4f dB  phase %.4f  snr %.2f dB\n', dd-1, best(dd)-1, ...
            est.delay(best(dd), dd), est.gain_db(best(dd), dd), est.phase_deg(best(dd), dd), est.snr_db(best(dd), dd));
    end
    if worst < 1e-9, disp('XCHECK PASS'); else, disp('XCHECK FAIL'); end
end

function z = complex_from(v)
    z = v(1:2:end) + 1j*v(2:2:end);
end

function f = fopen_r(p)
    f = fopen(p, 'r');
    assert(f > 0, 'cannot open %s', p);
end
