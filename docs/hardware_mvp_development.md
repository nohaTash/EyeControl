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
