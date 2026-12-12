# EyeControl — Serial Protocol V1

Status: approved design; implementation and physical integration not yet verified.
Scope: CS487 MVP. This document records the hardware/software agreement and approved software-side decisions. It does not certify implementation.

## Architecture

- Laptop: existing EyeControl camera, AI, blink recognition, CommandManager, GUI and Arabic feedback.
- Board 1: ESP32 DevKit V1 gateway, MAC B0:CB:D8:D0:B7:38; LED GPIO26 through 750 ohm resistor; HIGH=ON, LOW=OFF. USB Serial to laptop; ESP-NOW reception.
- Board 2: ESP32 DevKit V1 sensor node; LDR GPIO34, 20k ohm voltage divider, 12-bit ADC (0–4095), transmission every 1000 ms over ESP-NOW.
- Preserve wiring and existing sensor firmware where possible. Fan/relay, DHT22 and glasses camera are deferred. Preserve Simulation Mode and Phase 00–06 behavior; no AI or blink algorithm changes.

## Serial framing

115200 baud, 8 data bits, no parity, 1 stop bit (8N1), UTF-8, JSON Lines. One JSON object per line. Accept LF and CRLF; maximum payload 256 bytes excluding delimiter. Support partial and multiple messages per read. Reject oversized lines and discard through the next newline. Nonblocking operation. JSON booleans are true/false, not strings or integers. No ordinary debug output during normal protocol operation. Validate fields independent of order; superficial substring matching is insufficient.

## Laptop to gateway

```json
{"type":"CMD","command_id":"a1b2c3d4e5f64789aabbccddeeff0011","action":"LIGHT_ON"}
{"type":"CMD","command_id":"a1b2c3d4e5f64789aabbccddeeff0022","action":"LIGHT_OFF"}
{"type":"GET_STATE"}
```

Each example line is a separate message. Command IDs are exactly 32 lowercase hexadecimal characters (Python uuid4().hex). Only LIGHT_ON and LIGHT_OFF are supported; no TOGGLE.

## Gateway to laptop

```json
{"type":"ACK","command_id":"a1b2c3d4e5f64789aabbccddeeff0011","device":"LIGHT","on":true,"success":true}
{"type":"STATE","light":false}
{"type":"SENSOR","ldr":1000}
{"type":"READY","version":1}
{"type":"ERROR","command_id":"a1b2c3d4e5f64789aabbccddeeff0011","code":"COMMAND_ID_CONFLICT"}
{"type":"ERROR","command_id":null,"code":"INVALID_JSON"}
{"type":"SENSOR_STATUS","sensor":"LDR","available":false}
{"type":"SENSOR_STATUS","sensor":"LDR","available":true}
```

ACK: original command ID, device LIGHT, boolean output state and boolean success. Send only after applying GPIO for successful execution. success:false means accepted but execution failed. ACK confirms GPIO application, not independent physical illumination.

STATE: current LED output state, in response to GET_STATE. SENSOR: integer ADC value 0–4095. READY: protocol version 1, after successful initialization. ERROR: rejection before execution; valid command ID when available, otherwise null. SENSOR_STATUS: availability transition for LDR.

## Command lifecycle

Reuse CommandManager. One outstanding command; 2000 ms ACK timeout; no automatic command retries. Only matching successful ACK with expected device and state confirms execution; late, duplicate or unmatched ACKs do not update state. Explicit STATE synchronization can also establish state. A matching ERROR terminates the pending command as failure, never as success. Preserve previously confirmed state when rejection is known to precede execution; resynchronize if state is uncertain. Resynchronize after timeout or unconfirmed execution. Block new control commands until synchronization succeeds. Never replay pending commands automatically after reconnection. Successful device voice feedback only on CONFIRMED; no success feedback on STATE, ERROR or failed ACK.

Hardware Mode exposes LIGHT only; FAN is unavailable, not falsely reported OFF. Existing simulation retains both devices. Minimal CommandManager extensions are permitted only where necessary; implementation details remain to be reviewed.

## Gateway deduplication

Fixed-size RAM cache of last 64 accepted commands and results: command_id, action, on, success. New valid ID: execute, cache, return ACK. Identical ID and action: return cached original ACK without executing again. Conflicting action for cached ID: COMMAND_ID_CONFLICT, no GPIO change. Cached ACK describes original execution, not necessarily current output. Oldest entries replaced on capacity exhaustion; cache cleared on restart; no NVS. Guarantee applies only while entry remains cached.

