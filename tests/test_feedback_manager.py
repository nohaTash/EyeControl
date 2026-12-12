import unittest
from threading import Event
from src.feedback_manager import FeedbackManager, message_for


class FeedbackTests(unittest.TestCase):
    def test_success_requires_ack(self):
        for action in ("LIGHT_ON", "LIGHT_OFF", "FAN_ON", "FAN_OFF"):
            self.assertIsNone(message_for("READY", action))
            self.assertIsNone(message_for(action))
            self.assertEqual(message_for("CONFIRMED", action).key, action.lower())
        self.assertIsNone(message_for("CONFIRMED", "INVALID"))

    def test_failure_mapping(self):
        for code in ("ACK_TIMEOUT", "EXECUTION_UNCONFIRMED", "STATE_UNKNOWN"):
            self.assertEqual(message_for(code).key, "command_failed")

    def test_tracking_duplicates(self):
        self.assertIsNone(message_for("EYE_TRACKING_LOST"))
        self.assertIsNone(message_for("EYE_TRACKING_RECOVERED"))
        self.assertEqual(message_for("TRACKING_LOST").key, "tracking_lost")

    def setup_worker(self):
        started, release, finished = Event(), Event(), Event()
        played = []
        def player(path):
            played.append(path.stem)
            if len(played) == 1:
                started.set()
                release.wait(5)
            if len(played) == 3:
                finished.set()
        manager = FeedbackManager(player=player)
        self.addCleanup(manager.close)
        self.addCleanup(release.set)
        self.assertTrue(manager.submit("ACTIVATED"))
        self.assertTrue(started.wait(2))
        return manager, release, finished, played

    def test_priority_and_serial_playback(self):
        manager, release, finished, played = self.setup_worker()
        self.assertTrue(manager.submit("CONFIRMED", "LIGHT_ON"))
        self.assertTrue(manager.submit("ACK_TIMEOUT"))
        self.assertEqual(played, ["active"])
        release.set()
        self.assertTrue(finished.wait(2))
        self.assertEqual(played, ["active", "command_failed", "light_on"])

    def test_duplicate_pending_and_playing(self):
        manager, release, finished, played = self.setup_worker()
        self.assertFalse(manager.submit("ACTIVATED"))
        self.assertTrue(manager.submit("TRACKING_LOST"))
        self.assertFalse(manager.submit("TRACKING_LOST"))

    def test_mute_clears_queue(self):
        manager, release, finished, played = self.setup_worker()
        self.assertTrue(manager.submit("IDLE_TIMEOUT"))
        manager.set_muted(True)
        self.assertFalse(manager.submit("ACK_TIMEOUT"))
        release.set()
        self.assertTrue(manager.close())
        self.assertEqual(played, ["active"])

    def test_unmute_accepts_new_events(self):
        manager = FeedbackManager(player=lambda path: None)
        self.addCleanup(manager.close)
        manager.set_muted(True)
        self.assertFalse(manager.submit("ACTIVATED"))
        manager.set_muted(False)
        self.assertTrue(manager.submit("ACTIVATED"))

    def test_cooldown(self):
        manager = FeedbackManager(player=lambda path: None, clock=lambda: 10)
        self.addCleanup(manager.close)
        self.assertTrue(manager.submit("ACTIVATED"))
        with manager._cv:
            self.assertTrue(manager._cv.wait_for(lambda: "active" in manager._recent, 2))
        self.assertFalse(manager.submit("ACTIVATED"))

    def test_playback_failure_isolated(self):
        def player(path):
            raise OSError("missing audio")
        manager = FeedbackManager(player=player)
        self.addCleanup(manager.close)
        self.assertTrue(manager.submit("ACTIVATED"))
        with manager._cv:
            self.assertTrue(manager._cv.wait_for(lambda: "active" in manager._recent, 2))
        self.assertEqual(manager.last_error, "missing audio")
        self.assertTrue(manager.submit("IDLE_TIMEOUT"))

    def test_close_rejects_events(self):
        manager = FeedbackManager(player=lambda path: None)
        self.assertTrue(manager.close())
        self.assertFalse(manager.submit("ACTIVATED"))


if __name__ == "__main__":
    unittest.main()
