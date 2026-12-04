"""Thin, injectable HID transport boundary used by :mod:`cp2112.driver`."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class HidTransport(Protocol):
    """The subset of pyhidapi used by the CP2112 driver."""

    def write(self, data: bytes) -> int: ...
    def read(self, size: int, timeout_ms: int) -> list[int] | bytes: ...
    def get_feature_report(self, report_id: int, size: int) -> list[int] | bytes: ...
    def send_feature_report(self, data: bytes) -> int: ...
    def close(self) -> None: ...


class HidApiTransport:
    """A ``hidapi`` transport, imported lazily so tests need no USB package."""

    def __init__(self, device: object) -> None:
        self._device = device

    @classmethod
    def open(cls, vendor_id: int, product_id: int, serial_number: str | None = None,
             path: bytes | None = None) -> "HidApiTransport":
        try:
            import hid  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError("hidapi is required for hardware access. Install with: py -m pip install hidapi") from exc
        device = hid.device()
        if path is not None:
            device.open_path(path)
        else:
            device.open(vendor_id, product_id, serial_number)
        return cls(device)

    def write(self, data: bytes) -> int:
        return self._device.write(data)

    def read(self, size: int, timeout_ms: int) -> list[int] | bytes:
        return self._device.read(size, timeout_ms)

    def get_feature_report(self, report_id: int, size: int) -> list[int] | bytes:
        return self._device.get_feature_report(report_id, size)

    def send_feature_report(self, data: bytes) -> int:
        return self._device.send_feature_report(data)

    def close(self) -> None:
        self._device.close()
