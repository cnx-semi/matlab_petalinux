#!/usr/bin/env python3
"""Do the checks of loopback_checks.py find what is wrong? Each fault is put into the fake board, one after the other. Needs numpy."""
import argparse
import os
import tempfile
import threading
import time
import unittest

import hw_fake
import loopback_checks as lc
from radar_runtime import Runtime


class Faults(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="radar_checks_")
        self.hw = hw_fake.FakeHw()
        self.r = Runtime(self.hw, hw_fake.make_folder(tempfile.mkdtemp(prefix="radar_fake_")), "127.0.0.1", (0, 0), None)
        self.a = argparse.Namespace(profile="loopback", gain=8, out=self.dir, label="t", minutes=0.05, pause=1.0)
        self.b = lc.Board("127.0.0.1", *self.r.ports)
        self.b.set_up("loopback")

    def tearDown(self):
        self.r.close()

    def test_wrong_pairs(self):
        self.assertTrue(lc.check_2(self.b, self.a)[0])
        self.hw.pairs = (3, 2, 0, 1)
        with self.assertRaises(RuntimeError):                # loops that are not where the card has them
            self.assertFalse(lc.check_2(self.b, self.a)[0])
            raise RuntimeError

    def test_wrong_zone(self):
        self.assertTrue(lc.check_0(self.b, self.a)[0])
        self.hw.converters["dac_zone"] = 1
        ok, text, _ = lc.check_0(self.b, self.a)            # the settings still say 2: the signal itself shows it
        self.assertIs(ok, False)
        self.assertIn("upper band edge", text)
        self.b.set_up("loopback")
        self.assertIn("dac_zone = [1]", lc.check_0(self.b, self.a)[1])

    def test_transmitter_goes_on(self):
        self.hw.leak = True
        self.assertIs(lc.check_8(self.b, self.a)[0], False)

    def test_mirrored(self):
        self.assertIn("normal", lc.check_3(self.b, self.a)[1])
        self.hw.mirrored = True
        ok, text, _ = lc.check_3(self.b, self.a)
        self.assertTrue(ok)                                  # one direction for all is what is asked
        self.assertIn("mirrored", text)

    def test_delay_moves(self):
        self.assertIsNone(lc.check_4(self.b, self.a)[0])
        self.hw.shift = 0.15
        ok, text, _ = lc.check_4(self.b, self.a)
        self.assertIs(ok, False)
        self.assertIn("0.150", text)

    def test_five_power_cycles(self):
        for k in range(5):
            self.r.boot_id = "boot%d" % k
            ok = lc.check_4(self.b, self.a)[0]
            self.assertIs(ok, None if k < 4 else True)

    def test_clipping(self):
        old, lc.GAINS = lc.GAINS, (8, 16, 255)               # 255 is far too high for the DAC
        try:
            ok, text, more = lc.check_1(self.b, self.a)
        finally:
            lc.GAINS = old
        self.assertIs(ok, False)
        self.assertEqual(self.a.gain, 16)                    # the last good one stays in use

    def test_lost_and_damaged_frames(self):
        self.assertIsNone(lc.check_7(self.b, self.a)[0])
        for fault, n in (("chip_drop", 2), ("damage", 1)):
            self.hw.faults[fault] = n
            self.assertIs(lc.check_7(self.b, self.a)[0], False, fault)
        self.hw.faults["err_flags"] = 1
        self.assertIs(lc.check_7(self.b, self.a)[0], False)

    def test_uncounted_loss(self):
        self.assertTrue(lc.check_8(self.b, self.a)[0])
        real, n = self.r._put, []

        def put(b, always=False):                            # throws one frame away without telling
            n.append(1)
            if len(n) == 5:
                return True
            return real(b, always)
        self.r._put = put
        self.assertIs(lc.check_8(self.b, self.a)[0], False)

    def test_stage_accepted(self):
        self.assertTrue(lc.check_9(self.b, self.a)[0])
        self.r.stage = True
        self.assertIs(lc.check_9(self.b, self.a)[0], False)


if __name__ == "__main__":
    unittest.main()
