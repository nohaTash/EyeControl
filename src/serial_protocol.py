"""EyeControl Serial Protocol V1. No transport or device side effects."""
import json
import re
from dataclasses import dataclass

MAX_PAYLOAD = 256
ERROR_CODES = frozenset({
    "INVALID_JSON", "INVALID_COMMAND_ID", "MISSING_FIELD",
    "INVALID_FIELD_TYPE", "UNSUPPORTED_ACTION", "UNSUPPORTED_TYPE",
    "COMMAND_ID_CONFLICT", "MESSAGE_TOO_LONG",
})


class ProtocolError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _field(obj, key, kind):
    if key not in obj:
        raise ProtocolError("MISSING_FIELD")
    value = obj[key]
    if type(value) is not kind:
        raise ProtocolError("INVALID_FIELD_TYPE")
    return value


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{32}", value):
        raise ProtocolError("INVALID_COMMAND_ID")
    return value


def _pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ProtocolError("INVALID_JSON")
        obj[key] = value
    return obj


def _constant(value):
    raise ProtocolError("INVALID_JSON")


def _encode(obj):
    data = json.dumps(obj, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(data) > MAX_PAYLOAD:
        raise ProtocolError("MESSAGE_TOO_LONG")
    return data + b"\n"


def encode_command(command_id, action):
    _id(command_id)
    if action not in ("LIGHT_ON", "LIGHT_OFF"):
        raise ProtocolError("UNSUPPORTED_ACTION")
    return _encode({"type": "CMD", "command_id": command_id, "action": action})


def encode_get_state():
    return _encode({"type": "GET_STATE"})


def decode_message(payload):
    """Decode one payload without its LF/CRLF delimiter."""
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError("MESSAGE_TOO_LONG")
    try:
        obj = json.loads(payload.decode("utf-8"), object_pairs_hook=_pairs,
                         parse_constant=_constant)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ProtocolError("INVALID_JSON") from exc
    if type(obj) is not dict:
        raise ProtocolError("INVALID_JSON")
    kind = _field(obj, "type", str)
    result = {"type": kind}
    if kind == "ACK":
        result["command_id"] = _id(_field(obj, "command_id", str))
        result["device"] = _field(obj, "device", str)
        if result["device"] != "LIGHT":
            raise ProtocolError("INVALID_FIELD_TYPE")
        result["on"] = _field(obj, "on", bool)
        result["success"] = _field(obj, "success", bool)
    elif kind == "STATE":
        result["light"] = _field(obj, "light", bool)
    elif kind == "SENSOR":
        result["ldr"] = _field(obj, "ldr", int)
        if not 0 <= result["ldr"] <= 4095:
            raise ProtocolError("INVALID_FIELD_TYPE")
    elif kind == "READY":
        result["version"] = _field(obj, "version", int)
        if result["version"] != 1:
            raise ProtocolError("INVALID_FIELD_TYPE")
    elif kind == "ERROR":
        if "command_id" not in obj:
            raise ProtocolError("MISSING_FIELD")
        result["command_id"] = None if obj["command_id"] is None else _id(obj["command_id"])
        result["code"] = _field(obj, "code", str)
        if result["code"] not in ERROR_CODES:
            raise ProtocolError("INVALID_FIELD_TYPE")
    elif kind == "SENSOR_STATUS":
        result["sensor"] = _field(obj, "sensor", str)
        if result["sensor"] != "LDR":
            raise ProtocolError("INVALID_FIELD_TYPE")
        result["available"] = _field(obj, "available", bool)
    else:
        raise ProtocolError("UNSUPPORTED_TYPE")
    return result


@dataclass(frozen=True)
class ParseResult:
    message: dict | None = None
    error: str | None = None


class LineBuffer:
    """Bounded incremental byte framing; errors never become messages."""
    def __init__(self):
        self.reset()

    def reset(self):
        self._buffer = bytearray()
        self._discard = False

    @property
    def in_progress(self):
        return bool(self._buffer) or self._discard

    def feed(self, chunk):
        results = []
        for byte in chunk:
            if byte == 10:
                if self._discard:
                    self.reset()
                    continue
                payload = bytes(self._buffer)
                self.reset()
                if payload.endswith(b"\r"):
                    payload = payload[:-1]
                try:
                    results.append(ParseResult(message=decode_message(payload)))
                except ProtocolError as exc:
                    results.append(ParseResult(error=exc.code))
            elif not self._discard:
                self._buffer.append(byte)
                size = len(self._buffer)
                if size > MAX_PAYLOAD and not (
                    size == MAX_PAYLOAD + 1 and byte == 13
                ):
                    self._buffer.clear()
                    self._discard = True
                    results.append(ParseResult(error="MESSAGE_TOO_LONG"))
        return results
