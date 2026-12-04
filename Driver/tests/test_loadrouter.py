import unittest
from unittest.mock import Mock

from cp2112 import CP2112
from pca9554 import PCA9554
from loadrouter.router import LoadRouter
from loadrouter import ScheduledPing, PingTimeoutError
from threading import Thread
from test_driver import FakeHid


class DriverTests(unittest.TestCase):
    def test_gpio_uses_feature_report_and_preserves_other_pins(self):
        hid = FakeHid()
        hid.features[2] = bytes([2, 0x80, 0x80, 7, 12])
        cp = CP2112(hid)
        cp.configure_output_pin(0)
        self.assertEqual(hid.feature_writes, [bytes([2, 0x81, 0x81, 5, 12]), bytes([4, 0, 1])])
        self.assertEqual(hid.writes, [])

    def test_pca_config_preloads_latch_before_enabling_outputs(self):
        bus = Mock()
        io = PCA9554(bus, 0x27)
        io.configure(input_mask=0xB0, initial_output=0x40)
        self.assertEqual([c.args for c in bus.write.call_args_list],
                         [(0x27, b"\x01\x40"), (0x27, b"\x02\x00"), (0x27, b"\x03\xb0")])

    def test_masked_output_update_reads_latch_not_input(self):
        bus = Mock()
        bus.write_read.return_value = b"\xd0"
        io = PCA9554(bus, 0x20)
        io.update_outputs(mask=15, value=9)
        bus.write_read.assert_called_once_with(0x20, b"\x01", 1, timeout_s=1.0)
        bus.write.assert_called_once_with(0x20, b"\x01\xd9", timeout_s=1.0)

    def test_invalid_slave_address_and_channel_make_no_bus_writes(self):
        bus = Mock()
        with self.assertRaises(ValueError):
            PCA9554(bus, 0x40)
        router = LoadRouter(bus, address=0x20, ping=Mock())
        with self.assertRaises(ValueError):
            router.select_channel(16)
        bus.write.assert_not_called()

    def make_ping(self):
        bridge = Mock()
        now, sleeps = [0.0], []
        def advance(seconds):
            sleeps.append(seconds)
            now[0] += seconds
        return bridge, now, sleeps, ScheduledPing(bridge, clock=lambda: now[0], sleeper=advance)

    def test_blocking_tick_waits_100ms_then_toggles(self):
        bridge, now, sleeps, ping = self.make_ping()
        ping.arm()
        self.assertTrue(ping.tick())
        self.assertAlmostEqual(now[0], 0.1)
        self.assertTrue(ping.tick())
        self.assertAlmostEqual(now[0], 0.2)
        self.assertEqual(len(sleeps), 2)
        self.assertAlmostEqual(sleeps[0], 0.1)
        self.assertEqual([c.kwargs["value"] for c in bridge.write_gpio.call_args_list], [4, 0, 4])

    def test_tick_only_sleeps_for_remaining_interval(self):
        bridge, now, sleeps, ping = self.make_ping()
        ping.arm()
        now[0] = 0.04
        ping.tick()
        self.assertAlmostEqual(sleeps[0], 0.06)

    def test_disarmed_tick_blocks_without_gpio_writes(self):
        bridge, now, sleeps, ping = self.make_ping()
        self.assertFalse(ping.tick())
        self.assertEqual(sleeps, [0.1])
        bridge.write_gpio.assert_not_called()

    def test_main_loop_stall_stops_edges_and_latches_disarmed(self):
        bridge, now, sleeps, ping = self.make_ping()
        ping.arm()
        now[0] = 5.0
        self.assertEqual(bridge.write_gpio.call_count, 1)
        with self.assertRaises(PingTimeoutError):
            ping.tick()
        self.assertFalse(ping.armed)
        self.assertEqual(bridge.write_gpio.call_args.kwargs["value"], 0)
        before = bridge.write_gpio.call_count
        ping.tick()
        self.assertEqual(bridge.write_gpio.call_count, before)
        ping.arm()
        self.assertTrue(ping.armed)

    def test_router_and_ping_run_on_the_worker_that_calls_them(self):
        from threading import current_thread
        bridge, now, sleeps, ping = self.make_ping()
        bridge.write_read.side_effect = lambda address, prefix, count, **kw: b"\xb0" if prefix == b"\x03" else b"\x40"
        router = LoadRouter(bridge, address=0x27, ping=ping)
        errors, callbacks, writes = [], [], []
        bridge.write_gpio.side_effect = lambda **kw: writes.append(current_thread())
        def worker():
            try:
                router.initialize()
                router.arm()
                router.run(step=lambda: callbacks.append(current_thread()) or False)
                router.select_channel(3)
            except BaseException as exc:
                errors.append(exc)
        thread = Thread(target=worker)
        thread.start()
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(callbacks, [thread])
        self.assertTrue(writes)
        self.assertTrue(all(writer is thread for writer in writes))
        self.assertFalse(ping.armed)

    def test_ping_failure_latches_disarmed_and_attempts_low(self):
        bridge, now, sleeps, ping = self.make_ping()
        ping.arm()
        bridge.write_gpio.side_effect = [IOError("USB failure"), None]
        with self.assertRaises(IOError):
            ping.tick()
        self.assertFalse(ping.armed)
        self.assertEqual(bridge.write_gpio.call_args.kwargs, {"mask": 4, "value": 0})

    def test_blocking_run_calls_step_on_calling_thread_and_cleans_up(self):
        from threading import current_thread
        bridge, now, sleeps, ping = self.make_ping()
        steps = []
        caller = current_thread()
        def step():
            self.assertIs(current_thread(), caller)
            steps.append(now[0])
            return len(steps) < 2
        ping.arm()
        ping.run(step)
        self.assertEqual(len(steps), 2)
        self.assertAlmostEqual(steps[-1], 0.2)
        self.assertFalse(ping.armed)
        self.assertEqual(bridge.write_gpio.call_args.kwargs["value"], 0)

    def test_stalled_callback_does_not_catch_up_or_resume(self):
        bridge, now, sleeps, ping = self.make_ping()
        def stalled_step():
            now[0] += 10.0
        ping.arm()
        with self.assertRaises(PingTimeoutError):
            ping.run(stalled_step)
        self.assertFalse(ping.armed)
        # First HIGH only: no more rising edges after the callback stall.
        self.assertEqual(sum(c.kwargs["value"] == 4 for c in bridge.write_gpio.call_args_list), 1)

    def test_oversleep_disarms_without_sending_next_rising_edge(self):
        bridge, now, sleeps, ping = self.make_ping()
        ping.arm()
        ping.tick()  # LOW
        ping._sleep = lambda seconds: now.__setitem__(0, now[0] + 1.0)
        with self.assertRaises(PingTimeoutError):
            ping.tick()
        self.assertFalse(ping.armed)
        self.assertEqual(sum(c.kwargs["value"] == 4 for c in bridge.write_gpio.call_args_list), 1)

    def test_callback_exception_disarms(self):
        bridge, now, sleeps, ping = self.make_ping()
        ping.arm()
        with self.assertRaisesRegex(ValueError, "application failure"):
            ping.run(lambda: (_ for _ in ()).throw(ValueError("application failure")))
        self.assertFalse(ping.armed)
        self.assertEqual(bridge.write_gpio.call_args.kwargs["value"], 0)

    def test_slow_gpio_write_requires_rearm(self):
        bridge, now, sleeps, ping = self.make_ping()
        ping.arm()
        def slow_write(**kwargs):
            now[0] += 0.5
        bridge.write_gpio.side_effect = slow_write
        with self.assertRaises(PingTimeoutError):
            ping.tick()
        self.assertFalse(ping.armed)
        self.assertEqual(bridge.write_gpio.call_args.kwargs["value"], 0)

    def test_router_blocking_run_asserts_disable_on_timeout(self):
        bridge, now, sleeps, ping = self.make_ping()
        bridge.write_read.return_value = b"\x00"
        router = LoadRouter(bridge, address=0x27, ping=ping)
        ping.arm()
        with self.assertRaises(PingTimeoutError):
            router.run(lambda: now.__setitem__(0, now[0] + 1.0))
        self.assertEqual(bridge.write.call_args.args, (0x27, b"\x01\x40"))
        self.assertFalse(ping.armed)

    def test_disarm_stops_ping_even_when_slave_is_unreachable(self):
        bus, ping = Mock(), Mock()
        bus.write_read.side_effect = IOError("NACK")
        router = LoadRouter(bus, address=0x20, ping=ping)
        with self.assertRaises(IOError):
            router.disarm()
        ping.disarm.assert_called_once()

    def test_arm_enables_only_after_ping_ready(self):
        bus, ping, events = Mock(), Mock(), []
        bus.write_read.side_effect = lambda address, prefix, count, **kw: b"\xb0" if prefix == b"\x03" else b"\x40"
        bus.write.side_effect = lambda *a, **k: events.append(a[1])
        ping.arm.side_effect = lambda: events.append("ping ready")
        LoadRouter(bus, address=0x20, ping=ping).arm()
        self.assertEqual(events, [b"\x01\x40", "ping ready", b"\x01\x00"])


if __name__ == "__main__":
    unittest.main()

