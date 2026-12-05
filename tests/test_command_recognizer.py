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
            401: "INVALID", 699: "INVALID", 700: "INTENTIONAL",
            900: "INTENTIONAL", 1000: "INTENTIONAL", 1800: "INTENTIONAL",
            1801: "INVALID", 2400: "INVALID", 5000: "INVALID",
        }
        for duration, expected in cases.items():
            with self.subTest(duration=duration):
                self.assertEqual(classify_duration(duration), GestureKind(expected))

    def test_custom_timing(self):
        timing = GestureTiming(intentional_min_ms=450, intentional_max_ms=1000,
                               activation_min_ms=900, activation_max_ms=1000)
        self.assertEqual(classify_duration(450, timing), GestureKind.INTENTIONAL)
        self.assertEqual(classify_duration(1000, timing), GestureKind.INTENTIONAL)
        self.assertEqual(classify_duration(450), GestureKind.INVALID)

    def test_invalid_timing(self):
        for kwargs in (
            {"natural_min_ms": 0}, {"natural_max_ms": 59},
            {"intentional_min_ms": 400}, {"intentional_max_ms": 499},
            {"activation_min_ms": 699}, {"activation_max_ms": 1801},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    GestureTiming(**kwargs)

    def test_completed_detector_events(self):
        for duration, expected in (
            (200, GestureKind.NATURAL), (700, GestureKind.INTENTIONAL),
            (1800, GestureKind.INTENTIONAL), (5000, GestureKind.INVALID),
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
        self.r = CommandRecognizer(SequenceTiming(200, 700, 700),
                                   GestureTiming(intentional_min_ms=500,
                                                 intentional_max_ms=1800))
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


class EdgeCaseTests(unittest.TestCase):
    def setUp(self):
        self.r = CommandRecognizer(SequenceTiming(200, 700, 700),
                                   GestureTiming(intentional_min_ms=500,
                                                 intentional_max_ms=1800))
        self.t = 0
        self.mode = "ACTIVE"
        self.results = []
        self.step = 10
        self.feed("OPEN", 100)

    def sample(self, status):
        result = self.r.update(status, self.t, self.mode)
        self.results.append(result)
        return result

    def feed(self, status, duration):
        end = self.t + duration
        while self.t < end:
            self.sample(status)
            self.t = min(end, self.t + self.step)

    def blink(self, duration=650, gap=300):
        self.feed("CLOSED", duration)
        self.feed("OPEN", gap)

    def commands(self):
        return [r.command for r in self.results if r.command]

    def reasons(self):
        return [r.reason for r in self.results if r.reason]

    def pair(self, gap=300, final_gap=300):
        self.blink(gap=gap)
        self.blink(gap=final_gap)

    def finish(self):
        self.feed("OPEN", 1000)

    def test_a01_gap_199(self):
        self.pair(gap=199)
        self.finish()
        self.assertEqual(self.commands(), [])
        self.assertIn("GAP_TOO_SHORT", self.reasons())

    def test_a02_gap_201(self):
        self.pair(gap=201)
        self.finish()
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_a03_gap_699(self):
        self.pair(gap=699)
        self.finish()
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_a04_gap_701(self):
        self.pair(final_gap=701)
        self.blink()
        self.finish()
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])
        self.assertIn("INCOMPLETE_SEQUENCE", self.reasons())

    def test_a05_before_deadline(self):
        self.pair(final_gap=699)
        self.sample("OPEN")
        self.assertEqual(self.commands(), [])

    def test_a06_at_deadline(self):
        self.pair(final_gap=700)
        self.assertEqual(self.commands(), [])
        self.sample("OPEN")
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_a07_sample_gap_150(self):
        self.pair()
        self.t += 140
        self.finish()
        self.assertNotIn("SAMPLE_GAP", self.reasons())
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_a08_sample_gap_151(self):
        self.pair()
        self.t += 141
        self.finish()
        self.assertIn("SAMPLE_GAP", self.reasons())
        self.assertEqual(self.commands(), [])

    def test_b01_loss_during_third(self):
        self.pair()
        self.feed("CLOSED", 400)
        self.feed("UNKNOWN", 10)
        self.finish()
        self.assertEqual(self.commands(), [])
        self.assertIn("TRACKING_LOST", self.reasons())

    def test_b02_fourth_pending(self):
        for _ in range(3):
            self.blink(gap=650)
        self.feed("CLOSED", 300)
        self.assertEqual(self.commands(), [])
        self.feed("CLOSED", 350)
        self.finish()
        self.assertEqual(self.commands(), [])
        self.assertIn("TOO_MANY_BLINKS", self.reasons())

    def test_b03_natural_at_deadline(self):
        self.pair(final_gap=650)
        self.feed("CLOSED", 100)
        self.assertEqual(self.commands(), [])
        self.feed("OPEN", 40)
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_b04_natural_only(self):
        for _ in range(20):
            self.blink(duration=150)
        self.finish()
        self.assertEqual(self.commands(), [])

    def test_b05_invalid_closure(self):
        self.pair()
        self.blink(duration=450)
        self.finish()
        self.assertEqual(self.commands(), [])
        self.assertIn("INVALID_CLOSURE", self.reasons())

    def test_b06_duplicate_samples(self):
        self.pair(final_gap=700)
        for _ in range(10):
            self.sample("OPEN")
        self.finish()
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_b07_mode_change_during_closure(self):
        self.mode = "SLEEP"
        self.feed("OPEN", 100)
        self.feed("CLOSED", 1000)
        self.mode = "ACTIVE"
        self.feed("CLOSED", 800)
        self.finish()
        self.assertEqual(self.commands(), [])
        self.assertIn("MODE_CHANGED", self.reasons())

    def test_b08_startup_closed(self):
        self.r = CommandRecognizer(SequenceTiming(200, 700, 700),
                                   GestureTiming(intentional_min_ms=500,
                                                 intentional_max_ms=1800))
        self.mode = "SLEEP"
        self.feed("CLOSED", 1800)
        self.finish()
        self.assertEqual(self.commands(), [])

    def test_c01_recovery_empty(self):
        self.pair()
        self.feed("UNKNOWN", 100)
        self.finish()
        self.assertEqual(self.r.count, 0)
        self.assertEqual(self.commands(), [])

    def test_c02_new_command_after_loss(self):
        self.pair()
        self.feed("UNKNOWN", 100)
        self.finish()
        self.pair()
        self.finish()
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_c03_recovery_after_discard(self):
        for _ in range(4):
            self.blink()
        self.finish()
        self.pair()
        self.finish()
        self.assertEqual(self.commands(), [CommandKind.LIGHT_TOGGLE])

    def test_c04_tracking_paused(self):
        self.pair()
        self.mode = "TRACKING_PAUSED"
        self.feed("OPEN", 300)
        self.mode = "ACTIVE"
        self.finish()
        self.blink()
        self.finish()
        self.assertEqual(self.commands(), [])

    def test_c05_activation_loss(self):
        self.mode = "SLEEP"
        self.feed("OPEN", 100)
        self.feed("CLOSED", 1700)
        self.feed("UNKNOWN", 10)
        self.finish()
        self.assertEqual(self.commands(), [])

    def test_c06_independent_commands(self):
        self.pair()
        self.finish()
        for _ in range(3):
            self.blink()
        self.finish()
        self.assertEqual(self.commands(),
                         [CommandKind.LIGHT_TOGGLE, CommandKind.FAN_TOGGLE])

    def simulate_camera(self, intervals):
        # Sample a continuous synthetic timeline without forcing transition frames.
        self.r = CommandRecognizer(SequenceTiming(200, 700, 700),
                                   GestureTiming(intentional_min_ms=500,
                                                 intentional_max_ms=1800))
        self.results = []
        self.t = 0
        i = 0
        while self.t <= 4500:
            closed = any(a <= self.t < b for a, b in
                         ((200, 850), (1250, 1900), (2300, 2950)))
            self.sample("CLOSED" if closed else "OPEN")
            self.t += intervals[i % len(intervals)]
            i += 1
        self.assertEqual(self.commands(), [CommandKind.FAN_TOGGLE])

    def test_d01_15_fps(self):
        self.simulate_camera([67, 67, 66])

    def test_d02_20_fps(self):
        self.simulate_camera([50])

    def test_d03_25_fps(self):
        self.simulate_camera([40])

    def test_d04_30_fps(self):
        self.simulate_camera([33, 33, 34])

    def test_d05_60_fps(self):
        self.simulate_camera([17, 17, 16])

    def test_d06_variable_fps(self):
        self.simulate_camera([25, 40, 70, 33, 55, 20])

    
