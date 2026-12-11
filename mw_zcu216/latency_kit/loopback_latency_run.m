function R = loopback_latency_run(varargin)
%LOOPBACK_LATENCY_RUN  DAC->ADC loopback latency with the DataLogging capture design (W5: fixed MTS latency).
%
%   R = loopback_latency_run('Label','pc01_target-1', 'Syncs',3, 'Captures',2)   % on the board
%   R = loopback_latency_run('Mode','dryrun')                                     % offline, no board
%
% Uses the functions of ofdm_radar-adi_rffe_38ghz_if32 and lib-prime-radar as they are (nothing there is edited):
%   one "sync"    = hw_interface.setup_rfdc, as reconfig_rfdc does it: soc.RFDataConverter setup, applyConfiguration,
%                   then MTS (enableMTS -> rftool "MultiConverter_Sync <type> -1 15"; the CNX rftool replaces -1 by
%                   the target of /mnt/mts_target.txt when there is one, and logs every sync to /mnt/mts_log.txt)
%   one "capture" = TX test waveform -> RAM (read back and compared), sig_record.repeat_transmit_record (TX loops
%                   from RAM; one DDR record starts at RAM read address 0 + RecordMemDelay), DDR -> host,
%                   delay/gain/phase of every (ADC position, DAC position) pair (loopback_latency_estimate).
% The TX waveform puts a different Zadoff-Chu code on each of the 8 DAC positions (loopback_latency_waveform),
% so the loopback card's pairing is found from the data. Delay unit: samples at 491.52 MS/s, mod L.
%
% Options (name/value):
%   Mode        'hardware' (default) | 'dryrun' (synthetic loopback through the real DMA packing functions;
%               also writes the Python test vectors and platform_params.json)
%   IP          board address (default: global_config fpga_ip_addr, as model_init gives it)
%   RftoolIP    address for soc.RFDataConverter only (default = IP; '127.0.0.1' to go through rftool_proxy.py)
%   Syncs       number of RFDC setups + MTS in this run (default 1)
%   Captures    captures after each sync (default 2)
%   L           waveform period in samples per channel (default 4096, a multiple of 2048)
%   Periods     periods recorded (default 16)
%   Scale       TX peak / DAC full scale (default 0.7; the radar uses 0.95)
%   RecordMemDelay  RAM addresses (2 samples each) between the TX start and the record trigger (default 0)
%   Label       free text for the log, e.g. 'pc03_target-1' (power cycle 3, no fixed target)
%   OutDir      where latency_log.csv and the .mat files go (default: runs\ next to this file)
%   BoardLog    true (default): after each sync read boot_id and the last /mnt/mts_log.txt lines over SSH
%               (zynqrfsocnetwork, MATLAB's root login), for the log
%   MixerGHz    DAC and ADC mixer frequency [GHz] for this run (default: model_init's, 3.35 GHz, the radar IF).
%               The XM650 loopback card passes 4.4-5.0 GHz only (N79 filters): 4.65 GHz is in its band, and
%               setup_rfdc's Nyquist zone rule (from RefClk/2 = 122.88 MHz) gives both converters the right parity
%               there. Only this run's APP copy is changed.
%   DryrunInverted  dry run with the spectrum inverted on the way (test of the check below)
%
% Every capture is estimated as recorded and conjugated: a spectrum inverted once on the way (one Nyquist zone of
% the wrong parity flips that mixer's sign) shows as 'inverted'. Pairs are compared with the XM650 card's wiring.
%
% Results: <OutDir>\latency_log.csv (one line per DAC position per capture: its strongest ADC position), shared
% with loopback_latency_run.py; <OutDir>\<Label>_<time>.mat (settings, MTS reports, estimates, raw captures).

p = inputParser;
p.addParameter('Mode', 'hardware', @(s) any(strcmpi(s, {'hardware', 'dryrun'})));
p.addParameter('IP', '');
p.addParameter('RftoolIP', '');
p.addParameter('Syncs', 1);
p.addParameter('Captures', 2);
p.addParameter('L', 4096);
p.addParameter('Periods', 16);
p.addParameter('Scale', 0.7);
p.addParameter('RecordMemDelay', 0);
p.addParameter('Label', '');
p.addParameter('OutDir', fullfile(fileparts(mfilename('fullpath')), 'runs'));
p.addParameter('BoardLog', true);
p.addParameter('MixerGHz', []);
p.addParameter('DryrunInverted', false);
p.parse(varargin{:});
o = p.Results;
hw = strcmpi(o.Mode, 'hardware');
assert(mod(o.L, 2048) == 0, 'L must be a multiple of 2048 samples (one DMA write frame per channel)');

%% Paths and platform parameters (model_init: PLAT, APP; nothing on the board)
here = fileparts(mfilename('fullpath'));
REPO = getenv('OFDM_RADAR_REPO');                % the DataLogging / radar project (ofdm_radar-adi_rffe_38ghz_if32)
if isempty(REPO), REPO = 'C:\Work\PrimeRadar\GitHub\ofdm_radar-adi_rffe_38ghz_if32'; end
addpath(here);
back = cd(REPO);                               % model_init needs global_config.m of the project root
restoreDir = onCleanup(@() cd(back));
if ~exist('model_init', 'file') || ~exist('zadoff_chu_sequence', 'file')
    run(fullfile(REPO, 'startup.m'));
end
model_init;                                    % PLAT, APP, SIM in this function's workspace
if isempty(o.IP), o.IP = APP.FPGAIPAddress; end
if isempty(o.RftoolIP), o.RftoolIP = o.IP; end
APP.FPGAIPAddress = o.IP;
exportPython = ~hw && ~o.DryrunInverted && isempty(o.MixerGHz);   % test vectors only from the plain dry run
if ~isempty(o.MixerGHz)                        % this run's APP copy only; model_init's file is unchanged
    APP.RFDC.ADC.IQMixerFreq_GHz = o.MixerGHz;
    APP.RFDC.DAC.IQMixerFreq_GHz = o.MixerGHz;
end
o.MixerGHz = APP.RFDC.DAC.IQMixerFreq_GHz;
SWInt = hw_interface_init(PLAT, 512, 512);     % cfg.ddr_wr_framelen / ddr_rd_framelen of radar_config
nDAC = PLAT.DAC.ChannelNum; nADC = PLAT.ADC.ChannelNum;
xm650 = local_xm650_positions(PLAT);           % ADC position the XM650 card wires to each DAC position
rx_len = ceil(o.L * o.Periods / 2048) * 2048;
if ~exist(o.OutDir, 'dir'), mkdir(o.OutDir); end
stamp = datestr(now, 'yyyymmdd_HHMMSS');
fprintf('\n=== loopback latency: %s, board %s (rftool via %s), %d sync(s) x %d capture(s), L=%d, %d periods\n', ...
    o.Mode, o.IP, o.RftoolIP, o.Syncs, o.Captures, o.L, o.Periods);
fprintf('    mixer %g GHz (DAC %g, ADC %g; the XM650 card passes 4.4-5.0 GHz)\n', o.MixerGHz, ...
    APP.RFDC.DAC.IQMixerFreq_GHz, APP.RFDC.ADC.IQMixerFreq_GHz);
local_zone_note(APP.RFDC);

%% Test waveform (same as loopback_latency.py make_waveform) and its quantized DAC form
x = loopback_latency_waveform(o.L, nDAC);
tx = signal_gen.quantize(x, PLAT.DAC.DataWidthPerSample, o.Scale);   % fi(1,16,0), L x nDAC
txd = double(tx);

R = struct('opts', o, 'ip', o.IP, 'tx', tx, 'syncs', []);
csv = fullfile(o.OutDir, 'latency_log.csv');

%% Hardware objects
if hw
    hw_interface.check_connection(o.IP);       % also sets the board address the fpga object uses
    hFPGA = fpga("Xilinx");
    hwgen_interface.reg_setup(hFPGA, SWInt.DMA.WrFrameLength, SWInt.DMA.RdFrameLength);
    cleanupHW = onCleanup(@() local_stop(hFPGA, SWInt));
else
    hFPGA = [];
end

for s = 1:o.Syncs
    %% RFDC setup + MTS
    S = struct('sync', s, 'time', datestr(now, 'yyyy-mm-dd HH:MM:SS'));
    if hw
        t0 = tic;
        [S.mts_dac_latency, S.mts_adc_latency, S.MTSStatus] = hw_interface.setup_rfdc(APP.RFDC, o.RftoolIP);
        S.setup_s = toc(t0);
        [S.boot_id, S.mts_log_tail] = local_board_log(o.IP, o.BoardLog);
    else
        S.mts_dac_latency = 0; S.mts_adc_latency = 0; S.MTSStatus = []; S.setup_s = 0;
        S.boot_id = 'dryrun'; S.mts_log_tail = '';
    end
    fprintf('--- sync %d: MTS report latency DAC %d, ADC %d (converter sample periods), boot %s\n', ...
        s, S.mts_dac_latency, S.mts_adc_latency, S.boot_id);

    %% TX waveform -> RAM, read back and compare
    if hw
        host_mem.write_txsig_to_mem(hFPGA, tx, PLAT, SWInt, SWInt.Ram, 0);
        tx_rb = host_mem.read_rxsig_from_mem(hFPGA, PLAT, SWInt, SWInt.Ram, 0, o.L, PLAT.DAC);
    else
        tx_rb = local_dma_roundtrip(tx, SWInt.DMA.WrFrameLength, PLAT.MM2S, PLAT.S2MM, nDAC);
    end
    assert(isequal(tx_rb, tx), 'TX readback from RAM differs from the waveform written');

    for c = 1:o.Captures
        %% Record and read
        t0 = tic;
        if hw
            sig_record.repeat_transmit_record(hFPGA, PLAT, SWInt.MemMux, o.RecordMemDelay, ...
                SWInt.Ram, 0, o.L, PLAT.DAC, SWInt.DDR, 0, rx_len, PLAT.ADC);
            [rx, ~] = host_mem.read_rxsig_from_mem(hFPGA, PLAT, SWInt, SWInt.DDR, 0, rx_len, PLAT.ADC);
        else
            rx = local_dryrun_loopback(txd, rx_len, nADC, s, c, xm650, o.DryrunInverted);
            rx = local_dma_roundtrip(rx, SWInt.DMA.RdFrameLength, PLAT.S2MM, PLAT.S2MM, nADC);
        end
        t_cap = toc(t0);
        rxd = double(rx);
        [est, spectrum, med] = local_estimate_either(rxd, txd);
        adc_peak = max(abs([real(rxd(:)); imag(rxd(:))])) / (2^(PLAT.ADC.DataWidthPerSample - 1));
        C = struct('capture', c, 'est', est, 'spectrum', spectrum, 'median_best_gain_db', med, ...
            'adc_peak_fs', adc_peak, 'seconds', t_cap, 'rx', rx);
        S.caps(c) = C;
        local_print(est, spectrum, med, xm650, adc_peak, s, c, t_cap);
        local_csv(csv, o, S, C, hw);
    end
    R.syncs = [R.syncs, S];
end

if exportPython
    local_export_python(here, PLAT, SWInt, APP, tx, R);
end
matfile = fullfile(o.OutDir, sprintf('%s_%s.mat', regexprep(char(o.Label), '\W', '_'), stamp));
save(matfile, 'R', '-v7.3');
fprintf('=== saved %s and %s\n', matfile, csv);
end

%% ------------------------------------------------------------------------------------------------------------
function local_stop(hFPGA, SWInt)
    try
        SWInt.DDR.WrRd.Stop(hFPGA);
        SWInt.Ram.WrRd.Stop(hFPGA);
        release(hFPGA);
    catch e
        warning('stop at the end: %s', e.message);
    end
end

function [boot_id, tail] = local_board_log(ip, enabled)
    boot_id = ''; tail = '';
    if ~enabled, return; end
    try
        z = zynqrfsocnetwork;
        z.IPAddress = ip;
        out = system(z, 'cat /proc/sys/kernel/random/boot_id; tail -n 2 /mnt/mts_log.txt 2>/dev/null');
        lines = splitlines(strtrim(out));
        boot_id = strtrim(lines{1});
        tail = strjoin(lines(2:end), newline);
    catch e
        warning('board log over SSH not read: %s', e.message);
    end
end

function y = local_dma_roundtrip(x, frame_len, MM2S, S2MM, nch)
% Dry run: pack the waveform into 64-bit DMA words with the real MM2S packer and unpack them with the real S2MM
% functions, as the RAM readback and the DDR read do on the board.
    F = axi_dma.assemble_txframe_sig(x, frame_len, MM2S);
    words = F.FrameBody(:);
    raw = axi_dma.rxframe_to_rawsample(words, S2MM);
    y = axi_dma.rawsample_to_sigarray(raw, true, nch);
end

function rx = local_dryrun_loopback(txd, N, nADC, s, c, xm650, inverted)
% Dry run: DAC position d -> ADC position xm650(d) (the XM650 card's wiring), delay 125.3 + 0.07 d (+0.5 per
% sync: a different MTS alignment), gain, phase, noise, 16-bit ADC; inverted: spectrum inverted on the way.
    L = size(txd, 1);
    rng(100 * s + c);
    k = [0:L/2-1, -L/2:-1].';
    rx = zeros(L, nADC);
    for d = 1:min(size(txd, 2), nADC)
        tau = 125.3 + 0.07 * (d - 1) + 0.5 * (s - 1);
        g = 0.3 * exp(1j * 2 * pi * d / 8);
        rx(:, xm650(d)) = g * ifft(fft(txd(:, d)) .* exp(-2j * pi * k * tau / L));
    end
    if inverted, rx = conj(rx); end
    rx = repmat(rx, ceil(N / L), 1);
    rx = rx(1:N, :) + 3 * (randn(N, nADC) + 1j * randn(N, nADC));
    rx = fi(rx, 1, 16, 0);
end

function pos = local_xm650_positions(PLAT)
% HW-RFMC-XM650 loopback card (Xilinx schematic 038-05009-01 rev A03, sheets 5-6): DAC tile 228+t channel c is wired
% to ADC tile 227-t channel mod(c+2, 4) (RFDC indices DAC 0..15 = tiles 228..231, ADC 0..15 = tiles 224..227).
% Returns, per DAC position of the design, the ADC position it loops to (0 if that ADC is not recorded).
    dac = PLAT.DAC.ChannelAssignment; adc = PLAT.ADC.ChannelAssignment;
    pos = zeros(1, numel(dac));
    for i = 1:numel(dac)
        a = (3 - floor(dac(i) / 4)) * 4 + mod(mod(dac(i), 4) + 2, 4);
        j = find(adc == a, 1);
        if ~isempty(j), pos(i) = j; end
    end
end

function local_zone_note(RFDC)
% setup_rfdc chooses each Nyquist zone setting (1 odd, 2 even) from ceil(f / (RefClkFreq_MHz/2)); the signal is in
% zone ceil(f / (Fs_MHz/2)). Different parity flips that converter's mixer sign: the spectrum arrives inverted.
    T = {'DAC', RFDC.DAC; 'ADC', RFDC.ADC};
    for i = 1:2
        X = T{i, 2};
        f = X.IQMixerFreq_GHz * 1e3;
        setting = 1 + (mod(ceil(f / (X.RefClkFreq_MHz / 2)), 2) == 0);
        zone = ceil(f / (X.Fs_MHz / 2));
        note = '';
        if mod(zone, 2) ~= mod(setting, 2)
            note = '  <- other parity: this setting picks the mixer sign (driver 2020.2), orientation to be measured';
        end
        fprintf('    %s: setup_rfdc sets Nyquist zone %d (%s), the signal at %g MHz is in zone %d%s\n', T{i, 1}, ...
            setting, ternary(setting == 2, 'even', 'odd'), f, zone, note);
    end
end

function [est, spectrum, med] = local_estimate_either(rxd, txd)
% Estimate of rx and of conj(rx) (as loopback_latency.py estimate_either): with the wrong one every pair's gain is
% about 10*log10(Nzc) ~ 35 dB lower. med = [normal, inverted] median over DAC positions of the best gain [dB].
    e0 = loopback_latency_estimate(rxd, txd);
    e1 = loopback_latency_estimate(conj(rxd), txd);
    med = [median(max(e0.gain_db, [], 1)), median(max(e1.gain_db, [], 1))];
    if med(2) > med(1) + 10
        est = e1; spectrum = 'inverted';
    else
        est = e0; spectrum = 'normal';
    end
end

function local_print(est, spectrum, med, xm650, adc_peak, s, c, t)
    [g, r] = max(est.gain_db, [], 1);
    gs = sort(est.gain_db, 1, 'descend');
    lead = gs(1, :) - gs(min(2, end), :);
    fprintf('    capture %d.%d (%.1f s), ADC peak %.2f FS%s, spectrum %s (median best gain: normal %.1f dB, inverted %.1f dB)\n', ...
        s, c, t, adc_peak, repmat(' <- near clipping', 1, adc_peak > 0.9), spectrum, med(1), med(2));
    fprintf('      DAC pos -> ADC pos   delay [samples]   gain [dB]   lead [dB]   phase [deg]   SNR [dB]   XM650\n');
    for d = 1:numel(r)
        if xm650(d) == r(d), card = 'ok'; elseif xm650(d) == 0, card = '-'; else, card = sprintf('expected %d', xm650(d)); end
        weak = est.snr_db(r(d), d) < 20 || lead(d) < 10;
        fprintf('      %7d -> %-7d   %14.4f   %9.2f   %9.1f   %11.2f   %8.1f   %s%s\n', d, r(d), est.delay(r(d), d), ...
            g(d), lead(d), est.phase_deg(r(d), d), est.snr_db(r(d), d), card, repmat('   (no loopback?)', 1, weak));
    end
end

function local_csv(csv, o, S, C, hw)
    newfile = ~exist(csv, 'file');
    f = fopen(csv, 'a');
    closer = onCleanup(@() fclose(f));
    if newfile
        fprintf(f, ['time,tool,mode,label,ip,boot_id,sync,capture,mts_dac_latency,mts_adc_latency,' ...
            'dac_pos,adc_pos,delay,delay_int,delay_frac,gain_db,phase_deg,snr_db,fit_rms_rad,adc_peak_fs,L,periods,' ...
            'mixer_ghz,spectrum\n']);
    end
    est = C.est;
    [~, r] = max(est.gain_db, [], 1);
    for d = 1:numel(r)
        tau = est.delay(r(d), d);
        fprintf(f, '%s,matlab,%s,%s,%s,%s,%d,%d,%d,%d,%d,%d,%.5f,%d,%.5f,%.3f,%.3f,%.1f,%.4f,%.3f,%d,%d,%.4f,%s\n', ...
            datestr(now, 'yyyy-mm-dd HH:MM:SS'), ternary(hw, 'hardware', 'dryrun'), o.Label, o.IP, S.boot_id, ...
            S.sync, C.capture, S.mts_dac_latency, S.mts_adc_latency, d, r(d), tau, round(tau), tau - round(tau), ...
            est.gain_db(r(d), d), est.phase_deg(r(d), d), est.snr_db(r(d), d), est.fit_rms_rad(r(d), d), ...
            C.adc_peak_fs, o.L, est.periods, o.MixerGHz, C.spectrum);
    end
end

function v = ternary(c, a, b)
    if c, v = a; else, v = b; end
end

function local_export_python(here, PLAT, SWInt, APP, tx, R)
% Platform numbers and bit-exact DMA test vectors for the Python port (dry run only).
    P.MM2S = local_fields(PLAT.MM2S, {'DataWidth', 'DataWidthPerSample', 'OutSamplePerClk', 'AppSamplePerClk'});
    P.S2MM = local_fields(PLAT.S2MM, {'DataWidth', 'DataWidthPerSample', 'OutSamplePerClk', 'AppSamplePerClk'});
    P.DDR = local_fields(PLAT.DDR, {'DataWidth', 'DataWidthPerSample', 'OutSamplePerClk', 'AppSamplePerClk', 'RedunNum'});
    P.RAMPlay = local_fields(PLAT.RAMPlay, {'AppSamplePerClk', 'RAMDepth'});
    P.DAC = local_fields(PLAT.DAC, {'ChannelNum', 'IQSampleNum', 'SamplePerClk', 'DataWidthPerSample', 'ChannelAssignment'});
    P.ADC = local_fields(PLAT.ADC, {'ChannelNum', 'IQSampleNum', 'SamplePerClk', 'DataWidthPerSample', 'ChannelAssignment'});
    P.SWInt.DDR = struct('MemDepth', SWInt.DDR.MemDepth, 'WrFrameLength', SWInt.DDR.Wr.FrameLength, 'RdFrameLength', SWInt.DDR.Rd.FrameLength);
    P.SWInt.Ram = struct('MemDepth', SWInt.Ram.MemDepth, 'WrFrameLength', SWInt.Ram.Wr.FrameLength, 'RdFrameLength', SWInt.Ram.Rd.FrameLength);
    P.SWInt.DMA = struct('WrFrameLength', SWInt.DMA.WrFrameLength, 'RdFrameLength', SWInt.DMA.RdFrameLength);
    rf = APP.RFDC;
    P.RFDC = struct('PLClkFreq_MHz', rf.PLClkFreq_MHz, 'MTSEnable', rf.MTSEnable, ...
        'ADC', local_fields(rf.ADC, {'Fs_MHz', 'Decimation', 'IQMixerEn', 'IQMixerFreq_GHz', 'RefClkSrc', 'RefClkFreq_MHz', 'SamplePerClk'}), ...
        'DAC', local_fields(rf.DAC, {'Fs_MHz', 'Interpolation', 'IQMixerEn', 'IQMixerFreq_GHz', 'RefClkSrc', 'RefClkFreq_MHz', 'InvSincFilterEn', 'OutputPower_uA', 'SamplePerClk'}));
    P.FPGAIPAddress = APP.FPGAIPAddress;
    d = fullfile(here, 'testvec');
    if ~exist(d, 'dir'), mkdir(d); end
    f = fopen(fullfile(here, 'platform_params.json'), 'w'); fprintf(f, '%s\n', jsonencode(P)); fclose(f);
    % TX: waveform (int16 I/Q per sample, column-major channels) and its MM2S words
    F = axi_dma.assemble_txframe_sig(tx, SWInt.DMA.WrFrameLength, PLAT.MM2S);
    local_bin(fullfile(d, 'tx_iq_int16.bin'), local_iq(tx));
    local_bin(fullfile(d, 'tx_words_u64.bin'), typecast(storedInteger(F.FrameBody(:)), 'uint8'));
    % RX: the first dry-run capture as S2MM words and as the unpacked waveform
    rx = R.syncs(1).caps(1).rx;
    G = axi_dma.assemble_txframe_sig(rx, SWInt.DMA.RdFrameLength, PLAT.S2MM);
    local_bin(fullfile(d, 'rx_words_u64.bin'), typecast(storedInteger(G.FrameBody(:)), 'uint8'));
    local_bin(fullfile(d, 'rx_iq_int16.bin'), local_iq(rx));
    est = R.syncs(1).caps(1).est;
    E = struct('delay', est.delay, 'gain_db', est.gain_db, 'phase_deg', est.phase_deg, 'snr_db', est.snr_db, ...
        'fit_rms_rad', est.fit_rms_rad, 'tx_shape', size(tx), 'rx_shape', size(rx), ...
        'tx_frames', size(F.FrameBody), 'rx_frames', size(G.FrameBody));
    f = fopen(fullfile(d, 'expected.json'), 'w'); fprintf(f, '%s\n', jsonencode(E)); fclose(f);
    fprintf('=== Python test vectors in %s, platform numbers in platform_params.json\n', d);
end

function s = local_fields(src, names)
    s = struct();
    for i = 1:numel(names)
        try
            v = src.(names{i});
            if isa(v, 'embedded.fi'), v = double(v); end
            s.(names{i}) = v;
        catch
            s.(names{i}) = [];
        end
    end
end

function b = local_iq(x)
    v = storedInteger(x);                              % int16, samples x channels (complex)
    b = reshape([real(v(:)).'; imag(v(:)).'], [], 1);  % I, Q interleaved, channel after channel
    b = typecast(int16(b), 'uint8');
end

function local_bin(path, bytes)
    f = fopen(path, 'w'); fwrite(f, bytes, 'uint8'); fclose(f);
end
