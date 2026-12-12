"""Camera capture and serialized application updates outside the Tk event loop."""
from dataclasses import dataclass, replace
from queue import Empty, Full, Queue
from threading import Thread, Event, Lock
from time import monotonic_ns, sleep
import cv2
from .app_controller import AppController
from .camera_pipeline import CameraPipeline
from .eye_classifier import EyeClassifier
from .serial_transport import discover_ports


def now_ms():
    return monotonic_ns() // 1_000_000


@dataclass(frozen=True)
class WorkerSnapshot:
    frame: object = None
    state: object = None
    error: str | None = None
    calibration_pending: str | None = None
    calibration_remaining_ms: int = 0
    calibration_message: str | None = None
    ports: tuple[str, ...] = ()


class CameraWorker:
    def __init__(self, controller=None, capture_factory=cv2.VideoCapture,
                 classifier_factory=EyeClassifier, locator_factory=None, feedback=None):
        self.controller = controller if controller is not None else AppController()
        self.feedback = feedback
        self.capture_factory = capture_factory
        self.classifier_factory = classifier_factory
        self.locator_factory = locator_factory
        self._stop = Event()
        self._lock = Lock()
        self._controller_lock = Lock()
        self._service_stop = Event()
        self._gateway_requests = Queue(maxsize=8)
        self._gateway_thread = None
        self._latest = WorkerSnapshot()
        self._thread = None
        self._request = None
        self._calibration_message = None

    @property
    def busy(self):
        return self._thread is not None and self._thread.is_alive()

    def latest(self):
        with self._lock:
            return self._latest

    def _publish(self, frame=None, state=None, error=None):
        with self._lock:
            request = self._request
            self._latest = WorkerSnapshot(frame, state, error,
                request[0] if request else None,
                max(0, request[1] - now_ms()) if request else 0,
                self._calibration_message, self._latest.ports)

    def request_gateway(self, action, value=None):
        """Queue work from Tk without waiting for Windows or a serial device."""
        if action not in ("mode", "connect", "disconnect", "discover"):
            raise ValueError("Invalid gateway action")
        with self._lock:
            if self._service_stop.is_set():
                return False
            try:
                self._gateway_requests.put_nowait((action, value))
            except Full:
                return False
            if self._gateway_thread is None:
                self._gateway_thread = Thread(target=self._service_gateway,
                                              name="EyeControlGateway", daemon=True)
                self._gateway_thread.start()
        return True

    def close(self):
        self._service_stop.set()
        self.stop()

    @property
    def closed(self):
        gateway = self._gateway_thread
        return not self.busy and (gateway is None or not gateway.is_alive())

    def _apply_gateway_request(self, now):
        try:
            action, value = self._gateway_requests.get_nowait()
        except Empty:
            return
        try:
            if action == "mode":
                self.controller.set_transport(value, now)
            elif action == "connect":
                self.controller.connect_gateway(value)
            elif action == "disconnect":
                self.controller.disconnect_gateway(now)
            elif action == "discover":
                ports = tuple(discover_ports())
                with self._lock:
                    self._latest = replace(self._latest, ports=ports)
        except (OSError, RuntimeError, ValueError) as exc:
            self.controller._event("SERIAL_CONTROL_ERROR", str(exc))

    def _service_gateway(self):
        try:
            while not self._service_stop.is_set():
                with self._controller_lock:
                    self._apply_gateway_request(now_ms())
                    self.controller.service_hardware(now_ms())
                    self._dispatch_feedback()
                    with self._lock:
                        self._latest = replace(self._latest, state=self.controller.state())
                self._service_stop.wait(.02)
        finally:
            with self._controller_lock:
                self.controller.disconnect_gateway(now_ms())
            transport = self.controller.hardware.transport
            while not transport.disconnect(timeout=.05):
                pass
            with self._controller_lock:
                self.controller.service_hardware(now_ms())

    def _dispatch_feedback(self):
        for code, action in self.controller.drain_events():
            if self.feedback is not None:
                try:
                    self.feedback.submit(code, action)
                except Exception as exc:
                    self.controller._event("AUDIO_ERROR", str(exc))

    def request_calibration(self, action):
        expected = {"open": "CAPTURE OPEN", "closed": "CAPTURE CLOSED"}
        with self._lock:
            state = self._latest.state
            if (action not in ("open", "closed", "reset") or not self.busy
                    or self._stop.is_set() or self._request is not None
                    or self._latest.calibration_pending is not None
                    or state is None or not state.running):
                return False
            if action != "reset" and state.calibration != expected[action]:
                return False
            self._request = (action, now_ms() + (0 if action == "reset" else 3000))
            self._calibration_message = None
            return True

    def _apply_calibration(self, frame, timestamp):
        # Called only by the camera thread, before processing a reset frame.
        with self._lock:
            request = self._request
            if request is None or self._stop.is_set() or timestamp < request[1]:
                return None
            if request[0] == "reset":
                self.controller.recalibrate(timestamp)
                self._request = None
                self._calibration_message = "Recalibration started"
                return None
        return request

    def _complete_capture(self, request, state):
        if request is None:
            return
        with self._lock:
            if self._stop.is_set() or self._request != request:
                return
            expected = {"open": "CAPTURE OPEN", "closed": "CAPTURE CLOSED"}
            accepted = state.calibration == expected[request[0]] and self.controller.capture()
            self._calibration_message = ("Capture accepted" if accepted else "Capture rejected - retry")
            self._request = None

    def start(self, mode="laptop", index=0, eye="right", roi=None):
        if self._service_stop.is_set():
            raise RuntimeError("Application is closing")
        if self.busy:
            raise RuntimeError("Camera worker already running")
        if mode not in ("laptop", "glasses"):
            raise ValueError("Invalid camera mode")
        if mode == "glasses" and roi is None:
            raise ValueError("Glasses mode requires ROI")
        self._stop.clear()
        with self._lock:
            self._request = None
            self._calibration_message = None
        self._thread = Thread(target=self._run, args=(mode, index, eye, roi),
                              name="EyeControlCamera", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        with self._lock:
            self._request = None

    def join(self, timeout=None):
        if self._thread is not None:
            self._thread.join(timeout)
        return not self.busy

    def _run(self, mode, index, eye, roi):
        camera = locator = None
        error = None
        try:
            with self._controller_lock:
                self._publish(state=self.controller.state())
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
            with self._controller_lock:
                if not self._stop.is_set():
                    self.controller.start(pipeline, now_ms())
            while not self._stop.is_set():
                ok, frame = camera.read()
                if self._stop.is_set():
                    break
                if not ok:
                    raise RuntimeError("Camera read failed")
                timestamp = now_ms()
                with self._controller_lock:
                    request = self._apply_calibration(frame, timestamp)
                sample = pipeline.process(frame, timestamp)
                with self._controller_lock:
                    if self._stop.is_set():
                        break
                    state = self.controller.process_sample(sample, timestamp, command_ms=now_ms())
                    if not state.running:
                        raise RuntimeError("Camera returned an invalid frame")
                    self._complete_capture(request, state)
                    self._dispatch_feedback()
                    if request is None:
                        self._publish(sample.frame, state)
                    else:
                        # Publish the new calibration stage on the next fresh frame.
                        with self._lock:
                            self._latest = WorkerSnapshot(sample.frame, self.controller.state(),
                                calibration_pending=request[0],
                                calibration_message=self._calibration_message, ports=self._latest.ports)
        except Exception as exc:
            error = str(exc)
        finally:
            try:
                with self._controller_lock:
                    if self.controller.running or error:
                        self.controller.stop(now_ms(), failed=error is not None)
                    if error:
                        self.controller._event("CAMERA_ERROR", error)
            finally:
                cleanup_errors = []
                if camera is not None:
                    try:
                        camera.release()
                    except Exception as exc:
                        cleanup_errors.append(f"Camera release: {exc}")
                if locator is not None:
                    try:
                        locator.close()
                    except Exception as exc:
                        cleanup_errors.append(f"Locator close: {exc}")
                if cleanup_errors:
                    error = error or cleanup_errors[0]
                    with self._controller_lock:
                        for detail in cleanup_errors:
                            self.controller._event("CAMERA_CLEANUP_ERROR", detail)
            # Finish an already-issued virtual command without new eye input.
            deadline = now_ms() + 2100
            while now_ms() < deadline:
                with self._controller_lock:
                    if (self.controller.transport_mode != "VIRTUAL"
                            or self.controller.virtual.commands.pending is None):
                        break
                    self.controller.tick(now_ms())
                sleep(.01)
            with self._controller_lock:
                with self._lock:
                    self._request = None
                self._dispatch_feedback()
                self._publish(state=self.controller.state(), error=error)
