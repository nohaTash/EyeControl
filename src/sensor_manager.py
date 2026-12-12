"""Track validated LDR samples and gateway-reported sensor availability."""
from dataclasses import dataclass


SENSOR_FRESHNESS_MS = 5000


@dataclass(frozen=True)
class SensorSnapshot:
    status: str
    ldr: int | None = None
    age_ms: int | None = None


class SensorManager:
    def __init__(self):
        self.reset()

    def reset(self):
        self._ldr = None
        self._received_ms = None
        self._status = None

    def accept(self, ldr, received_ms):
        if type(ldr) is not int or not 0 <= ldr <= 4095:
            return False
        if type(received_ms) is not int or received_ms < 0:
            return False
        if self._received_ms is not None and received_ms < self._received_ms:
            return False
        self._ldr = ldr
        self._received_ms = received_ms
        self._status = True
        return True

    def set_available(self, available):
        if type(available) is not bool:
            return False
        self._status = available
        if not available:
            self._ldr = None
        return True

    def snapshot(self, now):
        age = None if self._received_ms is None else max(0, now - self._received_ms)
        if self._status is False:
            return SensorSnapshot("UNAVAILABLE", age_ms=age)
        if self._ldr is None:
            return SensorSnapshot("WAITING", age_ms=age)
        if age >= SENSOR_FRESHNESS_MS:
            return SensorSnapshot("STALE", age_ms=age)
        return SensorSnapshot("AVAILABLE", self._ldr, age)
