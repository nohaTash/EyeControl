import unittest

from src.blink_detector import BlinkDetector, BlinkEventKind, BlinkTiming
from src.eye_roi import EyeStatus


O, C, U = EyeStatus.OPEN, EyeStatus.CLOSED, EyeStatus.UNKNOWN


class BlinkDetectorTests(unittest.TestCase):
    def setUp(self):
        self.detector = BlinkDetector()
        self.update = self.detector.update

    def feed(self, *samples):
        return [event for time, state in samples
                if (event := self.update(state, time)) is not None]

    def test_single_blink(self):
        events = self.feed((0, O), (30, O), (50, C), (85, C), (125, O), (160, O))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].kind, BlinkEventKind.BLINK)
        self.assertEqual(events[0].duration_ms, 75)
        self.assertEqual(self.detector.last_blink_timestamp_ms, 125)
        self.assertIsNone(self.detector.inter_blink_interval_ms)

    def test_multiple_and_rapid_blinks(self):
        events = self.feed((0, O), (30, O), (40, C), (70, C), (105, O), (135, O),
                           (140, C), (175, C), (210, O), (240, O))
        self.assertEqual([event.duration_ms for event in events], [65, 70])
        self.assertEqual(self.detector.blink_count, 2)
        self.assertEqual(self.detector.inter_blink_interval_ms, 105)
        self.assertEqual(self.detector.last_blink_duration_ms, 70)

    def test_sustained_closure_and_no_duplicate_counting(self):
        self.assertEqual(self.feed((0, O), (30, O), (50, C), (85, C), (200, C),
                                   (320, C), (440, C), (550, C)), [])
        self.assertEqual(self.detector.current_closure_ms, 500)
        self.assertEqual(self.detector.blink_count, 0)
        events = self.feed((580, O), (615, O), (650, O), (685, O))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0].kind, BlinkEventKind.PROLONGED_CLOSURE)
        self.assertEqual(events[0].duration_ms, 530)
        self.assertEqual(self.detector.blink_count, 0)
        self.assertIsNone(self.detector.last_blink_duration_ms)

    def test_noise_and_brief_reopening(self):
        events = self.feed((0, O), (30, O), (40, C), (60, O),
                           (80, C), (111, C), (130, O), (165, O),
                           (180, C), (210, C), (230, O), (246, C),
                           (269, C), (275, O), (310, O), (340, O))
        self.assertEqual([event.duration_ms for event in events], [95])
        self.assertEqual(self.detector.blink_count, 1)

    def test_tracking_loss_and_recovery(self):
        events = self.feed((0, O), (30, O), (55, C), (90, C), (125, O), (130, U),
                           (145, C), (180, C), (200, O), (230, O),
                           (245, C), (275, C), (315, O), (345, O))
        self.assertEqual([event.duration_ms for event in events], [70])

    def test_startup_closed_requires_stable_open(self):
        events = self.feed((0, C), (100, C), (130, O), (145, C), (175, C),
                           (210, O), (240, O), (250, C), (285, C), (320, O), (350, O))
        self.assertEqual([event.duration_ms for event in events], [70])

    def test_excessive_gap_cancels_even_during_reopening(self):
        events = self.feed((0, O), (30, O), (40, C), (80, C), (100, O), (251, O),
                           (281, O), (290, C), (330, C), (355, O), (385, O))
        self.assertEqual([event.duration_ms for event in events], [65])

    def test_configurable_timing_and_monotonic_order(self):
        detector = BlinkDetector(BlinkTiming(0, 0, 20, 100, 60))
        detector.update(O, 10)
        detector.update(C, 20)
        self.assertEqual(detector.update(O, 40).duration_ms, 20)
        self.assertIsNone(detector.update(O, 40))
        with self.assertRaises(ValueError):
            detector.update(O, 39)
        with self.assertRaises(ValueError):
            BlinkTiming(min_closure_ms=500, max_blink_ms=300)

    def test_public_closure_state(self):
        self.update(O, 0)
        self.update(O, 30)
        self.assertFalse(self.detector.closure_in_progress)
        self.update(C, 50)
        self.assertTrue(self.detector.closure_in_progress)
        self.assertEqual(self.detector.closure_started_at_ms, 50)
        self.update(C, 85)
        self.update(O, 125)
        self.assertTrue(self.detector.closure_in_progress)
        self.update(O, 160)
        self.assertFalse(self.detector.closure_in_progress)
        self.assertIsNone(self.detector.closure_started_at_ms)

    def test_public_closure_state_reset(self):
        self.feed((0, O), (30, O), (50, C), (85, C), (90, U))
        self.assertFalse(self.detector.closure_in_progress)
        self.assertIsNone(self.detector.closure_started_at_ms)
