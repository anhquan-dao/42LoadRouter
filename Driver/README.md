# 42LoadRouter drivers

CP2112 USB HID / I2C master, PCA9554 slave, and native Python SW ping.
Requires Python 3.10+ and hidapi. U8 is PCA9554 as confirmed from the
ControlLogic schematic dated 2026-11-25.

## Installation

Run from this directory:

```
.venv\Scripts\python.exe -m pip install -e .
```

## Blocking calling-thread timer

ScheduledPing uses a blocking Python timer based on time.sleep() and a
monotonic clock. It creates no Windows scheduled task, subprocess, background
thread, timer thread, or separate USB owner.

arm() emits the first HIGH. tick() then blocks until the next edge deadline
and emits LOW; the following tick() blocks and emits HIGH. Each state lasts
100 ms nominally (5 Hz complete cycles). Application callback time is included
in that interval: tick() sleeps only for the remaining time.

Use router.run(step) to block while armed. After each edge it calls step() on
the calling thread. Return False from step(), call router.disarm(), or raise
an exception to exit. run() always attempts SW_DISABLE and GPIO LOW on exit.
Ctrl+C also leaves the blocking loop through normal cleanup.

If the controlling thread or callback hangs, GPIO transitions stop. The board's
hardware watchdog must disable it on missing transitions whether GPIO is HIGH
or LOW. Python cannot issue a disable write while its thread is hung. The
board watchdog response has not been measured or verified.

A late tick beyond the edge deadline plus 50 ms (configurable using
max_lateness_s) latches ping disarmed and raises PingTimeoutError.
router.tick() also attempts SW_DISABLE. Missed edges are never replayed and
recovery requires explicit re-arming. Slow timer wake-ups and GPIO writes are
checked as well. The 50 ms software tolerance is not the hardware watchdog
timeout; OS and USB timing still has jitter.

arm(), tick(), run(), and disarm() can run on any calling thread, including a
worker thread. Ping and step() execute synchronously in that caller; no extra
thread is started. Use each ping/router instance from one controlling thread;
concurrent use of the same instance is not synchronized.
The former poll() and cooperative wait() APIs have been removed.

## Python API

```python
from cp2112 import CP2112
from loadrouter import LoadRouter, ScheduledPing

def application_step():
    # Called on the calling thread after each 100 ms edge.
    # Do bounded application work and handle user commands here.
    # Return False on a user DISARM/stop request; True to continue.
    return True

with CP2112.open(serial_number="00F7CE09") as bridge:
    ping = ScheduledPing(bridge, pin=2)
    router = LoadRouter(bridge, address=0x27, ping=ping)
    try:
        router.initialize(channel=0)
        router.arm()
        router.run(step=application_step)  # blocking; Ctrl+C stops
    finally:
        router.disarm()
```

For your own blocking main loop, use router.tick() followed by your application
work. There is no need to poll every 5 ms or add a sleep:

```python
while router.ping.armed:
    router.tick()  # blocks until the next edge
    if application_step() is False:
        router.disarm()
```

Keep application work short enough to meet the next edge deadline.
ScheduledPing and LoadRouter must share the same CP2112 bridge instance.
initialize() preloads SW_DISABLE HIGH before enabling PCA9554 outputs;
arm() starts ping before releasing SW_DISABLE. Always disarm before closing
the bridge. No ping remains running after the application exits.

## Native Python console

```
.venv\\Scripts\\python.exe -m loadrouter console --serial 00F7CE09 --address 0x27 --pin 2
```

Enter arm, disarm, channel 0..15, status, or quit in the Windows terminal.
The calling thread blocks on the timer, then checks keyboard input; command
response is nominally within 100 ms plus any hardware operation time.
It initializes disarmed. The arm CLI command opens the same console initially
armed and remains running. Quit, Ctrl+C, and errors attempt cleanup.

Other one-shot commands are initialize, select --channel N, disarm, and status.
They do not maintain heartbeat. There is no install-ping command or task-name
option. The old standalone heartbeat worker has been removed. If an old task
was installed outside this workspace, stop/remove it before using this driver
so it cannot feed the pin independently.

## Wiring

- CP2112 SDA/SCL -> ControlLogic CN_IN SDA/SCL.
- GPIO2 (configurable 0..7) -> CN_IN SW_PING pin 4; connect reference ground.
- Confirm CP2112 I/O voltage and board interface levels before wiring.
- PCA9554 P0..P3 -> S0..S3, selecting decoder channel 0..15.
- PCA9554 P6 -> SW_DISABLE (HIGH disables); P4/P5/P7 remain inputs.
- Supply the fitted seven-bit address 0x20..0x27; all address straps HIGH
  means 0x27. A channel command is not relay contact feedback.

The standalone pca9554 API is retained. Masked writes read the output latch,
not the input port. CP2112 repeated-start register reads require version 2+.
GPIO writes use HID feature reports.

## Verification

Read-only physical USB/HID check:

```
.venv\Scripts\python.exe -B scripts\check_connection.py --serial 00F7CE09
```

This reads identity and bridge configuration without GPIO writes or I2C
traffic. Device 00F7CE09 passed on 2026-12-04 (device version 3).
The local .venv has Python 3.14 and hidapi 0.15.0.
This result does not validate PCA9554, pulse timing, relays, or board watchdog.

Mock tests:

```
.venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

When using an uninstalled source checkout, set PYTHONPATH to the src directory.
Tests cover blocking timer intervals, remaining-time waits, calling-thread enforcement,
callback stalls, missed deadlines, explicit re-arm after timeout, GPIO failure
cleanup, I2C operations, and router arm/disarm sequencing. Hardware ping/watchdog validation remains open.

Sources:
[NXP PCA9554](https://www.nxp.com/docs/en/data-sheet/PCA9554_9554A.pdf),
[Silicon Labs AN495](https://www.silabs.com/documents/public/application-notes/an495-cp2112-interface-specification.pdf).
