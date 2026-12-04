import unittest

from src.blink_detector import BlinkDetector
from src.command_recognizer import (
    GestureKind, GestureTiming, classify_duration, classify_gesture,
    CommandRecognizer, CommandKind, SequenceTiming,
)


class GestureClassificationTests(unittest.TestCase):
    def test_duration_boundaries(self):
        cases = {
            -1: "INVALID", 0: "INVALID", 59: "INVALID",
            60: "NATURAL", 200: "NATURAL", 400: "NATURAL",
            401: "INVALID", 499: "INVALID", 500: "INTENTIONAL",
            700: "INTENTIONAL", 900: "INTENTIONAL", 901: "INVALID",
            1499: "INVALID", 1500: "ACTIVATION", 1800: "ACTIVATION",
            2400: "ACTIVATION", 2401: "INVALID", 5000: "INVALID",
        }
        for duration, expected in cases.items():
            with self.subTest(duration=duration):
                self.assertEqual(classify_duration(duration), GestureKind(expected))

    def test_custom_timing(self):
        timing = GestureTiming(intentional_min_ms=450, intentional_max_ms=1000)
        self.assertEqual(classify_duration(450, timing), GestureKind.INTENTIONAL)
        self.assertEqual(classify_duration(1000, timing), GestureKind.INTENTIONAL)
        self.assertEqual(classify_duration(450), GestureKind.INVALID)

    def test_invalid_timing(self):
        for kwargs in (
            {"natural_min_ms": 0}, {"natural_max_ms": 59},
            {"intentional_min_ms": 400}, {"intentional_max_ms": 499},
            {"activation_min_ms": 900}, {"activation_max_ms": 1499},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    GestureTiming(**kwargs)

    def test_completed_detector_events(self):
        for duration, expected in (
            (200, GestureKind.NATURAL), (700, GestureKind.INTENTIONAL),
            (1800, GestureKind.ACTIVATION), (5000, GestureKind.INVALID),
        ):
            with self.subTest(duration=duration):
                detector = BlinkDetector()
                detector.update("OPEN", 0)
                detector.update("OPEN", 30)
                for t in range(100, 100 + duration, 50):
                    self.assertIsNone(detector.update("CLOSED", t))
                self.assertIsNone(detector.update("OPEN", 100 + duration))
                event = detector.update("OPEN", 130 + duration)
                self.assertIsNotNone(event)
                self.assertEqual(event.duration_ms, duration)
                self.assertEqual(classify_gesture(event), expected)
                self.assertIsNone(detector.update("OPEN", 160 + duration))

    def test_tracking_loss_cancels_closure(self):
        detector = BlinkDetector()
        samples = [(0, "OPEN"), (30, "OPEN"), (100, "CLOSED"),
                   (150, "CLOSED"), (200, "UNKNOWN"), (250, "CLOSED"),
                   (300, "OPEN"), (330, "OPEN")]
        for t, status in samples:
            self.assertIsNone(detector.update(status, t))


class SequenceRecognitionTests(unittest.TestCase):
    def setUp(self):
        self.r = CommandRecognizer()
        self.t = 0
        self.mode = "ACTIVE"
        self.outputs = []
        self.feed("OPEN", 100)

    def feed(self, status, duration):
        for _ in range(duration // 10):
            result = self.r.update(status, self.t, self.mode)
            self.t += 10
            if result.command or result.cancelled or result.reason:
                self.outputs.append(result)

    def blink(self, duration=650, gap=300):
        self.feed("CLOSED", duration)
        self.feed("OPEN", gap)

    def commands(self):
        return [x.command for x in self.outputs if x.command]

    def test_one_blink(self):
        self.blink()
        self.feed("OPEN", 800)
        self.assertEqual(self.commands(), [])

    def test_two_blinks(self):
        self.blink()
        self.blink()
        self.assertEqual(self.commands(), [])
        self.feed("OPEN", 800)
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])
        self.feed("OPEN", 800)
        self.assertEqual(len(self.commands()), 1)

    def test_three_blinks_pending_at_deadline(self):
        for _ in range(3):
            self.blink(gap=600)
        self.assertEqual(self.commands(), [])
        self.feed("OPEN", 800)
        self.assertEqual(self.commands(), [CommandKind.FAN_TOGGLE])

    def test_four_and_five_blinks(self):
        for _ in range(5):
            self.blink()
        self.feed("OPEN", 1000)
        self.assertEqual(self.commands(), [])
        self.assertTrue(any(x.reason == "TOO_MANY_BLINKS" for x in self.outputs))

    def test_natural_does_not_complete(self):
        self.blink(gap=200)
        self.blink(gap=200)
        self.blink(duration=100, gap=100)
        self.assertEqual(self.commands(), [])
        self.blink()
        self.feed("OPEN", 800)
        self.assertEqual(self.commands(), [CommandKind.FAN_TOGGLE])

    def test_tracking_loss(self):
        self.blink()
        self.blink()
        self.feed("UNKNOWN", 10)
        self.feed("OPEN", 1000)
        self.assertEqual(self.commands(), [])
        self.assertTrue(any(x.reason == "TRACKING_LOST" for x in self.outputs))

    def test_sample_gap(self):
        self.blink()
        self.blink()
        self.t += 200
        self.feed("OPEN", 1000)
        self.assertEqual(self.commands(), [])
        self.assertTrue(any(x.reason == "SAMPLE_GAP" for x in self.outputs))

    def test_long_closure(self):
        self.blink()
        self.blink()
        self.feed("CLOSED", 5000)
        self.feed("OPEN", 1000)
        self.assertEqual(self.commands(), [])
        self.assertTrue(any(x.reason == "INVALID_CLOSURE" for x in self.outputs))

    def test_short_gap(self):
        self.blink(gap=190)
        self.blink()
        self.feed("OPEN", 1000)
        self.assertEqual(self.commands(), [])
        self.assertTrue(any(x.reason == "GAP_TOO_SHORT" for x in self.outputs))

    def test_gap_boundaries(self):
        for gap in (200, 700):
            with self.subTest(gap=gap):
                self.setUp()
                self.blink(gap=gap)
                self.blink()
                self.feed("OPEN", 800)
                self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_sleep_activation_only(self):
        self.mode = "SLEEP"
        self.feed("OPEN", 100)
        self.blink()
        self.blink()
        self.feed("OPEN", 800)
        self.blink(duration=1800)
        self.assertEqual(self.commands(), [CommandKind.ACTIVATE])

    def test_mode_change_cancels(self):
        self.blink()
        self.blink()
        self.mode = "SLEEP"
        self.feed("OPEN", 1000)
        self.assertEqual(self.commands(), [])
        self.assertTrue(any(x.reason == "MODE_CHANGED" for x in self.outputs))

    def test_invalid_sequence_timing(self):
        with self.assertRaises(ValueError):
            SequenceTiming(max_gap_ms=600)


if __name__ == "__main__":
    unittest.main()
