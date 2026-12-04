"""NXP PCA9554 eight-bit I2C GPIO slave driver."""
from threading import RLock
from typing import Protocol


class I2CMaster(Protocol):
    def write(self, address: int, data: bytes, *, timeout_s: float = 1.0) -> None: ...
    def write_read(self, address: int, prefix: bytes, read_length: int,
                   *, timeout_s: float = 1.0) -> bytes: ...


class PCA9554:
    INPUT = 0
    OUTPUT = 1
    POLARITY = 2
    CONFIGURATION = 3

    def __init__(self, bus: I2CMaster, address: int, *, timeout_s: float = 1.0):
        if type(address) is not int or not 0x20 <= address <= 0x27:
            raise ValueError("PCA9554 address must be 0x20..0x27 (not PCA9554A)")
        self.bus, self.address, self.timeout_s = bus, address, timeout_s
        self._lock = RLock()

    def read_register(self, register: int) -> int:
        if register not in range(4):
            raise ValueError("register must be 0..3")
        with self._lock:
            data = self.bus.write_read(self.address, bytes([register]), 1, timeout_s=self.timeout_s)
            if len(data) != 1:
                raise IOError("PCA9554 register read returned an invalid length")
            return data[0]

    def write_register(self, register: int, value: int) -> None:
        if register not in (self.OUTPUT, self.POLARITY, self.CONFIGURATION):
            raise ValueError("only registers 1..3 are writable")
        self._byte(value)
        with self._lock:
            self.bus.write(self.address, bytes([register, value]), timeout_s=self.timeout_s)

    def read_inputs(self) -> int:
        return self.read_register(self.INPUT)

    def read_outputs(self) -> int:
        return self.read_register(self.OUTPUT)

    def configure(self, *, input_mask: int, initial_output: int, polarity_mask: int = 0) -> None:
        """Preload the output latch before enabling outputs; 1=input, 0=output."""
        for value in (input_mask, initial_output, polarity_mask):
            self._byte(value)
        with self._lock:
            self.write_register(self.OUTPUT, initial_output)
            self.write_register(self.POLARITY, polarity_mask)
            self.write_register(self.CONFIGURATION, input_mask)

    def update_outputs(self, *, mask: int, value: int) -> None:
        """Read the OUTPUT latch (not INPUT) and preserve unrelated bits."""
        self._byte(mask)
        self._byte(value)
        with self._lock:
            old = self.read_outputs()
            self.write_register(self.OUTPUT, (old & ~mask) | (value & mask))

    @staticmethod
    def _byte(value: int) -> None:
        if type(value) is not int or not 0 <= value <= 255:
            raise ValueError("expected an integer byte (0..255)")