class PersonalProfileTests(unittest.TestCase):
    def replay(self, durations, gaps=(), mode="ACTIVE", tail=3100):
        r = CommandRecognizer()
        t = 0
        commands = []
        def feed(status, length):
            nonlocal t
            end = t + length
            while t < end:
                result = r.update(status, t, mode)
                if result.command:
                    commands.append(result.command)
                t = min(end, t + 10)
        feed("OPEN", 100)
        for i, duration in enumerate(durations):
            feed("CLOSED", duration)
            feed("OPEN", gaps[i] if i < len(gaps) else tail)
        return commands

    def test_activation_samples(self):
        for duration in (1047, 1312, 1109, 1203, 1328, 1000, 1800):
            with self.subTest(duration=duration):
                self.assertEqual(self.replay([duration], mode="SLEEP"),
                                 [CommandKind.ACTIVATE])

    def test_sleep_rejects(self):
        for duration in (150, 700, 938, 999, 1801, 1984):
            with self.subTest(duration=duration):
                self.assertEqual(self.replay([duration], mode="SLEEP"), [])

    def test_light_samples(self):
        for a, gap, b in ((1266,1547,1125),(1594,1938,1406),
                          (1343,1735,1609),(1110,1453,1437),(1375,1765,1453)):
            with self.subTest(a=a, gap=gap, b=b):
                self.assertEqual(self.replay([a,b],[gap]),
                                 [CommandKind.LIGHT_TOGGLE])

    def test_fan_samples(self):
        for d,g in (([1250,1578,1422],[953,1266]),
                    ([1203,1250,1203],[1297,1094]),
                    ([1172,1438,1266],[1281,1562]),
                    ([1031,1172,1078],[1219,906]),
                    ([984,1062,968],[1625,1282])):
            with self.subTest(d=d,g=g):
                self.assertEqual(self.replay(d,g), [CommandKind.FAN_TOGGLE])

    def test_personal_gap_boundaries(self):
        for gap in (700,3000):
            self.assertEqual(self.replay([700,1800],[gap]),
                             [CommandKind.LIGHT_TOGGLE])
        for gap in (699,3001):
            self.assertEqual(self.replay([1000,1000],[gap]), [])

    def test_personal_no_early_command(self):
        self.assertEqual(self.replay([1000,1000],[1500],tail=3000), [])

    def test_personal_four_blinks(self):
        self.assertEqual(self.replay([1000]*4,[1500]*3), [])


if __name__ == "__main__":
    unittest.main()
