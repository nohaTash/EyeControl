"""Offline, nonblocking Arabic feedback; no camera or GUI dependencies."""
from pathlib import Path
from threading import Condition, Thread
from time import monotonic
from heapq import heappush, heappop
from dataclasses import dataclass


@dataclass(frozen=True)
class Message:
    key: str
    text: str
    priority: int = 2


MESSAGES = {
    "ACTIVATED": Message("active", "تم تفعيل وضع التحكم"),
    "IDLE_TIMEOUT": Message("sleep", "تم تفعيل وضع السكون"),
    "LIGHT_ON": Message("light_on", "تم تشغيل الإضاءة"),
    "LIGHT_OFF": Message("light_off", "تم إطفاء الإضاءة"),
    "FAN_ON": Message("fan_on", "تم تشغيل المروحة"),
    "FAN_OFF": Message("fan_off", "تم إطفاء المروحة"),
    "TRACKING_LOST": Message("tracking_lost", "انقطع تتبع العين", 1),
    "TRACKING_RECOVERED": Message("tracking_recovered", "تم استعادة تتبع العين"),
    "TRACKING_TIMEOUT": Message("tracking_timeout", "تم إيقاف التحكم بسبب فقدان تتبع العين", 0),
    "CAMERA_DISCONNECTED": Message("camera_disconnected", "انقطع اتصال الكاميرا", 0),
    "GATEWAY_DISCONNECTED": Message("gateway_disconnected", "انقطع الاتصال بالأجهزة", 0),
    "COMMAND_FAILED": Message("command_failed", "تعذر تنفيذ الأمر، يرجى المحاولة مرة أخرى", 0),
}


def message_for(code, action=None):
    if code == "CONFIRMED":
        return MESSAGES.get(action) if action in ("LIGHT_ON", "LIGHT_OFF", "FAN_ON", "FAN_OFF") else None
    if code in ("LIGHT_ON", "LIGHT_OFF", "FAN_ON", "FAN_OFF"):
        return None
    if code == "GATEWAY_RESTARTED":
        return MESSAGES["GATEWAY_DISCONNECTED"]
    if code in ("ACK_TIMEOUT", "EXECUTION_UNCONFIRMED", "STATE_UNKNOWN",
                "COMMAND_REJECTED", "COMMAND_QUEUE_REJECTED"):
        return MESSAGES["COMMAND_FAILED"]
    # Use mode transitions, not duplicate raw eye-presence events.
    return MESSAGES.get(code)


def play_wav(path):
    import winsound
    winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_NODEFAULT)


class FeedbackManager:
    """One playback worker. Priority applies to waiting messages only."""
    def __init__(self, audio_dir=None, *, player=play_wav, cooldown=2.0, clock=monotonic):
        if cooldown < 0:
            raise ValueError("Negative cooldown")
        self.audio_dir = Path(audio_dir) if audio_dir is not None else Path(__file__).resolve().parents[1] / "assets" / "audio" / "ar"
        self._player, self._clock, self._cooldown = player, clock, cooldown
        self._cv = Condition()
        self._queue = []
        self._serial = 0
        self._recent = {}
        self._playing = None
        self._muted = self._closed = False
        self._last_message = self._last_error = None
        self._thread = Thread(target=self._run, daemon=True, name="EyeControlAudio")
        self._thread.start()

    @property
    def last_message(self):
        with self._cv:
            return self._last_message

    @property
    def last_error(self):
        with self._cv:
            return self._last_error

    def submit(self, code, action=None):
        msg = message_for(code, action)
        if msg is None:
            return False
        with self._cv:
            if self._closed or self._muted:
                return False
            now = self._clock()
            if msg.key == self._playing or any(item[2].key == msg.key for item in self._queue):
                return False
            if msg.key in self._recent and now - self._recent[msg.key] < self._cooldown:
                return False
            self._serial += 1
            heappush(self._queue, (msg.priority, self._serial, msg))
            self._cv.notify()
            return True

    def set_muted(self, muted):
        with self._cv:
            self._muted = bool(muted)
            if self._muted:
                self._queue.clear()
            self._cv.notify_all()

    def close(self, timeout=2.0):
        with self._cv:
            self._closed = True
            self._queue.clear()
            self._cv.notify_all()
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self):
        while True:
            with self._cv:
                self._cv.wait_for(lambda: self._closed or (self._queue and not self._muted))
                if self._closed:
                    return
                _, _, msg = heappop(self._queue)
                self._playing = msg.key
                self._last_message = msg.text
                self._last_error = None
            try:
                self._player(self.audio_dir / (msg.key + ".wav"))
            except Exception as exc:
                with self._cv:
                    self._last_error = str(exc)
            finally:
                with self._cv:
                    self._recent[msg.key] = self._clock()
                    self._playing = None
                    self._cv.notify_all()
