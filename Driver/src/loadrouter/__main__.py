"""Native Python calling-thread console for 42LoadRouter."""
import argparse
import sys

from cp2112 import CP2112
from .router import LoadRouter
from .scheduled_ping import ScheduledPing, PingTimeoutError


def console(router, *, auto_arm=False):
    # Windows console input is polled, so input() never blocks heartbeat.
    if sys.platform != "win32" or not sys.stdin.isatty():
        raise RuntimeError("Interactive CLI requires a Windows terminal; use the Python API otherwise")
    import msvcrt
    print("Commands: arm, disarm, channel 0..15, status, quit")
    print("> ", end="", flush=True)
    text = ""
    try:
        router.initialize()
        if auto_arm:
            router.arm()
        while True:
            try:
                router.tick()
            except PingTimeoutError as exc:
                print(f"\n{exc}\n> ", end="", flush=True)
            for _ in range(64):
                if not msvcrt.kbhit():
                    break
                char = msvcrt.getwch()
                if char == "\x03":
                    raise KeyboardInterrupt
                if char in ("\x00", "\xe0"):
                    if msvcrt.kbhit():
                        msvcrt.getwch()
                elif char == "\b":
                    if text:
                        text = text[:-1]
                        print("\b \b", end="", flush=True)
                elif char in ("\r", "\n"):
                    print()
                    command = text.strip().lower().split()
                    text = ""
                    if command == ["quit"]:
                        return
                    if command == ["arm"]:
                        router.arm()
                    elif command == ["disarm"]:
                        router.disarm()
                    elif command == ["status"]:
                        print(router.ping.status())
                    elif len(command) == 2 and command[0] == "channel":
                        try:
                            channel = int(command[1])
                            router._channel(channel)
                        except ValueError:
                            print("Channel must be 0..15")
                        else:
                            router.select_channel(channel)
                    elif command:
                        print("Use arm, disarm, channel N, status, or quit")
                    print("> ", end="", flush=True)
                elif char.isprintable():
                    text += char
                    print(char, end="", flush=True)
    finally:
        router.disarm()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["console", "arm", "disarm", "select", "initialize", "status"])
    parser.add_argument("--serial", required=True)
    parser.add_argument("--address", required=True, type=lambda s: int(s, 0))
    parser.add_argument("--pin", type=int, choices=range(8), default=2)
    parser.add_argument("--channel", type=int, choices=range(16), default=0)
    args = parser.parse_args()
    with CP2112.open(serial_number=args.serial) as bridge:
        ping = ScheduledPing(bridge, pin=args.pin)
        router = LoadRouter(bridge, address=args.address, ping=ping)
        try:
            if args.command in ("console", "arm"):
                console(router, auto_arm=args.command == "arm")
            elif args.command == "initialize":
                router.initialize(channel=args.channel)
            elif args.command == "disarm":
                router.disarm()
            elif args.command == "select":
                router.select_channel(args.channel)
            elif args.command == "status":
                print(f"PCA9554 input=0x{router.io.read_inputs():02X}, output=0x{router.io.read_outputs():02X}")
        except KeyboardInterrupt:
            print("\nStopped")


if __name__ == "__main__":
    main()

