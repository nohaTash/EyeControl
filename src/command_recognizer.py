"""Camera-independent classification of completed eye closures."""

from dataclasses import dataclass
from enum import StrEnum

from .blink_detector import BlinkEvent


class GestureKind(StrEnum):
    NATURAL = "NATURAL"
    INTENTIONAL = "INTENTIONAL"
    ACTIVATION = "ACTIVATION"
    INVALID = "INVALID"


@dataclass(frozen=True)
class GestureTiming:
    natural_min_ms: int = 60
    natural_max_ms: int = 400
    intentional_min_ms: int = 500
    intentional_max_ms: int = 900
    activation_min_ms: int = 1500
    activation_max_ms: int = 2400

    def __post_init__(self) -> None:
        if not (
            0 < self.natural_min_ms <= self.natural_max_ms
            < self.intentional_min_ms <= self.intentional_max_ms
            < self.activation_min_ms <= self.activation_max_ms
        ):
            raise ValueError(
                "Gesture timing ranges must be positive, ordered and non-overlapping."
            )


def classify_duration(
    duration_ms: int, timing: GestureTiming = GestureTiming()
) -> GestureKind:
    if timing.natural_min_ms <= duration_ms <= timing.natural_max_ms:
        return GestureKind.NATURAL
    if timing.intentional_min_ms <= duration_ms <= timing.intentional_max_ms:
        return GestureKind.INTENTIONAL
    if timing.activation_min_ms <= duration_ms <= timing.activation_max_ms:
        return GestureKind.ACTIVATION
    return GestureKind.INVALID


def classify_gesture(
    event: BlinkEvent, timing: GestureTiming = GestureTiming()
) -> GestureKind:
    return classify_duration(event.duration_ms, timing)
