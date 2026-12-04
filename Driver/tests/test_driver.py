from __future__ import annotations

from collections import deque
import unittest

from cp2112 import CP2112, CP2112Error, TransferError


class FakeHid:
    def __init__(self, responses: list[bytes] | None = None) -> None:
        self.writes: list[bytes] = []
        self.feature_writes: list[bytes] = []
        self.responses = deque(responses or [])
        self.features = {
            0x05: bytes([0x05, 0x0C, 0x02]),
            0x06: bytes([0x06, 0, 1, 0x86, 0xA0, 0x04, 0, 0, 0, 0, 0, 1, 0, 0]),
            0x02: bytes([0x02, 0, 0xFF, 0, 0]),
            0x03: bytes([0x03, 0xA5]),
        }
        self.closed = False

    def write(self, data: bytes) -> int:
        self.writes.append(bytes(data))
        return len(data)

    def read(self, size: int, timeout_ms: int) -> bytes:
        return self.responses.popleft() if self.responses else b""

    def get_feature_report(self, report_id: int, size: int) -> bytes:
        return self.features[report_id]

    def send_feature_report(self, data: bytes) -> int:
        self.feature_writes.append(bytes(data))
        return len(data)

    def close(self) -> None:
        self.closed = True


def status(state: int, detail: int = 5, count: int = 0) -> bytes:
    return bytes([0x16, state, detail, 0, 0]) + count.to_bytes(2, "big")


class CP2112Tests(unittest.TestCase):
    def test_configures_smbus_big_endian_payload(self) -> None:
        hid = FakeHid()
        bridge = CP2112(hid)

        bridge.configure_smbus(clock_hz=400_000, device_address=0x22, write_timeout_ms=15, retry_count=3)

        self.assertEqual(hid.feature_writes, [
            bytes([0x06, 0, 6, 0x1A, 0x80, 0x44, 0, 0, 15, 0, 0, 1, 0, 3])
        ])

    def test_write_polls_until_complete(self) -> None:
        hid = FakeHid([status(1), status(2, count=2)])
        bridge = CP2112(hid, poll_interval_s=0.0001)

        bridge.write(0x2A, b"\x10\x99")

        self.assertEqual(hid.writes, [
            bytes([0x14, 0x54, 2, 0x10, 0x99]), bytes([0x15, 1]), bytes([0x15, 1])
        ])

    def test_register_read_uses_repeated_start_and_returns_data(self) -> None:
        hid = FakeHid([status(2, count=2), bytes([0x13, 2, 2, 0xBE, 0xEF])])
        bridge = CP2112(hid)

        self.assertEqual(bridge.write_read(0x50, b"\x10", 2), b"\xBE\xEF")
        self.assertEqual(hid.writes, [
            bytes([0x11, 0xA0, 0, 2, 1, 0x10]), bytes([0x15, 1]), bytes([0x12, 0, 2])
        ])

    def test_read_collects_multiple_hid_chunks(self) -> None:
        first = bytes(range(61))
        second = b"\xA0\xA1\xA2"
        hid = FakeHid([status(2, count=64), bytes([0x13, 2, 61]) + first, bytes([0x13, 2, 3]) + second])

        self.assertEqual(CP2112(hid).read(0x30, 64), first + second)
        self.assertEqual(hid.writes[-2:], [bytes([0x12, 0, 61]), bytes([0x12, 0, 3])])

    def test_transfer_error_keeps_smbus_reason(self) -> None:
        with self.assertRaisesRegex(TransferError, "arbitration lost"):
            CP2112(FakeHid([status(3, detail=2)])).write(0x2A, b"\x00")

    def test_invalid_address_is_rejected_before_hardware_write(self) -> None:
        hid = FakeHid()
        with self.assertRaisesRegex(ValueError, "unshifted"):
            CP2112(hid).write(0xA0, b"\x00")
        self.assertFalse(hid.writes)

    def test_closed_bridge_rejects_access(self) -> None:
        hid = FakeHid()
        bridge = CP2112(hid)
        bridge.close()
        with self.assertRaisesRegex(CP2112Error, "closed"):
            bridge.read_gpio()
        self.assertTrue(hid.closed)


if __name__ == "__main__":
    unittest.main()
