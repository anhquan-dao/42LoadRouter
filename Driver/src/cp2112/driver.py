"""CP2112 raw-HID SMBus/I2C and GPIO driver based on Silicon Labs AN495."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from threading import RLock
from time import monotonic, sleep

from .transport import HidApiTransport, HidTransport


class CP2112Error(RuntimeError):
    """Base exception for CP2112 transport or protocol errors."""


class DeviceNotFoundError(CP2112Error):
    """Raised when a CP2112 cannot be opened."""


class TransferTimeoutError(CP2112Error):
    """Raised when an SMBus transfer does not complete before its deadline."""


class TransferError(CP2112Error):
    """Raised when the CP2112 reports an SMBus error."""


class _Report(IntEnum):
    GPIO_CONFIG = 0x02
    GPIO_GET = 0x03
    GPIO_SET = 0x04
    VERSION = 0x05
    SMBUS_CONFIG = 0x06
    READ_REQUEST = 0x10
    WRITE_READ_REQUEST = 0x11
    READ_FORCE_SEND = 0x12
    READ_RESPONSE = 0x13
    WRITE_REQUEST = 0x14
    TRANSFER_STATUS_REQUEST = 0x15
    TRANSFER_STATUS_RESPONSE = 0x16
    CANCEL_TRANSFER = 0x17


class _TransferState(IntEnum):
    IDLE = 0x00
    BUSY = 0x01
    COMPLETE = 0x02
    ERROR = 0x03


_STATUS_DETAIL = {
    0x00: "timeout waiting for ACK/NACK",
    0x01: "timeout while the bus was active",
    0x02: "arbitration lost",
    0x03: "read incomplete",
    0x04: "write incomplete",
    0x05: "success",
}


@dataclass(frozen=True)
class SmbusConfig:
    """Volatile CP2112 SMBus settings."""

    clock_hz: int
    device_address: int
    auto_send_read: bool
    write_timeout_ms: int
    read_timeout_ms: int
    scl_low_timeout: bool
    retry_count: int


class CP2112:
    """One CP2112 bridge.

    Use :meth:`open` for a physical bridge, or inject ``HidTransport`` for
    deterministic tests. I2C addresses are always normal, unshifted 7-bit values.
    """

    VENDOR_ID = 0x10C4
    PRODUCT_ID = 0xEA90
    MAX_READ_LENGTH = 512
    MAX_WRITE_LENGTH = 61
    MAX_WRITE_READ_PREFIX_LENGTH = 16
    _MAX_READ_CHUNK = 61

    def __init__(self, transport: HidTransport, *, poll_interval_s: float = 0.005) -> None:
        if poll_interval_s <= 0:
            raise ValueError("poll_interval_s must be positive")
        self._transport = transport
        self._poll_interval_s = poll_interval_s
        self._lock = RLock()
        self._closed = False

    @classmethod
    def open(cls, *, serial_number: str | None = None, path: bytes | None = None,
             vendor_id: int = VENDOR_ID, product_id: int = PRODUCT_ID,
             poll_interval_s: float = 0.005) -> "CP2112":
        """Open a CP2112 by VID/PID, optionally selecting USB serial or path."""
        try:
            transport = HidApiTransport.open(vendor_id, product_id, serial_number, path)
        except OSError as exc:
            selector = f" serial={serial_number!r}" if serial_number else ""
            raise DeviceNotFoundError(
                f"CP2112 {vendor_id:04X}:{product_id:04X}{selector} could not be opened"
            ) from exc
        return cls(transport, poll_interval_s=poll_interval_s)

    def __enter__(self) -> "CP2112":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._transport.close()
                self._closed = True

    @property
    def version(self) -> tuple[int, int]:
        """Return ``(part_number, device_version)``; CP2112 part is ``0x0C``."""
        response = self._get_feature(_Report.VERSION, 3)
        return response[1], response[2]

    def get_smbus_config(self) -> SmbusConfig:
        response = self._get_feature(_Report.SMBUS_CONFIG, 14)
        return SmbusConfig(
            clock_hz=int.from_bytes(response[1:5], "big"),
            device_address=response[5] >> 1,
            auto_send_read=bool(response[6]),
            write_timeout_ms=int.from_bytes(response[7:9], "big"),
            read_timeout_ms=int.from_bytes(response[9:11], "big"),
            scl_low_timeout=bool(response[11]),
            retry_count=int.from_bytes(response[12:14], "big"),
        )

    def configure_smbus(self, *, clock_hz: int = 100_000, device_address: int = 0x02,
                        auto_send_read: bool = False, write_timeout_ms: int = 0,
                        read_timeout_ms: int = 0, scl_low_timeout: bool = True,
                        retry_count: int = 0) -> None:
        """Set volatile SMBus configuration; zero timeouts/retries mean unlimited.

        This driver deliberately uses the AN495 polled-read flow, so Auto Send
        Read must stay disabled. That avoids unsolicited read reports racing
        with transfer-status reports.
        """
        if auto_send_read:
            raise ValueError("auto_send_read is unsupported; use the driver's polled-read mode (False)")
        self._validate_bridge_address(device_address)
        self._validate_range("clock_hz", clock_hz, 10_000, 400_000)
        self._validate_range("write_timeout_ms", write_timeout_ms, 0, 0xFFFF)
        self._validate_range("read_timeout_ms", read_timeout_ms, 0, 0xFFFF)
        self._validate_range("retry_count", retry_count, 0, 0xFFFF)
        report = bytes([_Report.SMBUS_CONFIG]) + clock_hz.to_bytes(4, "big") + bytes(
            [device_address << 1, int(auto_send_read)]
        ) + write_timeout_ms.to_bytes(2, "big") + read_timeout_ms.to_bytes(2, "big") + bytes(
            [int(scl_low_timeout)]
        ) + retry_count.to_bytes(2, "big")
        self._send_feature(report)

    def get_gpio_config(self) -> tuple[int, int, int, int]:
        """Return direction, push-pull, special-function masks and clock divider."""
        response = self._get_feature(_Report.GPIO_CONFIG, 5)
        return response[1], response[2], response[3], response[4]

    def configure_gpio(self, *, direction_mask: int, push_pull_mask: int = 0xFF,
                       special_function_mask: int = 0, clock_divider: int = 0) -> None:
        """Configure GPIO0..GPIO7; a direction-mask bit of one selects output."""
        for name, value in (("direction_mask", direction_mask), ("push_pull_mask", push_pull_mask),
                            ("special_function_mask", special_function_mask), ("clock_divider", clock_divider)):
            self._validate_range(name, value, 0, 0xFF)
        self._send_feature(bytes([
            _Report.GPIO_CONFIG, direction_mask, push_pull_mask, special_function_mask, clock_divider
        ]))

    def read_gpio(self) -> int:
        """Return GPIO pin state as an eight-bit mask."""
        return self._get_feature(_Report.GPIO_GET, 2)[1]

    def write_gpio(self, *, mask: int, value: int) -> None:
        """Update pins selected by ``mask``; unaffected pins retain their state."""
        self._validate_range("mask", mask, 0, 0xFF)
        self._validate_range("value", value, 0, 0xFF)
        with self._lock:
            self._send_feature(bytes([_Report.GPIO_SET, value, mask]))

    def configure_output_pin(self, pin: int, *, initial_high: bool = False) -> None:
        """Select one push-pull GPIO, preserving every other pin's configuration.

        CP2112 output latches cannot be preset while configured as inputs.
        The initial-level write follows direction configuration immediately.
        """
        self._validate_range("pin", pin, 0, 7)
        mask = 1 << pin
        with self._lock:
            direction, push_pull, special, divider = self.get_gpio_config()
            special_bit = {0: 0x02, 1: 0x04, 7: 0x01}.get(pin, 0)
            self.configure_gpio(direction_mask=direction | mask, push_pull_mask=push_pull | mask,
                                special_function_mask=special & ~special_bit, clock_divider=divider)
            self.write_gpio(mask=mask, value=mask if initial_high else 0)

    def write(self, address: int, data: bytes | bytearray | memoryview, *, timeout_s: float = 1.0) -> None:
        """Write up to 61 raw bytes to an I2C slave."""
        payload = bytes(data)
        self._validate_address(address)
        if not 1 <= len(payload) <= self.MAX_WRITE_LENGTH:
            raise ValueError(f"CP2112 writes must contain 1..{self.MAX_WRITE_LENGTH} bytes")
        with self._lock:
            self._write(bytes([_Report.WRITE_REQUEST, address << 1, len(payload)]) + payload)
            self._wait_for_transfer(timeout_s)

    def read(self, address: int, length: int, *, timeout_s: float = 1.0) -> bytes:
        """Read 1..512 raw bytes from an I2C slave."""
        self._validate_address(address)
        self._validate_read_length(length)
        with self._lock:
            self._write(bytes([_Report.READ_REQUEST, address << 1]) + length.to_bytes(2, "big"))
            self._wait_for_transfer(timeout_s)
            return self._collect_read(length, timeout_s)

    def write_read(self, address: int, prefix: bytes | bytearray | memoryview, read_length: int,
                   *, timeout_s: float = 1.0) -> bytes:
        """Write 0..16 prefix bytes and issue a repeated-start read of 1..512 bytes."""
        prefix_bytes = bytes(prefix)
        self._validate_address(address)
        self._validate_read_length(read_length)
        if len(prefix_bytes) > self.MAX_WRITE_READ_PREFIX_LENGTH:
            raise ValueError(f"combined-transfer prefixes must be <= {self.MAX_WRITE_READ_PREFIX_LENGTH} bytes")
        if self.version[1] < 2:
            raise CP2112Error("CP2112 device version 1 does not support repeated-start write/read")
        report = (bytes([_Report.WRITE_READ_REQUEST, address << 1]) + read_length.to_bytes(2, "big")
                  + bytes([len(prefix_bytes)]) + prefix_bytes)
        with self._lock:
            self._write(report)
            self._wait_for_transfer(timeout_s)
            return self._collect_read(read_length, timeout_s)

    def cancel_transfer(self) -> None:
        """Request cancellation of the active transfer, if there is one."""
        with self._lock:
            self._write(bytes([_Report.CANCEL_TRANSFER, 0x01]))

    def _collect_read(self, expected_length: int, timeout_s: float) -> bytes:
        deadline = self._deadline(timeout_s)
        result = bytearray()
        while len(result) < expected_length:
            requested = min(self._MAX_READ_CHUNK, expected_length - len(result))
            self._write(bytes([_Report.READ_FORCE_SEND]) + requested.to_bytes(2, "big"))
            response = self._read_expected(_Report.READ_RESPONSE, deadline)
            if len(response) < 3:
                raise CP2112Error("short Data Read Response")
            state, data_length = response[1], response[2]
            if state == _TransferState.ERROR:
                raise TransferError("CP2112 reported an error while returning read data")
            if data_length > self._MAX_READ_CHUNK or len(response) < 3 + data_length:
                raise CP2112Error("malformed Data Read Response")
            if data_length == 0:
                raise CP2112Error("CP2112 returned no data before the read completed")
            result.extend(response[3:3 + data_length])
            if len(result) > expected_length:
                raise CP2112Error("CP2112 returned more data than requested")
        return bytes(result)

    def _wait_for_transfer(self, timeout_s: float) -> int:
        deadline = self._deadline(timeout_s)
        while True:
            self._write(bytes([_Report.TRANSFER_STATUS_REQUEST, 0x01]))
            response = self._read_expected(_Report.TRANSFER_STATUS_RESPONSE, deadline)
            if len(response) < 7:
                raise CP2112Error("short Transfer Status Response")
            state, detail = response[1], response[2]
            count = int.from_bytes(response[5:7], "big")
            if state == _TransferState.BUSY:
                self._sleep_until(deadline)
                continue
            if state == _TransferState.COMPLETE and detail == 0x05:
                return count
            if state == _TransferState.ERROR or detail != 0x05:
                raise TransferError(f"SMBus transfer failed: {_STATUS_DETAIL.get(detail, f'unknown status 0x{detail:02X}')}")
            raise CP2112Error(f"unexpected CP2112 transfer state 0x{state:02X}")

    def _read_expected(self, expected_report: _Report, deadline: float) -> bytes:
        while True:
            remaining_ms = int((deadline - monotonic()) * 1000)
            if remaining_ms <= 0:
                raise TransferTimeoutError("timed out waiting for CP2112 response")
            response = bytes(self._transport.read(64, min(remaining_ms, 50)))
            if not response:
                continue
            if response[0] != expected_report:
                raise CP2112Error(f"unexpected CP2112 report 0x{response[0]:02X}; expected 0x{expected_report:02X}")
            return response

    def _get_feature(self, report: _Report, size: int) -> bytes:
        with self._lock:
            self._ensure_open()
            response = bytes(self._transport.get_feature_report(int(report), size))
        if len(response) < size or response[0] != report:
            raise CP2112Error(f"invalid feature response for report 0x{report:02X}")
        return response

    def _send_feature(self, data: bytes) -> None:
        with self._lock:
            self._ensure_open()
            written = self._transport.send_feature_report(data)
        if written not in (None, len(data)):
            raise CP2112Error(f"short HID feature write: expected {len(data)}, got {written}")

    def _write(self, data: bytes) -> None:
        self._ensure_open()
        written = self._transport.write(data)
        if written not in (None, len(data)):
            raise CP2112Error(f"short HID interrupt write: expected {len(data)}, got {written}")

    def _ensure_open(self) -> None:
        if self._closed:
            raise CP2112Error("CP2112 bridge is closed")

    @staticmethod
    def _validate_address(address: int) -> None:
        if not isinstance(address, int) or not 0x08 <= address <= 0x77:
            raise ValueError("address must be an unshifted 7-bit I2C address in 0x08..0x77")

    @staticmethod
    def _validate_bridge_address(address: int) -> None:
        # This is CP2112's own (normally unused) SMBus slave address. AN495's
        # default is 0x02, so it must not use the stricter target-device rule.
        if not isinstance(address, int) or not 0 <= address <= 0x7F:
            raise ValueError("device_address must be an unshifted 7-bit address in 0x00..0x7F")

    @classmethod
    def _validate_read_length(cls, length: int) -> None:
        if not isinstance(length, int) or not 1 <= length <= cls.MAX_READ_LENGTH:
            raise ValueError(f"CP2112 reads must request 1..{cls.MAX_READ_LENGTH} bytes")

    @staticmethod
    def _validate_range(name: str, value: int, lower: int, upper: int) -> None:
        if not isinstance(value, int) or not lower <= value <= upper:
            raise ValueError(f"{name} must be an integer in {lower}..{upper}")

    @staticmethod
    def _deadline(timeout_s: float) -> float:
        if timeout_s <= 0:
            raise ValueError("timeout_s must be positive")
        return monotonic() + timeout_s

    def _sleep_until(self, deadline: float) -> None:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TransferTimeoutError("timed out waiting for CP2112 transfer completion")
        sleep(min(self._poll_interval_s, remaining))
