# EyeControl hardware MVP development report

## Phase A · Serial Transport

Local branch: `feature/esp32-communication`. The branch advanced from
`f36e6f4` to the existing transport commit `ad9453b` by fast-forward.
The pre-existing untracked audio files were preserved.

- `src/serial_transport.py`: publishes connection readiness atomically,
  clears obsolete outbound work on READY, rejects requests from earlier
  connection or boot generations, and emits the state request write event
  before received replies. The worker owns the port and both queue limits
  remain 64 outbound and 1024 inbound, including the reserved terminal slot.
- `tests/test_serial_transport.py`: adds deterministic cases for a restart
  with a command queued and for event ordering around a state request.
- A write already in progress can complete during disconnect. New work is
  rejected once stopping begins, and a new session starts with empty queues
  and a fresh line parser.

All runs below used Python 3.12.7. Serial tests used Fake Serial only.

| Milestone | Laptop `.venv-step5` | Glasses `.venv` |
| --- | ---: | ---: |
| Pre-transport full baseline at `f36e6f4` | 209 passed, 0 failed | 209 passed, 0 failed |
| Existing transport suite at `ad9453b` | 16 passed, 0 failed | 16 passed, 0 failed |
| Phase A full regression after fixes | 227 passed, 0 failed | 227 passed, 0 failed |
| Dependency check | Passed | Passed |

Commands executed from `E:\EyeControl`:

```powershell
& .\.venv-step5\Scripts\python.exe -B -m unittest discover -s tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
& .\.venv-step5\Scripts\python.exe -B -m unittest discover -s tests -p test_serial_transport.py -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_serial_transport.py -v
& .\.venv-step5\Scripts\python.exe -B -m pip check
& .\.venv\Scripts\python.exe -B -m pip check
```

Hardware controller, sensor management, application and GUI integration,
firmware and final validation are pending. Physical serial startup, DTR/RTS,
ESP-NOW traffic, raw LDR behavior and GPIO output require bench verification.

## Phase B · Hardware controller

Phase A commit: `ce48ca4`.

- `src/hardware_controller.py` owns Protocol V1 gateway readiness and routes
  device command outcomes through `src/command_manager.py`. It keeps the
  hardware fan unavailable and the LED unknown until synchronizing. An
  explicit pre-execution ERROR retains confirmed state. Timeout or uncertain
  execution invalidates state and schedules a new state request.
- `src/serial_transport.py` drops locally queued device commands when their
  acknowledgement deadline has passed. The transport reads a complete
  receive frame and drains the current read backlog before writing.
  `src/serial_protocol.py` now exposes whether framing is in progress.
- `tests/test_hardware_controller.py` and `tests/test_serial_transport.py`
  cover gateway boot, reconnect, command expiry, ACK/ERROR matching,
  fail-closed liveness and ordering.

Liveness probes use the existing GET_STATE at 2000 ms intervals while idle.
Each probe has a 2000 ms total enqueue-to-response deadline. One missed probe
closes the serial session and requires manual reconnect. A probe and a
device command are mutually exclusive. An ACK deadline is measured from
enqueue with no replay. No startup delay is imposed. The connection starts
a probe, and a READY event starts a new gateway generation and a new probe.

Protocol V1 has no request identifier in STATE. The laptop allows a single
outstanding GET_STATE, accepts STATE only after a write event within its
deadline, ignores unsolicited replies, and closes the session on probe
timeout. This assumes the gateway emits its GET_STATE response in serial
order in the same boot session. V1 cannot intrinsically distinguish a
duplicate or arbitrarily delayed STATE that arrives within a later valid
reply window. Verify prompt, ordered replies on the gateway during bench
testing. DTR/RTS reset behavior and actual timing remain unverified.

The full regression command above ran in both environments. Laptop
`239 passed, 0 failed`. Glasses `239 passed, 0 failed`.

## Phase C · LDR sensor management

Phase B commit: `cb7f17d`.

- `src/sensor_manager.py` validates integer readings in 0–4095, records
  the receipt time, and expires the value at 5000 ms. A negative
  SENSOR_STATUS invalidates the value immediately. A positive status
  waits for an actual reading after invalidation. Any subsequent valid
  reading recovers availability, including zero.
- `src/hardware_controller.py` routes validated sensor events by gateway
  generation. Restart and disconnect clear the sensor history. LDR status
  and freshness have no effect on gateway liveness or LED control.
- `tests/test_sensor_manager.py` covers the value and timeout boundaries,
  invalid input, status transitions, reset and recovery.

Full regression from both environments: `245 passed, 0 failed` each.

## Phase D · Application integration

Phase C commit: `dcec419`.

- `src/app_controller.py` selects physical or simulated control while
  reusing the same mode manager and blink recognizer. Recovery resets
  activation and discards eye input captured before that reset. The
  simulation retains its own Light and Fan states.
- `src/camera_worker.py` services gateway actions and serial feedback on a
  separate worker while serial I/O stays on the transport worker. A single
  controller lock serializes state updates. Camera capture and inference
  occur outside that lock, so stalled camera input cannot stall serial
  handling. Shutdown stops capture and closes the serial worker.
- `src/feedback_manager.py` reuses the existing Arabic restart, disconnect
  and command failure recordings. Light success still depends on CONFIRMED.
- `tests/test_hardware_integration.py` exercises real blink recognition
  code with synthetic samples and Fake Serial, including confirmation after
  camera stop, restart with pending work, reconnect, and shutdown while a
  fake camera is blocked. An open gateway session retains its observed
  boot status even during resynchronization so a later READY resets
  activation.

Full regression from both environments: `249 passed, 0 failed` each.

