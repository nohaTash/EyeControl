import unittest
import cv2
import numpy as np
from src.laptop_eye_presence import LaptopEyePresence

BOX = (0, 0, 64, 64)

class LaptopPresenceTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(12)
        self.opened = rng.integers(30, 220, (64, 64, 3), dtype=np.uint8)
        self.closed = self.opened.copy()
        self.closed[20:44, 16:48] = 100
        self.absent = np.full_like(self.opened, 120)
        self.p = LaptopEyePresence()

    def calibrate(self):
        self.assertTrue(self.p.capture(self.opened, BOX))
        self.assertTrue(self.p.capture(self.closed, BOX))

    def test_uncalibrated(self):
        self.assertIsNone(self.p.observe(self.opened, BOX).box)

    def test_open_and_closed(self):
        self.calibrate()
        self.assertIsNone(self.p.observe(self.opened, BOX).box)
        self.assertEqual(self.p.observe(self.closed, BOX).box, BOX)

    def test_absence_and_recovery(self):
        self.calibrate()
        self.p.observe(self.opened, BOX)
        self.assertEqual(self.p.observe(self.opened, BOX).box, BOX)
        self.assertIsNone(self.p.observe(self.absent, BOX).box)
        self.assertIsNone(self.p.observe(self.opened, BOX).box)
        self.assertEqual(self.p.observe(self.opened, BOX).box, BOX)

    def test_missing_roi_resets_recovery(self):
        self.calibrate()
        self.p.observe(self.opened, BOX)
        self.p.observe(self.opened, BOX)
        self.assertIsNone(self.p.observe(self.opened, None).box)
        self.assertIsNone(self.p.observe(self.opened, BOX).box)

    def test_moving_scaled_roi(self):
        self.calibrate()
        frame = np.zeros((160, 160, 3), dtype=np.uint8)
        frame[20:148, 10:138] = cv2.resize(self.opened, (128, 128), interpolation=cv2.INTER_NEAREST)
        box = (10, 20, 138, 148)
        self.p.observe(frame, box)
        self.assertEqual(self.p.observe(frame, box).box, box)

    def test_reset(self):
        self.calibrate()
        self.p.reset()
        self.assertFalse(self.p.matcher.calibrated)
        self.assertIsNone(self.p.observe(self.opened, BOX).box)

    def test_invalid_capture(self):
        self.assertFalse(self.p.capture(self.opened, None))
        self.assertFalse(self.p.capture(self.absent, BOX))
