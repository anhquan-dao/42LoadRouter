"""Blocking calling-thread timer for CP2112 SW ping."""
import math
from time import monotonic, sleep


class PingTimeoutError(RuntimeError):
    """An edge deadline was missed; an explicit re-arm is required."""


class ScheduledPing:
    """100 ms HIGH / 100 ms LOW using blocking calling-thread sleeps.

    arm() emits the first HIGH; tick() waits for and emits the next edge.
    run(step) blocks while armed, invoking step on this same thread after each
    edge. No background thread, process, OS task, or asynchronous timer is used.
    """
    INTERVAL_S = 0.1

    def __init__(self, bridge, *, pin: int = 2, max_lateness_s: float = 0.05,
                 clock=monotonic, sleeper=sleep):
        if type(pin) is not int or not 0 <= pin <= 7:
            raise ValueError("pin must be 0..7")
        if not math.isfinite(max_lateness_s) or max_lateness_s < 0:
            raise ValueError("max_lateness_s must be finite and nonnegative")
        self.bridge = bridge
        self.pin = pin
        self._mask = 1 << pin
        self._clock, self._sleep = clock, sleeper
        self._max_lateness_s = max_lateness_s
        self._armed = False
        self._high = False
        self._next_edge = 0.0

    @property
    def armed(self) -> bool:
        return self._armed

    def status(self) -> str:
        return "Armed" if self._armed else "Disarmed"

    def arm(self) -> None:
        if self._armed:
            return
        try:
            self.bridge.configure_output_pin(self.pin, initial_high=False)
            self.bridge.write_gpio(mask=self._mask, value=self._mask)
        except BaseException:
            self.disarm()
            raise
        self._high = True
        self._next_edge = self._clock() + self.INTERVAL_S
        self._armed = True

    def disarm(self) -> None:
        """Clear software state first, then attempt to drive the output LOW."""
        self._armed = False
        self._high = False
        self.bridge.write_gpio(mask=self._mask, value=0)

    def _check_deadline(self) -> None:
        if self._clock() > self._next_edge + self._max_lateness_s:
            self.disarm()
            raise PingTimeoutError("SW ping deadline missed; explicit re-arm required")

    def tick(self) -> bool:
        """Block until the next edge, emit it, and return True.

        When disarmed, block for 100 ms without GPIO writes and return False.
        This also supports an interactive main loop that can arm/disarm.
        """
        if not self._armed:
            self._sleep(self.INTERVAL_S)
            return False
        self._check_deadline()
        while self._armed:
            remaining = self._next_edge - self._clock()
            if remaining <= 0:
                break
            self._sleep(remaining)
        # The output may have been disarmed during sleep.
        if not self._armed:
            return False
        self._check_deadline()
        try:
            self.bridge.write_gpio(mask=self._mask, value=0 if self._high else self._mask)
        except BaseException:
            self.disarm()
            raise
        self._check_deadline()
        self._high = not self._high
        # Never replay missed edges. Allow 100 ms from this completed write.
        self._next_edge = self._clock() + self.INTERVAL_S
        return True

    def run(self, step=None) -> None:
        """Block while armed; step() runs here after each edge.

        Return False from step(), call disarm(), or raise to stop. This method
        always attempts LOW on exit, including Ctrl+C and callback errors.
        """
        try:
            while self._armed:
                if self.tick() and step is not None and step() is False:
                    break
        finally:
            self.disarm()

