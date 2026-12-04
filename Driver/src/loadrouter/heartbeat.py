"""Blocking heartbeat helper that runs on the calling thread."""
from .scheduled_ping import ScheduledPing


def run_ping(bridge, *, pin: int, stop, ready=lambda: None) -> None:
    """Block until stop is set. Never launch this in a separate worker."""
    ping = ScheduledPing(bridge, pin=pin)
    if stop.is_set():
        return
    try:
        ping.arm()
        ready()
        ping.run(step=lambda: not stop.is_set())
    finally:
        if ping.armed:
            ping.disarm()


if __name__ == "__main__":
    raise SystemExit("Use python -m loadrouter console; no standalone heartbeat worker.")

