# HW-RFMC-XM650 loopback card on the ZCU216: reference notes

The XM650 is AMD/Xilinx's "FastNet main RF loopback card". It plugs onto the two RFMC 2.0 connectors of the ZCU216
and wires each of the 16 DAC channels back to one ADC channel. There are no cables to choose: the pairs are fixed
by the card. These notes were taken from its schematic for our own use (W5 fixed-latency tests, later runtime-app
self-tests and RF front-end work).

**Source:** schematic HW-XM650, document 038-05009-01 rev A03 (13 Dec 2019, 8 sheets), in AMD's
`xm650-schematic-xtp631.zip` (XTP631). The band comes from AMD's wiki page "XM650, XM655, and CLK104 Add-On Cards
Hardware Description". The PDF is not copied into this repository because Xilinx's notice in it does not allow
redistribution; get it from AMD (local copy: `Downloads\xm650-schematic-xtp631_cluster\`). Read on 2026-12-11.

## XM650 or XM655?

**Our card is the XM650** (user, 2026-12-25: it has no RF connectors). This page is only for that card. From UG1390 v1.2, appendix C, and the XM655 schematic
(HW-XM655, sheets 3 and 5):

| | XM650 | XM655 |
|---|---|---|
| Printed name | HW-XM650 | HW-XM655 |
| Size | 250 x 67 mm, narrow | 250 x 124 mm, about twice as wide |
| RF connectors | none | many: SMA and CoreHC2 |
| Loops | all 16, fixed on the card, no cables | none without cables: the cables decide |
| Band | 4.4-5.0 GHz | baluns for 10 MHz-1 GHz, 1-4 GHz, 4-5 GHz and 5-6 GHz, two ADC and two DAC each; all channels also without balun on CoreHC2 |
| 3.35 GHz radar set-up | strongly attenuated | possible with cables through the 1-4 GHz baluns, two TX and two RX |

## What one loop is

```
DAC pins (100 ohm diff.) -> balun -> filter -> 50 ohm line, inner layers -> filter -> balun -> ADC pins (100 ohm diff.)
```

- **Parts:** each loop has two baluns, Murata LDB184G7BAAFA065, and two band-pass filters, Murata LFB184G70CT6F122.
  That makes 32 of each on the card (sheets 3-6).
- **Band:** N79, **4.4-5.0 GHz**, centre 4.7 GHz (AMD wiki). Signals outside the band are strongly attenuated. The
  attenuation at our frequencies has not been measured yet.
- **Routing:** on inner layers L2 and L4, lengths matched (sheet 2). The centre of the card has de-embedding traces.
- **Test coupon:** J56, a Carlisle CoreHC2 with 6-inch L2 and L4 lines (sheet 6). It can be used to measure the line
  loss.

The loop adds an analog delay: line, filters and baluns. That delay is constant, but the filters' group delay
depends on frequency. So DAC->ADC delays may be compared only at the same mixer frequency.

## Which DAC loops to which ADC

The DAC side is sheets 5-6 and the ADC side sheets 3-4. Each DAC filter's single-ended side carries the name of the
ADC net it reaches. The rule is: **DAC tile 228+t, channel c -> ADC tile 227-t, channel (c+2) mod 4**.

| DAC (tile ch, RFDC idx) | XM650 J55 pins P / N | ADC (tile ch, RFDC idx) | XM650 J49 pins P / N | DataLogging positions DAC -> ADC |
|---|---|---|---|---|
| 228 ch0 (DAC 0) | G49 / F49 | 227 ch2 (ADC 14) | G5 / F5 | 1 -> 7 |
| 228 ch1 (DAC 1) | C46 / B46 | 227 ch3 (ADC 15) | C2 / B2 | 2 -> 8 |
| 228 ch2 (DAC 2) | G44 / F44 | 227 ch0 (ADC 12) | G10 / F10 | 3 -> 5 |
| 228 ch3 (DAC 3) | C41 / B41 | 227 ch1 (ADC 13) | C7 / B7 | 4 -> 6 |
| 229 ch0 (DAC 4) | G39 / F39 | 226 ch2 (ADC 10) | G15 / F15 | 5 -> 3 |
| 229 ch1 (DAC 5) | C36 / B36 | 226 ch3 (ADC 11) | C12 / B12 | 6 -> 4 |
| 229 ch2 (DAC 6) | G34 / F34 | 226 ch0 (ADC 8) | G20 / F20 | 7 -> 1 |
| 229 ch3 (DAC 7) | C31 / B31 | 226 ch1 (ADC 9) | C17 / B17 | 8 -> 2 |
| 230 ch0 (DAC 8) | G29 / F29 | 225 ch2 (ADC 6) | G25 / F25 | not used |
| 230 ch1 (DAC 9) | C26 / B26 | 225 ch3 (ADC 7) | C22 / B22 | not used |
| 230 ch2 (DAC 10) | G24 / F24 | 225 ch0 (ADC 4) | G30 / F30 | not used |
| 230 ch3 (DAC 11) | C21 / B21 | 225 ch1 (ADC 5) | C27 / B27 | not used |
| 231 ch0 (DAC 12) | G19 / F19 | 224 ch2 (ADC 2) | G35 / F35 | not used |
| 231 ch1 (DAC 13) | C16 / B16 | 224 ch3 (ADC 3) | C32 / B32 | not used |
| 231 ch2 (DAC 14) | G14 / F14 | 224 ch0 (ADC 0) | G40 / F40 | not used |
| 231 ch3 (DAC 15) | C11 / B11 | 224 ch1 (ADC 1) | C37 / B37 | not used |

- **RFDC index:** DAC 0..15 are tiles 228..231 and ADC 0..15 are tiles 224..227, four channels per tile, as in
  `PLAT.*.ChannelAssignment`.
- **Pins:** these are the pins of the XM650's own connectors, J49 (ADC side) and J55 (DAC side), both Samtec LPAM
  8x50 (sheets 7-8). On both connectors, P is on rows C/G and N on rows B/F.
- **DataLogging positions:** the DataLogging / radar platform `RFDC_IF16Ch_2DDR_RAM_RF60G` drives DAC 0..7 as
  positions 1..8 and records ADC 8..15 as positions 1..8. All 8 of its loops are therefore on the card, and DAC
  positions 1..8 reach ADC positions **7, 8, 5, 6, 3, 4, 1, 2**.

### The radar image (window_if, 4T4R)

From `hdlworkflow_build_window_if.m` (TX1..TX4 on DAC 6, 4, 2, 0; RX1..RX4 on ADC 14, 12, 10, 8) and the table above. Not
measured yet. Four of the 16 pairs have a loop, the other twelve have none:

| Radar TX | DAC idx | ADC idx | Radar RX |
|---|---|---|---|
| TX1 | 6 | 8 | RX4 |
| TX2 | 4 | 10 | RX3 |
| TX3 | 2 | 12 | RX2 |
| TX4 | 0 | 14 | RX1 |

## The rest of the card

These were not checked pin by pin.

- **Digital I/O:** DACIO_00..15 on headers J44/J48 and ADCIO_00..15 on J21/J23 (sheets 4 and 6), also routed to
  the RFMC connectors.
- **I2C:** RFMC_2_0_I2C_SCL/SDA on J49 (sheet 7).
- **Supplies from the ZCU216:** UTIL_3V3, UTIL_5V0, VADJ_ADC/VADJ_DAC, VCC12_SW and DAC_AVTT_BUS.
- **Common-mode pins:** the ADC VCM01_22x/VCM23_22x pins are brought out.

## Using it for latency tests (W5)

The test kit is `loopback_latency_run.m` / `.py` in the W5 scratch folder. It checks the measured pairing against
the table above (`xm650_adc_for_dac`).

- **The radar IF, 3.35 GHz, is outside the card's band.** Measure there for the radar's own setup if the signal is
  strong enough. Measure in band at **4.65 GHz** (`'MixerGHz', 4.65`).
- **Nyquist zones.** `hw_interface.setup_rfdc` in lib-prime-radar works out each Nyquist zone setting from RefClk/2
  (122.88 MHz) instead of Fs/2. The radar sets up the RFDC through it: `run_ofdm_radar_hw` -> `reconfig_rfdc` ->
  `APP.RFDC.hw_setup` -> `setup_rfdc`. (`HDL_IP_setup_rfsoc.m` is HDL Coder's template and is not called.)
  - **4.65 GHz:** the settings match the parity of the signal's zone on both the DAC (zone 2) and the ADC (zone 4).
  - **3.35 GHz:** the ADC gets an even setting, but the signal is in zone 3 (odd).
  - In the 2020.2 driver, `XRFdc_SetMixerSettings` (`xrfdc_mixer.c` 269-284) folds an NCO frequency outside ±Fs/2
    and negates it when the zone setting is even. At 3.35 GHz the zone setting therefore picks the mixer sign on
    both converters.
  - Whether this gives a normal or an inverted spectrum depends on the NCO sign convention and on the order in which
    zone and mixer are applied. It is measured, not assumed. The radar's real captures process correctly, so the
    orientation they get is the one the processing expects.
  - The kit measures both the recorded signal and its conjugate and reports `spectrum normal | inverted`. Nothing in
    the radar setup changes because of it without agreement and a check against a known radar capture.
