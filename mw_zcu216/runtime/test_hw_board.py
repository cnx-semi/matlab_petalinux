#!/usr/bin/env python3
"""The converter set-up of hw_board.py with the profiles of this folder, against the fake rftool of test_board_setup.py. No board:
registers, DMA, identity and temperature are NOT tested here."""
import os
import unittest

import hw_board
import test_board_setup as t
from radar_runtime import StepError

HERE = os.path.dirname(os.path.abspath(__file__))


class Converters(unittest.TestCase):
    def setUp(self):
        self.f = t.Fake()
        c, d = map(int, self.f.ports)
        self.old, self.sleep = hw_board.Rftool, hw_board.time.sleep
        hw_board.Rftool = lambda timeout=20.0: self.old("127.0.0.1", c, d, timeout)
        hw_board.time.sleep = lambda s: None
        self.hw = object.__new__(hw_board.BoardHw)
        self.p = dict(folder=os.path.join(HERE, "profiles", "loopback"), clock="clock.cfg", converters="converters.cfg", after_align="after_align.cfg", refclk_mhz=245.76, mts={},
                      expect=dict(dac_zone=2, adc_zone=2, adc_calibration=2, dac_inverse_sinc=0))

    def tearDown(self):
        hw_board.Rftool, hw_board.time.sleep = self.old, self.sleep

    def fails(self, code, f):
        with self.assertRaises(StepError) as e:
            f(self.p)
        self.assertEqual(e.exception.code, code)

    def test_order(self):
        self.assertTrue(self.hw.clock_ok(self.p))
        got = self.hw.set_converters(self.p)
        self.assertEqual({k: set(v) for k, v in got.items()}, dict(dac_zone={2}, adc_zone={2}, adc_calibration={2}, dac_inverse_sinc={0}))
        self.assertEqual(self.hw.align(self.p), dict(dac=[96, 100, 98, 102], adc=[96, 100, 98, 102]))
        s = [x for x in self.f.sent if x.split()[0] not in ("ClkBoardPresent", "rfclkReadReg") and not x.startswith("Get")]
        zone, mixer = ([i for i, x in enumerate(s) if x.startswith(k)] for k in ("SetNyquistZone", "SetMixer"))
        self.assertTrue(len(zone) == 32 and s.index(next(x for x in s if x.startswith("SetClk"))) < min(zone) and max(zone) < min(mixer))
        self.assertFalse([x for x in s if x.startswith("SetExt")])      # the clock is good: not touched
        sync = [i for i, x in enumerate(s) if x.startswith("Multi")]
        self.assertEqual([s[i] for i in sync], ["MultiConverter_Sync 1 -1 15", "MultiConverter_Sync 0 -1 15"])
        self.assertEqual(s[sync[0] - 1], "MTS_Sysref_Config 1 15 15")
        self.assertTrue(all(i < sync[0] for i, x in enumerate(s) if x.startswith("SetMixer")))
        self.assertEqual(s[sync[1] + 1:][0], "MTS_Sysref_Config 0 15 15")
        self.assertEqual((sum(x.startswith("ResetNCO") for x in s[sync[1]:]), s[-1]), (32, "MTS_Sysref_Config 1 15 15"))
        self.assertIn("SetMixerSettings 1 0 0 -265.200000 0.000000 3 2 0 2 1", s)       # DAC: 4650 - 4915.2
        self.assertIn("SetMixerSettings 0 3 3 265.200000 0.000000 3 2 0 3 1", s)        # ADC: -4650 + 2 x 2457.6

    def test_wrong_settings(self):
        self.p.update(folder=os.path.join(HERE, "profiles", "245.76"))         # MATLAB's own commands leave the zone of the image
        with self.assertRaisesRegex(StepError, "dac_zone is .1, 1"):
            self.hw.set_converters(self.p)
        del self.p["expect"]                                 # the radar profile: nothing is changed or refused, only read
        self.assertEqual(set(self.hw.set_converters(self.p)["dac_zone"]), {1})

    def test_target(self):
        self.p["mts"] = dict(dac=120, adc=120)
        self.f.target = 120
        self.hw.align(self.p)
        self.assertIn("MultiConverter_Sync 1 120 15", self.f.sent)
        self.f.target = 104
        self.fails("latency_wrong", self.hw.align)

    def test_faults(self):
        self.f.regs[0x183] = 4
        self.assertFalse(self.hw.clock_ok(self.p))
        self.fails("clock_not_locked", self.hw.set_clock)
        self.assertIn("SetExtpllClkRate 3 0 2", self.f.sent)
        self.f.tiles[3] = [1, 15, 6, 0, 0]
        self.fails("converter_failed", self.hw.set_converters)
        self.f.mts_status = 8
        self.fails("align_failed", self.hw.align)


if __name__ == "__main__":
    unittest.main()
