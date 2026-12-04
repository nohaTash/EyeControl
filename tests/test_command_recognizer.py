import unittest

from src.blink_detector import BlinkDetector
from src.command_recognizer import (
    GestureKind, GestureTiming, classify_duration, classify_gesture,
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


if __name__ == "__main__":
    unittest.main()
