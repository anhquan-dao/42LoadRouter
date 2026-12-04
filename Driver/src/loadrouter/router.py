"""ControlLogic revision 2026-11-25: P0..P3=S0..S3, P6=SW_DISABLE."""
from pca9554 import PCA9554
from .scheduled_ping import ScheduledPing, PingTimeoutError


class LoadRouter:
    CHANNEL_MASK = 0x0F
    DISABLE_MASK = 0x40

    def __init__(self, bridge, *, address: int, ping: ScheduledPing):
        self.bridge = bridge
        self.io = PCA9554(bridge, address)
        self.ping = ping

    def initialize(self, *, channel: int = 0) -> None:
        """Configure I2C and outputs while asserting SW_DISABLE; never arm implicitly."""
        self._channel(channel)
        if self.ping.armed:
            raise RuntimeError("disarm before initializing the router")
        self.bridge.configure_smbus(clock_hz=100_000, write_timeout_ms=200,
                                    read_timeout_ms=200, retry_count=3)
        self.io.configure(input_mask=0xB0, initial_output=self.DISABLE_MASK | channel)

    def select_channel(self, channel: int) -> None:
        """Select decoder channel 0..15 in one output-latch write."""
        self._channel(channel)
        self._require_initialized()
        self.io.update_outputs(mask=self.CHANNEL_MASK, value=channel)

    def arm(self) -> None:
        """Start ping, then release SW_DISABLE; caller must run() or tick()."""
        self._require_initialized()
        self.io.update_outputs(mask=self.DISABLE_MASK, value=self.DISABLE_MASK)
        try:
            self.ping.arm()
            self.io.update_outputs(mask=self.DISABLE_MASK, value=0)
        except BaseException:
            self.ping.disarm()
            raise

    def _require_initialized(self) -> None:
        if self.io.read_register(PCA9554.CONFIGURATION) & (self.CHANNEL_MASK | self.DISABLE_MASK):
            raise RuntimeError("router outputs are inputs; call initialize() while disarmed first")

    def disarm(self) -> None:
        """Assert SW_DISABLE and stop ping even if the I2C write fails."""
        try:
            self.io.update_outputs(mask=self.DISABLE_MASK, value=self.DISABLE_MASK)
        finally:
            self.ping.disarm()

    def tick(self) -> bool:
        """Block until the next ping edge on the calling thread."""
        try:
            return self.ping.tick()
        except (PingTimeoutError, OSError, RuntimeError):
            self.disarm()
            raise

    def run(self, step=None) -> None:
        """Block while armed, running an optional application step after each edge.

        A False return from step() requests a clean stop. Its execution is on
        the calling thread, so a hung step also stops heartbeat.
        """
        try:
            while self.ping.armed:
                if self.tick() and step is not None and step() is False:
                    break
        finally:
            self.disarm()

    @staticmethod
    def _channel(channel: int) -> None:
        if type(channel) is not int or not 0 <= channel < 16:
            raise ValueError("channel must be 0..15")

