"""Camera and controller ownership outside the Tk event loop."""
from dataclasses import dataclass
from threading import Thread, Event, Lock
from time import monotonic_ns
import cv2
from .app_controller import AppController
from .camera_pipeline import CameraPipeline
from .eye_classifier import EyeClassifier


def now_ms():
    return monotonic_ns() // 1_000_000


@dataclass(frozen=True)
class WorkerSnapshot:
    frame: object = None
    state: object = None
    error: str | None = None


class CameraWorker:
    def __init__(self, controller=None, capture_factory=cv2.VideoCapture,
                 classifier_factory=EyeClassifier, locator_factory=None):
        self.controller = controller if controller is not None else AppController()
        self.capture_factory = capture_factory
        self.classifier_factory = classifier_factory
        self.locator_factory = locator_factory
        self._stop = Event()
        self._lock = Lock()
        self._latest = WorkerSnapshot()
        self._thread = None

    @property
    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def latest(self):
        with self._lock:
            return self._latest

    def _publish(self, frame=None, state=None, error=None):
        with self._lock:
            self._latest = WorkerSnapshot(frame, state, error)

    def start(self, mode="laptop", index=0, eye="right", roi=None):
        if self.busy:
            raise RuntimeError("Camera worker already running")
        if mode not in ("laptop", "glasses"):
            raise ValueError("Invalid camera mode")
        if mode == "glasses" and roi is None:
            raise ValueError("Glasses mode requires ROI")
        self._stop.clear()
        self._publish()
        self._thread = Thread(target=self._run, args=(mode, index, eye, roi),
                              name="EyeControlCamera", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)
        return not self.busy

    def _run(self, mode, index, eye, roi):
        camera = locator = None
        error = None
        try:
            camera = self.capture_factory()
            if not camera.open(index):
                raise RuntimeError(f"Cannot open camera {index}")
            classifier = self.classifier_factory()
            if mode == "laptop":
                factory = self.locator_factory
                if factory is None:
                    from .face_landmarks import FaceEyeLocator
                    factory = FaceEyeLocator
                locator = factory(eye)
            pipeline = CameraPipeline(classifier, locator=locator, roi=roi)
            if not self._stop.is_set():
                self.controller.start(pipeline, now_ms())
            while not self._stop.is_set():
                ok, frame = camera.read()
                if self._stop.is_set():
                    break
                if not ok:
                    raise RuntimeError("Camera read failed")
                state = self.controller.process(frame, now_ms())
                if not state.running:
                    raise RuntimeError("Camera returned an invalid frame")
                self._publish(self.controller.sample.frame, state)
        except Exception as exc:
            error = str(exc)
        finally:
            try:
                if self.controller.running or error:
                    self.controller.stop(now_ms(), failed=error is not None)
            finally:
                try:
                    if camera is not None:
                        camera.release()
                finally:
                    if locator is not None:
                        locator.close()
            # Finish an already-issued virtual command without new eye input.
            from time import sleep
            deadline = now_ms() + 2100
            while self.controller.state().pending and now_ms() < deadline:
                self.controller.tick(now_ms())
                sleep(.01)
            self._publish(state=self.controller.state(), error=error)