## Phase E · Tkinter controls

Phase D commit: `34d8f55`.

- `src/gui.py` adds the device mode selector, explicit COM selection,
  connect and disconnect, gateway synchronization, physical Light and
  unavailable Fan states, LDR value and freshness, and serial diagnostics.
  The existing preview, calibration, activity log and dark theme remain
  in the interface. Device control comes from blink recognition.
- `tests/test_gui.py` renders the Tk widgets with mocked workers. It
  verifies Simulation defaults, explicit port selection, raw ADC zero,
  unavailable Fan, and requests for nonblocking shutdown.

The restricted test runner could read Tcl files but failed to initialize
Tcl. Running the same unittest command with access to the installed Tcl
runtime exercised all four Tk tests. Full results were
`253 passed, 0 failed, 0 skipped` in each environment.

## Phase F · Gateway firmware

Phase E commit: `67b16a4`.

- Reviewed the available `Gateway_ESPNOW_Backup.ino`. The new
  `firmware/EyeControlGateway/` sketch retains station-mode ESP-NOW
  reception. The backup and the existing Sensor Node firmware remain
  separate from the new Gateway sketch.
- `gateway.cpp` initializes GPIO26 low. It validates UTF-8 and bounded
  JSON Lines, handles CMD and GET_STATE, applies GPIO before a successful
  ACK, and keeps a 64-entry RAM result cache. Duplicate commands return
  their original result and conflicting IDs are rejected.
- The sensor callback validates the configured source MAC and documented
  decimal payload, then publishes to a one-entry FreeRTOS queue. The
  main loop sends SENSOR and SENSOR_STATUS. LED control can run if
  ESP-NOW initialization fails or the Node is unavailable.
- The Gateway accepts the exact CMD and GET_STATE fields. Extra fields
  yield INVALID_FIELD_TYPE and duplicate keys yield INVALID_JSON.
  READY reports that the Gateway can serve LED requests. Availability
  of the independently initialized sensor is reported by SENSOR_STATUS.
- `sensor_config.h` defaults to disabled reception because the real
  Node station MAC is unavailable in the source or backup. Bench work
  must confirm that address and whether the documented
  `Light Value: N` payload has a terminal NUL.

Arduino CLI `1.4.1` and the installed Arduino ESP32 core `3.3.8` compiled
the firmware for `esp32:esp32:esp32doit-devkit-v1`. The CLI reported
901,048 bytes of program storage (68%) and 48,008 bytes of global dynamic
memory (14%). Binary artifacts are in `.tmp/hardware-mvp/artifacts`.
The locally generated configuration uses the installed packages and puts
build, cache and other generated files under `E:\EyeControl\.tmp\hardware-mvp`.

```powershell
$cli = 'C:/Users/PC/AppData/Local/Programs/Arduino IDE/resources/app/lib/backend/resources/arduino-cli.exe'
$work = 'E:/EyeControl/.tmp/hardware-mvp'
& $cli --config-file "$work/arduino-cli.yaml" compile --fqbn esp32:esp32:esp32doit-devkit-v1 --build-path "$work/build" --output-dir "$work/artifacts" --jobs 4 'E:/EyeControl/firmware/EyeControlGateway'
```

See [the physical bench checklist](physical_hardware_checklist.md) for the
MAC and payload checks, upload prerequisites, tests and expected results.

## Phase G · Final software validation

Phase F commit: `b1f4de7`.

- A repeated integration run exposed that the camera cleanup test double
  did not provide a locator close method. Corrected the fixture and
  asserted that both resources close. The camera worker now records a
  cleanup failure and still publishes its final snapshot. A regression test
  covers failure of camera release and successful cleanup of the locator.
- An additional controller test checks that LDR loss leaves LED commands
  available. Existing regression coverage includes Simulation Light and
  Fan, tracking, calibration, AI and blink recognition.
- Fake Serial checks include frame splitting, receive overflow, stale
  command disposal, connection lifecycle, ACK matching, duplicate and
  late ACKs, timeouts, GPIO state responses, restart and stop cleanup.
  The Tk tests use mocked workers and exercise actual widgets.

| Final validation | Laptop `.venv-step5` | Glasses `.venv` |
| --- | ---: | ---: |
| Full unittest discovery | 255 passed, 0 failed, 0 skipped | 255 passed, 0 failed, 0 skipped |
| Fake Serial integration repeated five times | 20 passed, 0 failed | 20 passed, 0 failed |
| pip check | No broken requirements | No broken requirements |

Final commands, from `E:\EyeControl` with access to the installed Tcl files:

```powershell
$env:TEMP = 'E:/EyeControl/.tmp/hardware-mvp/temp'
$env:TMP = $env:TEMP
& .\.venv-step5\Scripts\python.exe -B -m pip check
& .\.venv\Scripts\python.exe -B -m pip check
& .\.venv-step5\Scripts\python.exe -B -m unittest discover -s tests -v
& .\.venv\Scripts\python.exe -B -m unittest discover -s tests -v
1..5 | ForEach-Object { & .\.venv-step5\Scripts\python.exe -B -m unittest discover -s tests -p test_hardware_integration.py -v }
1..5 | ForEach-Object { & .\.venv\Scripts\python.exe -B -m unittest discover -s tests -p test_hardware_integration.py -v }
```

To review the local milestone commits, run
`git log --oneline ad9453b..feature/esp32-communication`.
Software validation is complete. Physical acceptance, sensor identity
and payload verification, the authorized firmware upload, and physical
camera-to-LED and ESP-NOW tests remain pending. See the separate
[physical bench checklist](physical_hardware_checklist.md).
