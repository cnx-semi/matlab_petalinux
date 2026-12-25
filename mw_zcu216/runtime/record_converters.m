function record_converters(GHz, address)
% Sends the radar's converter set-up to record_converters.py (no board): hw_interface.setup_rfdc with the numbers of the
% 491.52 MS/s radar image (2 samples per clock) and both mixers at GHz. The project's files are not changed.
repo = getenv('OFDM_RADAR_REPO');
if isempty(repo), repo = 'C:\Work\PrimeRadar\GitHub\ofdm_radar-adi_rffe_38ghz_if32'; end
back = cd(repo); c = onCleanup(@() cd(back));
if exist('startup.m', 'file'), try, startup; catch e, disp(e.message); end, end
if ~exist('model_init', 'file'), addpath(fullfile(repo, 'OFDM_Radar_ADI_RFFE_HW')); end
model_init;
APP.RFDC.ADC.IQMixerFreq_GHz = GHz;
APP.RFDC.DAC.IQMixerFreq_GHz = GHz;
fprintf('ADC %g MS/s / %d, DAC %g MS/s / %d, %d samples per clock, mixers %g GHz\n', APP.RFDC.ADC.Fs_MHz, APP.RFDC.ADC.Decimation, ...
    APP.RFDC.DAC.Fs_MHz, APP.RFDC.DAC.Interpolation, APP.RFDC.ADC.SamplePerClk, GHz);
hw_interface.setup_rfdc(APP.RFDC, address);
end
