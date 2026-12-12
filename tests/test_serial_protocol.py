import json
import unittest

from src.serial_protocol import (
    LineBuffer, ProtocolError, decode_message, encode_command, encode_get_state,
)

CID = "a1b2c3d4e5f64789aabbccddeeff0011"


class ProtocolTests(unittest.TestCase):
    def test_commands(self):
        for action in ("LIGHT_ON", "LIGHT_OFF"):
            self.assertEqual(json.loads(encode_command(CID, action)),
                             {"type": "CMD", "command_id": CID, "action": action})
            self.assertTrue(encode_command(CID, action).endswith(b"\n"))

    def test_get_state(self):
        self.assertEqual(encode_get_state(), b'{"type":"GET_STATE"}\n')

    def test_bad_action(self):
        with self.assertRaises(ProtocolError):
            encode_command(CID, "LIGHT_TOGGLE")

    def test_bad_id(self):
        for value in (CID.upper(), "a"*31, "g"*32, None, 1):
            with self.subTest(value=value), self.assertRaises(ProtocolError):
                encode_command(value, "LIGHT_ON")

    def test_incoming(self):
        for obj in (
            {"type":"ACK","command_id":CID,"device":"LIGHT","on":True,"success":True},
            {"type":"ACK","command_id":CID,"device":"LIGHT","on":False,"success":False},
            {"type":"STATE","light":False},
            {"type":"SENSOR","ldr":0},
            {"type":"SENSOR","ldr":4095},
            {"type":"READY","version":1},
            {"type":"ERROR","command_id":None,"code":"INVALID_JSON"},
            {"type":"ERROR","command_id":CID,"code":"COMMAND_ID_CONFLICT"},
            {"type":"SENSOR_STATUS","sensor":"LDR","available":False},
            {"type":"SENSOR_STATUS","sensor":"LDR","available":True},
        ):
            with self.subTest(obj=obj):
                self.assertEqual(decode_message(json.dumps(obj).encode()), obj)

    def test_extra_fields(self):
        self.assertEqual(decode_message(b'{"extra":42,"light":true,"type":"STATE"}'),
                         {"type":"STATE","light":True})

    def test_invalid_messages(self):
        for payload in (
            b'{}', b'[]', b'null', b'{"type":1}', b'{"type":"CMD"}',
            b'{"type":"STATE"}', b'{"type":"STATE","light":1}',
            b'{"type":"STATE","light":"true"}',
            b'{"type":"READY","version":true}', b'{"type":"READY","version":2}',
            b'{"type":"ERROR","code":"INVALID_JSON"}',
            b'{"type":"ERROR","command_id":null,"code":"OTHER"}',
            b'{"type":"SENSOR_STATUS","sensor":"OTHER","available":true}',
            b'{"type":"SENSOR_STATUS","sensor":"LDR","available":0}',
            b'{"type":"ACK","command_id":"bad","device":"LIGHT","on":true,"success":true}',
            b'{"type":"ACK","command_id":"'+CID.encode()+b'","device":"FAN","on":true,"success":true}',
            b'{"type":"ACK","command_id":"'+CID.encode()+b'","device":"LIGHT","on":true,"success":1}',
        ):
            with self.subTest(payload=payload), self.assertRaises(ProtocolError):
                decode_message(payload)

    def test_firmware_diagnostics_are_outside_protocol_v1(self):
        diagnostics = (
            "GATEWAY_NOT_READY",
            "SENSOR_QUEUE_INIT_FAILED",
            "WIFI_INIT_FAILED",
            "ESP_NOW_INIT_FAILED",
            "ESP_NOW_CALLBACK_FAILED",
        )
        for code in diagnostics:
            with self.subTest(code=code):
                for command_id in (None, CID):
                    payload = json.dumps({
                        "type": "ERROR", "command_id": command_id, "code": code,
                    }).encode()
                    with self.assertRaisesRegex(ProtocolError, "^INVALID_FIELD_TYPE$"):
                        decode_message(payload)
                payload = json.dumps({"type": code}).encode()
                with self.assertRaisesRegex(ProtocolError, "^UNSUPPORTED_TYPE$"):
                    decode_message(payload)

    def test_sensor_invalid(self):
        for value in (-1, 4096, True, 1.0, "1000", None):
            with self.subTest(value=value), self.assertRaises(ProtocolError):
                decode_message(json.dumps({"type":"SENSOR","ldr":value}).encode())

    def test_invalid_json(self):
        for payload in (b'\xff', b'{', b'', b'{}{}', b'{"type":"STATE","light":true,"light":false}',
                        b'{"type":"STATE","light":true,"extra":{"a":1,"a":2}}',
                        b'{"type":"STATE","light":true,"extra":NaN}',
                        b'{"type":"STATE","light":true,"extra":Infinity}',
                        b'{"type":"STATE","light":true,"extra":-Infinity}'):
            with self.subTest(payload=payload), self.assertRaises(ProtocolError):
                decode_message(payload)

    def test_partial(self):
        buffer = LineBuffer()
        self.assertEqual(buffer.feed(b'{"type":"SEN'), [])
        self.assertEqual(buffer.feed(b'SOR","ldr":10}'), [])
        self.assertEqual(buffer.feed(b'\n')[0].message, {"type":"SENSOR","ldr":10})

    def test_multiple(self):
        results = LineBuffer().feed(b'{"type":"READY","version":1}\r\n{"type":"STATE","light":false}\n')
        self.assertEqual([r.message["type"] for r in results], ["READY", "STATE"])

    def test_boundary(self):
        base = b'{"type":"STATE","light":true}'
        payload = base + b' '*(256-len(base))
        for delimiter in (b'\n', b'\r\n'):
            buffer = LineBuffer()
            self.assertEqual(buffer.feed(payload), [])
            for byte in delimiter[:-1]:
                self.assertEqual(buffer.feed(bytes([byte])), [])
            self.assertEqual(buffer.feed(delimiter[-1:])[0].message["light"], True)

    def test_oversized_recovery(self):
        buffer = LineBuffer()
        self.assertEqual(buffer.feed(b'x'*257)[0].error, "MESSAGE_TOO_LONG")
        self.assertEqual(buffer.feed(b'x'*1000), [])
        results = buffer.feed(b'\n{"type":"STATE","light":false}\n')
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].message["light"], False)

    def test_false_cr_boundary(self):
        buffer = LineBuffer()
        self.assertEqual(buffer.feed(b'x'*256+b'\r'), [])
        self.assertEqual(buffer.feed(b'x')[0].error, "MESSAGE_TOO_LONG")
        self.assertEqual(buffer.feed(b'\n'), [])

    def test_invalid_then_valid(self):
        results = LineBuffer().feed(b'bad\n{"type":"SENSOR","ldr":0}\n')
        self.assertEqual(results[0].error, "INVALID_JSON")
        self.assertIsNone(results[0].message)
        self.assertEqual(results[1].message["ldr"], 0)

    def test_reset(self):
        buffer = LineBuffer()
        buffer.feed(b'x'*300)
        buffer.reset()
        self.assertEqual(buffer.feed(b'{"type":"READY","version":1}\n')[0].message["version"], 1)


if __name__ == "__main__":
    unittest.main()
