import unittest

import numpy as np

from src.eye_presence import EyePresence, PresenceSettings


ROI = (24, 24, 64, 56)


def eye_frames():
    rng = np.random.default_rng(7)
    opened = rng.integers(30, 200, (32, 40), dtype=np.uint8)
    closed = opened.copy()
    closed[8:24, 10:30] = rng.integers(30, 200, (16, 20), dtype=np.uint8)
    return frame_with_eye(opened), frame_with_eye(closed)


def frame_with_eye(patch, dx=0, dy=0):
    frame = np.full((80, 100, 3), 110, dtype=np.uint8)
    frame[24 + dy:56 + dy, 24 + dx:64 + dx] = patch[..., None]
    return frame


class EyePresenceTests(unittest.TestCase):
    def setUp(self):
        self.presence = EyePresence(ROI)
        self.opened, self.closed = eye_frames()
        self.absent = np.full_like(self.opened, 110)

    def calibrate(self):
        self.assertTrue(self.presence.capture(self.opened))
        self.assertTrue(self.presence.capture(self.closed))

    def test_calibration_rejects_flat_and_misaligned_references(self):
        self.assertFalse(self.presence.capture(self.absent))
        self.assertTrue(self.presence.capture(self.opened))
        shifted = frame_with_eye(self.closed[24:56, 24:64, 0], dx=6)
        self.assertFalse(self.presence.capture(shifted))
        self.assertTrue(self.presence.capture(self.closed))

    def test_aligns_translated_crop_and_accepts_closed_eye(self):
        self.calibrate()
        self.presence.observe(self.opened)
        self.assertEqual(self.presence.observe(self.closed).box, ROI)
        shifted = frame_with_eye(self.opened[24:56, 24:64, 0], dx=4, dy=-3)
        result = self.presence.observe(shifted)
        self.assertEqual(result.box, (28, 21, 68, 53))
        self.assertGreater(result.open_score, 0.99)

    def test_rejection_is_immediate_and_recovery_requires_consecutive_matches(self):
        self.calibrate()
        self.presence.observe(self.opened)
        self.assertEqual(self.presence.observe(self.opened).box, ROI)
        self.assertIsNone(self.presence.observe(self.absent).box)
        self.assertIsNone(self.presence.observe(self.closed).box)
        self.assertIsNone(self.presence.observe(self.absent).box)
        self.assertIsNone(self.presence.observe(self.closed).box)
        self.assertEqual(self.presence.observe(self.closed).box, ROI)

    def test_calibration_owns_copies_and_invalidates_on_roi_change(self):
        saved = self.opened.copy()
        self.calibrate()
        self.opened.fill(0)
        self.presence.observe(saved)
        self.assertEqual(self.presence.observe(saved).box, ROI)
        self.presence.set_roi((25, 24, 65, 56))
        self.assertIsNone(self.presence.observe(saved).box)
        self.assertFalse(self.presence.calibrated)

    def test_thresholds_are_validated(self):
        with self.assertRaises(ValueError):
            PresenceSettings(open_threshold=float('nan'))

    def test_rejects_textured_non_eye_and_match_outside_search_window(self):
        self.calibrate()
        noise = np.random.default_rng(8).integers(0, 255, self.opened.shape, dtype=np.uint8)
        distant = frame_with_eye(self.opened[24:56, 24:64, 0], dx=22)
        for frame in (noise, distant):
            with self.subTest(frame=frame.shape):
                result = self.presence.observe(frame)
                self.assertIsNone(result.box)
                self.assertEqual(result.reason, "Below matching thresholds")

    def test_ambiguous_match_at_distinct_locations_is_rejected(self):
        rng = np.random.default_rng(12)
        tile = rng.integers(0, 255, (32, 8), dtype=np.uint8)
        self.assertTrue(self.presence.capture(frame_with_eye(np.tile(tile, (1, 5)))))
        closed = np.tile(tile, (1, 5))
        closed[8:24, 10:30] = 100
        self.assertTrue(self.presence.capture(frame_with_eye(closed)))
        frame = np.full_like(self.opened, 110)
        frame[24:56, 16:72] = np.tile(tile, (1, 7))[..., None]
        result = self.presence.observe(frame)
        self.assertIsNone(result.box)
        self.assertGreater(result.open_score, 0.99)
        self.assertEqual(result.reason, "Ambiguous match location")

    def test_similar_scores_at_the_same_location_are_accepted(self):
        self.calibrate()
        middle = self.opened.copy()
        middle[24:56, 24:64] = ((self.opened[24:56, 24:64].astype(float)
                                + self.closed[24:56, 24:64]) / 2).astype(np.uint8)
        self.presence.observe(middle)
        result = self.presence.observe(middle)
        self.assertAlmostEqual(result.open_score, result.closed_score, delta=0.05)
        self.assertEqual(result.box, ROI)

    def test_pause_and_recalibration_require_new_valid_observations(self):
        self.calibrate()
        self.presence.observe(self.opened)
        self.assertEqual(self.presence.observe(self.opened).box, ROI)
        self.presence.toggle_pause()
        self.assertEqual(self.presence.observe(self.opened).reason, "Paused")
        self.presence.toggle_pause()
        self.assertIsNone(self.presence.observe(self.opened).box)
        self.presence.reset()
        self.assertEqual(self.presence.calibration_status, "CAPTURE OPEN")
        self.calibrate()
        self.assertIsNone(self.presence.observe(self.opened).box)
        self.assertEqual(self.presence.observe(self.opened).box, ROI)
