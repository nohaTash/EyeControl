"""LDR availability and freshness tests."""
import unittest

from src.sensor_manager import SensorManager


class SensorTests(unittest.TestCase):
    def setUp(self):
        self.sensor = SensorManager()

    def test_boundaries_including_zero(self):
        self.assertEqual(self.sensor.snapshot(0).status, "WAITING")
        for value in (0, 4095):
            self.assertTrue(self.sensor.accept(value, 100))
            data = self.sensor.snapshot(101)
            self.assertEqual((data.ldr, data.age_ms, data.status), (value, 1, "AVAILABLE"))

    def test_stale_at_exact_deadline(self):
        self.sensor.accept(123, 10)
        self.assertEqual(self.sensor.snapshot(5009).ldr, 123)
        at_deadline = self.sensor.snapshot(5010)
        self.assertIsNone(at_deadline.ldr)
        self.assertEqual((at_deadline.age_ms, at_deadline.status), (5000, "STALE"))
        self.sensor.accept(0, 5011)
        self.assertEqual(self.sensor.snapshot(5011).ldr, 0)

    def test_status_false_invalidates_and_true_waits_for_reading(self):
        self.sensor.accept(123, 10)
        self.assertTrue(self.sensor.set_available(False))
        self.assertEqual(self.sensor.snapshot(11).status, "UNAVAILABLE")
        self.assertTrue(self.sensor.set_available(True))
        self.assertIsNone(self.sensor.snapshot(12).ldr)
        self.assertEqual(self.sensor.snapshot(12).status, "WAITING")
        self.sensor.accept(33, 13)
        self.assertEqual(self.sensor.snapshot(13).ldr, 33)

    def test_reading_recovers_even_if_status_transition_was_missed(self):
        self.sensor.set_available(False)
        self.sensor.accept(0, 100)
        self.assertEqual(self.sensor.snapshot(130).ldr, 0)

    def test_invalid_inputs_leave_last_reading_unchanged(self):
        self.sensor.accept(123, 100)
        for value in (-1, 4096, True, 0.0, "50", None):
            with self.subTest(value=value):
                self.assertFalse(self.sensor.accept(value, 101))
        for timestamp in (99, -1, "102", True):
            with self.subTest(timestamp=timestamp):
                self.assertFalse(self.sensor.accept(5, timestamp))
        self.assertFalse(self.sensor.set_available(0))
        self.assertEqual(self.sensor.snapshot(110).ldr, 123)
        self.assertEqual(self.sensor.snapshot(110).age_ms, 10)

    def test_reset_drops_previous_gateway_sample(self):
        self.sensor.accept(123, 10)
        self.sensor.reset()
        self.assertIsNone(self.sensor.snapshot(5000).age_ms)
        self.assertIsNone(self.sensor.snapshot(5000).ldr)


if __name__ == "__main__":
    unittest.main()
