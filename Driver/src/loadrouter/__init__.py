"""42LoadRouter: CP2112 master, PCA9554 slave, blocking calling-thread SW ping."""
from .router import LoadRouter
from .scheduled_ping import ScheduledPing, PingTimeoutError

__all__ = ["LoadRouter", "ScheduledPing", "PingTimeoutError"]