## Error codes

- INVALID_JSON
- INVALID_COMMAND_ID
- MISSING_FIELD
- INVALID_FIELD_TYPE
- UNSUPPORTED_ACTION
- UNSUPPORTED_TYPE
- COMMAND_ID_CONFLICT
- MESSAGE_TOO_LONG

Invalid messages must not change GPIO. ERROR is pre-execution rejection. ACK success:false is accepted but unsuccessful execution. Unmatched errors must not confirm or terminate unrelated commands.

## Startup, connection and recovery

Gateway initializes GPIO26 LOW, Serial, ESP-NOW and empty cache, then sends READY. Respond to GET_STATE with current LED output. Laptop marks device state UNKNOWN on disconnect, clears pending commands on disconnect or restart, and synchronizes via GET_STATE on connection even if READY was missed. READY during operation means restart. Return to Sleep Mode on gateway disconnect or restart; require fresh activation after recovery. Use periodic GET_STATE while no command is pending to monitor gateway liveness. Do not depend on sensor traffic for gateway liveness. Serial opening may reset ESP32 via DTR/RTS; test this behavior.

## Sensor handling

Existing ESP-NOW payload example: Light Value: 1000. Validate payload and source; sensor node MAC to be identified during testing. Forward valid integer readings 0–4095 as SENSOR messages; no fabricated readings. Sampling/transmission interval 1000 ms. Gateway timeout 5000 ms after last valid reading; emit SENSOR_STATUS on availability changes and recover automatically on valid readings. Use nonblocking millis() timing and a thread-safe buffer or queue between ESP-NOW callback and serial output. Python also monitors reading freshness with 5000 ms timeout. Missing/stale readings are unavailable, not zero; zero is valid. Sensor loss must not prevent LED control. Distinguish gateway disconnected from sensor unavailable. Display raw ADC, not lux without calibration.

## Software implementation constraints

Preserve existing simulation, AI, blink recognition and feedback. Reuse CommandManager. Receive serial events even when camera is stopped, sleeping or calibrating; maintain serialized ownership of application state. pyserial is approved for later use subject to environment compatibility review; not installed by this documentation step. Use existing Arduino libraries initially; ArduinoJson may be considered if necessary for reliable parsing. No additional electronics currently required.

## Open implementation decisions

- Periodic GET_STATE interval, response deadline and missed-response threshold.
- Synchronization response correlation and handling delayed STATE messages without changing approved wire format; ensure stale responses cannot establish incorrect state.
- Startup settling/handshake timing, DTR/RTS behavior and reconnect policy.
- Sensor node MAC and exact ESP-NOW payload representation.
- Exact parser policy for extra/duplicate JSON fields and ambiguous validation error precedence.
- Final software API for partial synchronization and matching ERROR handling.

These are not new approved protocol requirements; resolve before relevant implementation.

## Verification checklist (pending unless explicitly noted)

Reported hardware PASS: gateway MAC extraction, ESP-NOW test messages, actual LDR transmission, initial stability and restart recovery, standalone LDR, standalone LED on a previous board. These are user-reported results, not new tests performed for this document.

Pending:
- Bidirectional USB Serial and concurrent ESP-NOW/Serial.
- Framing: LF/CRLF, split/coalesced lines, 256-byte boundary, oversized discard and recovery, invalid UTF-8/JSON, missing/wrong field types, unsupported types/actions, command ID validation.
- LED on current gateway: startup OFF, explicit ON/OFF, actual illumination, matching ACK, failed ACK, timeout, late/unmatched/duplicate ACK.
- Deduplication: identical replay, conflicting ID, 64-entry eviction and restart limitation.
- GET_STATE initial/reconnect/timeout synchronization, READY restart, missed READY, DTR/RTS reset, no automatic replay, gateway liveness and Sleep Mode.
- LDR bounds including zero, invalid payload/source, stale after 5000 ms, recovery, sensor loss without blocking LED, gateway disconnect.
- Software regression tests in both existing environments; preserve simulation.
- End-to-end laptop camera blink control, physical LED, LDR GUI, confirmed Arabic feedback, tracking loss and unintended-command protection.
- Final validation, documentation, presentation and approximately three-minute demo video.

Hardware sequence: T07.5 bidirectional serial, T07.6 record specification, T07.7 concurrent serial/ESP-NOW, Phase 08 firmware and standalone verification, Phase 09 integration. Software Phase 07.6 documents this agreement before parser/transport implementation.
