"""Checks nova_sds011 through a pty, using only its public API.

    python -m unittest discover -s harness        (POSIX only)

Expected bytes are literals copied from Nova's protocol PDF, never built by the library.
"""

from __future__ import annotations

import threading
import time
import unittest

import serial
from sds011_sim import Device, Simulator, corrupt, counter, drop, intact, prefix, truncate

from nova_sds011 import SDS011, FirmwareVersion, Measurement, ReportingMode, SensorTimeout

A160 = b"\xa1\x60"
SPEC_READING = Measurement(pm25=123.6, pm10=261.8, device_id=A160)
TIMEOUT = 0.15


def h(text: str) -> bytes:
    return bytes.fromhex(text)


class HarnessCase(unittest.TestCase):
    def start(self, *devices: Device, **options: float) -> Simulator:
        sim = Simulator(*devices, **options)
        sim.__enter__()
        self.addCleanup(sim.__exit__, None, None, None)
        self.addCleanup(lambda: self.assertEqual(sim.rejected, b"", "malformed command sent"))
        return sim

    def open(self, sim: Simulator, **options: object) -> SDS011:
        sensor = SDS011(sim.port, **{"timeout": TIMEOUT, **options})  # type: ignore[arg-type]
        self.addCleanup(sensor.close)
        return sensor


class SpecExamples(HarnessCase):
    """Every worked example in the protocol document, in both directions."""

    def exchange(self, device: Device, command: str, action, device_id: bytes = A160) -> object:
        sim = self.start(device)
        result = action(self.open(sim, device_id=device_id))
        self.assertEqual([c.hex() for c in sim.received], [h(command).hex()])
        return result

    def test_get_reporting_mode_broadcast(self) -> None:
        for query_mode, expected in ((False, ReportingMode.ACTIVE), (True, ReportingMode.QUERY)):
            with self.subTest(expected):
                mode = self.exchange(
                    Device(query_mode=query_mode),
                    "AA B4 02 00 00 00 00 00 00 00 00 00 00 00 00 FF FF 00 AB",
                    lambda s: s.get_reporting_mode(),
                    b"\xff\xff",
                )
                self.assertEqual(mode, expected)

    def test_set_query_mode(self) -> None:
        device = Device()
        self.exchange(
            device,
            "AA B4 02 01 01 00 00 00 00 00 00 00 00 00 00 A1 60 05 AB",
            lambda s: s.set_reporting_mode(ReportingMode.QUERY),
        )
        self.assertTrue(device.query_mode)

    def test_query_broadcast(self) -> None:
        reading = self.exchange(
            Device(query_mode=True),
            "AA B4 04 00 00 00 00 00 00 00 00 00 00 00 00 FF FF 02 AB",
            lambda s: s.query(),
            b"\xff\xff",
        )
        self.assertEqual(reading, SPEC_READING)

    def test_query_one_sensor(self) -> None:
        reading = self.exchange(
            Device(query_mode=True),
            "AA B4 04 00 00 00 00 00 00 00 00 00 00 00 00 A1 60 05 AB",
            lambda s: s.query(),
        )
        self.assertEqual(reading, SPEC_READING)

    def test_set_device_id(self) -> None:
        device = Device()
        self.exchange(
            device,
            "AA B4 05 00 00 00 00 00 00 00 00 00 00 A0 01 A1 60 A7 AB",
            lambda s: s.set_device_id(b"\xa0\x01"),
        )
        self.assertEqual(device.id, b"\xa0\x01")

    def test_sleep(self) -> None:
        device = Device()
        self.exchange(
            device, "AA B4 06 01 00 00 00 00 00 00 00 00 00 00 00 A1 60 08 AB", lambda s: s.sleep()
        )
        self.assertFalse(device.awake)

    def test_wake(self) -> None:
        device = Device(awake=False)
        self.exchange(
            device, "AA B4 06 01 01 00 00 00 00 00 00 00 00 00 00 A1 60 09 AB", lambda s: s.wake()
        )
        self.assertTrue(device.awake)

    def test_is_awake(self) -> None:
        for awake in (True, False):
            with self.subTest(awake=awake):
                answer = self.exchange(
                    Device(awake=awake, answers_sleep_query_when_asleep=True),
                    "AA B4 06 00 00 00 00 00 00 00 00 00 00 00 00 A1 60 07 AB",
                    lambda s: s.is_awake(),
                )
                self.assertIs(answer, awake)

    def test_set_working_period(self) -> None:
        for minutes, command in (
            (1, "AA B4 08 01 01 00 00 00 00 00 00 00 00 00 00 A1 60 0B AB"),
            (0, "AA B4 08 01 00 00 00 00 00 00 00 00 00 00 00 A1 60 0A AB"),
        ):
            with self.subTest(minutes=minutes):
                device = Device(period=9)
                self.exchange(device, command, lambda s, m=minutes: s.set_working_period(m))
                self.assertEqual(device.period, minutes)

    def test_get_working_period(self) -> None:
        minutes = self.exchange(
            Device(period=2),
            "AA B4 08 00 00 00 00 00 00 00 00 00 00 00 00 A1 60 09 AB",
            lambda s: s.get_working_period(),
        )
        self.assertEqual(minutes, 2)

    def test_firmware_version(self) -> None:
        version = self.exchange(
            Device(),
            "AA B4 07 00 00 00 00 00 00 00 00 00 00 00 00 A1 60 08 AB",
            lambda s: s.get_firmware_version(),
        )
        self.assertEqual(version, FirmwareVersion(2015, 7, 10))
        self.assertEqual(str(version), "2015-07-10")

    def test_simulator_replies_match_the_spec(self) -> None:
        """Guards the harness itself: its replies are the document's reply bytes."""
        cases = [
            (Device(), "02 00 00", "AA C5 02 00 00 00 A1 60 03 AB"),
            (Device(), "02 01 01", "AA C5 02 01 01 00 A1 60 05 AB"),
            (Device(), "04 00 00", "AA C0 D4 04 3A 0A A1 60 1D AB"),
            (Device(), "06 01 00", "AA C5 06 01 00 00 A1 60 08 AB"),
            (Device(), "06 01 01", "AA C5 06 01 01 00 A1 60 09 AB"),
            (Device(), "06 00 00", "AA C5 06 00 01 00 A1 60 08 AB"),
            (Device(), "08 01 01", "AA C5 08 01 01 00 A1 60 0B AB"),
            (Device(period=2), "08 00 00", "AA C5 08 00 02 00 A1 60 0B AB"),
            (Device(), "07 00 00", "AA C5 07 0F 07 0A A1 60 28 AB"),
        ]
        for device, command, reply in cases:
            with self.subTest(command):
                sent = h("AA B4") + h(command) + bytes(10) + h("FF FF 00 AB")
                self.assertEqual(device.handle(sent).hex(), h(reply).hex())


class LineFaults(HarnessCase):
    def query_after(self, *faults, **options: object) -> tuple[Simulator, SDS011, Measurement]:
        sim = self.start(Device(query_mode=True))
        sensor = self.open(sim, **options)
        sim.faults.extend(faults)
        return sim, sensor, sensor.query()

    def test_noise_before_a_reply_costs_nothing(self) -> None:
        noises = ["00", "AA", "AA C0", "AA C0 D4 04 3A", "AA AA AA", "AA B4 FF AB 00 11 22 33 44"]
        for noise in noises:
            with self.subTest(noise):
                sim, _, reading = self.query_after(prefix(h(noise)), retries=0)
                self.assertEqual(reading, SPEC_READING)
                self.assertEqual(len(sim.received), 1)

    def test_lost_or_damaged_reply_is_retried(self) -> None:
        for name, fault in (("drop", drop), ("corrupt", corrupt), ("truncate", truncate(6))):
            with self.subTest(name):
                sim, _, reading = self.query_after(fault)
                self.assertEqual(reading, SPEC_READING)
                self.assertEqual(len(sim.received), 2)

    def test_retry_count_is_honoured(self) -> None:
        for retries in (0, 1, 2, 3):
            with self.subTest(retries=retries):
                sim = self.start(Device(awake=False))
                with self.assertRaises(SensorTimeout):
                    self.open(sim, retries=retries, timeout=0.05).query()
                time.sleep(0.02)
                self.assertEqual(len(sim.received), retries + 1)

    def test_corrupt_reply_is_never_returned(self) -> None:
        with self.assertRaises(SensorTimeout) as caught:
            self.query_after(corrupt, corrupt)
        self.assertIn("aa c0 d4 04 3b 0a a1 60 1d ab", str(caught.exception))

    def test_wrong_tail_is_rejected_on_measurements(self) -> None:
        with self.assertRaises(SensorTimeout):
            self.query_after(lambda reply: reply[:9] + b"\xff", retries=0)

    def test_payload_containing_header_and_tail_bytes(self) -> None:
        sim = self.start(Device(id=b"\xaa\xc0", query_mode=True, measure=lambda: (0xC0AA, 0xABAA)))
        sensor = self.open(sim, retries=0)
        for noise in (b"", b"\xaa"):
            sim.faults.append(prefix(noise))
            self.assertEqual(sensor.query(), Measurement(4932.2, 4394.6, b"\xaa\xc0"))

    def test_late_reply_is_not_taken_for_the_next_one(self) -> None:
        sim = self.start(Device(query_mode=True, measure=counter(100)))
        sensor = self.open(sim, retries=0)
        sim.reply_delay = TIMEOUT + 0.05
        with self.assertRaises(SensorTimeout):
            sensor.query()
        time.sleep(0.1)
        sim.reply_delay = 0
        self.assertEqual(sensor.query().pm25, 10.1)

    def test_acknowledgement_is_never_read_as_dust(self) -> None:
        sim = self.start(Device(query_mode=True))
        sensor = self.open(sim, retries=0)
        sim.faults.append(prefix(h("AA C5 02 01 01 00 A1 60 05 AB")))
        self.assertEqual(sensor.query(), SPEC_READING)

    def test_setting_not_confirmed_is_an_error(self) -> None:
        sim = self.start(Device(query_mode=True))
        sensor = self.open(sim, retries=0)
        sim.faults.append(lambda reply: h("AA C5 08 01 07 00 A1 60 11 AB"))
        with self.assertRaises(SensorTimeout):
            sensor.set_working_period(5)


class SleepBehaviour(HarnessCase):
    def test_everything_but_wake_times_out_while_asleep(self) -> None:
        sim = self.start(Device(awake=False))
        sensor = self.open(sim, retries=0)
        for action in (sensor.query, sensor.read, sensor.is_awake, sensor.get_working_period,
                       lambda: sensor.set_working_period(5)):  # fmt: skip
            started = time.monotonic()
            with self.assertRaisesRegex(SensorTimeout, "nothing received"):
                action()
            self.assertLess(time.monotonic() - started, TIMEOUT + 0.15)
        sensor.wake()
        self.assertEqual(sensor.query(), SPEC_READING)

    def test_wake_survives_missing_or_garbled_first_reply(self) -> None:
        for name, fault in (("missing", drop), ("garbled", lambda r: h("00 7F AA 13 C5"))):
            with self.subTest(name):
                sim = self.start(Device(awake=False))
                sim.faults.append(fault)
                self.open(sim, retries=0).wake()

    def test_firmware_with_bad_tail_on_sleep_replies(self) -> None:
        sensor = self.open(self.start(Device(bad_sleep_tail=True)), retries=0)
        sensor.sleep()
        sensor.wake()
        self.assertTrue(sensor.is_awake())

    def test_measure_sleeps_again_even_on_failure(self) -> None:
        device = Device(query_mode=True, awake=False)
        sim = self.start(device)
        sensor = self.open(sim, retries=0)
        self.assertEqual(sensor.measure(warmup=0.05), SPEC_READING)
        self.assertFalse(device.awake)
        sim.faults.extend([intact, drop])
        with self.assertRaises(SensorTimeout):
            sensor.measure(warmup=0)
        self.assertFalse(device.awake)


class ActiveMode(HarnessCase):
    def test_read_returns_every_report_in_order(self) -> None:
        sim = self.start(Device(measure=counter(100)), interval=0.05)
        sensor = self.open(sim)
        first = round(sensor.read().pm25 * 10)
        rest = [round(sensor.read().pm25 * 10) for _ in range(9)]
        self.assertEqual(rest, list(range(first + 1, first + 10)))
        self.assertEqual(sim.received, [])

    def test_read_is_not_stale_after_a_pause(self) -> None:
        sim = self.start(Device(measure=counter(100)), interval=0.03)
        sensor = self.open(sim)
        first = sensor.read().pm25
        time.sleep(0.3)
        self.assertGreater(sensor.read().pm25, first + 0.5)

    def test_commands_work_between_reports(self) -> None:
        device = Device(measure=counter(100))
        sensor = self.open(self.start(device, interval=0.012))
        for minutes in range(1, 11):
            sensor.set_working_period(0)
            self.assertEqual(sensor.get_working_period(), 0)
            self.assertEqual(sensor.get_firmware_version(), (2015, 7, 10), minutes)
        sensor.set_reporting_mode(ReportingMode.QUERY)
        self.assertEqual(sensor.get_reporting_mode(), ReportingMode.QUERY)

    def test_readings_loses_nothing(self) -> None:
        """Neither while the program is busy, nor while commands are sent and lost."""
        sim = self.start(Device(measure=counter(100)), interval=0.02)
        sensor = self.open(sim, timeout=0.1)
        stream = sensor.readings()
        got = [next(stream)]
        for _ in range(5):
            time.sleep(0.1)
            sim.faults.append(drop)
            sensor.set_working_period(0)
            sensor.get_firmware_version()
            got += [next(stream) for _ in range(4)]
        got += [next(stream) for _ in range(40)]
        values = [round(m.pm25 * 10) if m else None for m in got]
        self.assertEqual(values, list(range(100, 100 + len(values))))

    def test_readings_reports_silence_and_recovers(self) -> None:
        sim = self.start(Device(), interval=0.02)
        sensor = self.open(sim, timeout=0.1)
        stream = sensor.readings()
        self.assertEqual(next(stream), SPEC_READING)
        sensor.sleep()
        self.assertIn(None, [next(stream) for _ in range(5)])
        started = time.monotonic()
        self.assertIsNone(next(stream))
        self.assertGreater(time.monotonic() - started, 0.09)
        sensor.wake()
        self.assertEqual(next(stream), SPEC_READING)

    def test_nothing_is_kept_after_readings_ends(self) -> None:
        sim = self.start(Device(measure=counter(100)), interval=0.02)
        sensor = self.open(sim)
        stream = sensor.readings()
        first = next(stream)
        assert first is not None
        stream.close()  # type: ignore[attr-defined]
        time.sleep(0.3)
        self.assertGreater(next(sensor.readings()).pm25, first.pm25)  # type: ignore[union-attr]
        time.sleep(0.3)
        self.assertGreater(sensor.read().pm25, first.pm25 + 2)

    def test_damaged_frames_are_counted(self) -> None:
        sim = self.start(Device(query_mode=True))
        sensor = self.open(sim)
        sensor.query()
        self.assertEqual(sensor.damaged, 0)
        sim.faults.append(corrupt)
        sensor.query()
        self.assertEqual(sensor.damaged, 1)

    def test_read_waits_for_a_working_period(self) -> None:
        device = Device()
        sensor = self.open(self.start(device, interval=0.02, minute=0.4))
        sensor.set_working_period(1)
        sensor.read()
        with self.assertRaises(SensorTimeout):
            sensor.read()
        self.assertEqual(sensor.read(timeout=1), SPEC_READING)


class SeveralSensors(HarnessCase):
    def setUp(self) -> None:
        self.a = Device(id=A160, query_mode=True, measure=lambda: (100, 100))
        self.b = Device(id=b"\xb2\x71", query_mode=True, measure=lambda: (900, 900))
        self.sim = self.start(self.a, self.b)

    def test_only_the_addressed_sensor_is_used(self) -> None:
        # Drivers share one line by sharing one open port.
        with serial.Serial(self.sim.port, timeout=0.05) as port:
            SDS011(port, timeout=TIMEOUT).query()  # Both answer; one reply is left unread.
            a = SDS011(port, device_id=self.a.id, timeout=TIMEOUT)
            b = SDS011(port, device_id=self.b.id, timeout=TIMEOUT)
            for _ in range(3):
                self.assertEqual((a.query().pm25, b.query().pm25), (10.0, 90.0))
            a.sleep()
        self.assertEqual((self.a.awake, self.b.awake), (False, True))


class DeviceId(HarnessCase):
    def test_driver_follows_the_new_id(self) -> None:
        sensor = self.open(self.start(Device(query_mode=True)), device_id=A160)
        sensor.set_device_id(b"\xa0\x01")
        self.assertEqual(sensor.query().device_id, b"\xa0\x01")

    def test_lost_reply_to_an_id_change_is_recovered(self) -> None:
        sim = self.start(Device(query_mode=True))
        sensor = self.open(sim, device_id=A160)
        sim.faults.append(drop)
        sensor.set_device_id(b"\xa0\x01")
        self.assertEqual(sensor.query().device_id, b"\xa0\x01")

    def test_failed_id_change_keeps_the_old_one(self) -> None:
        sensor = self.open(self.start(Device(awake=False)), device_id=A160, retries=0)
        with self.assertRaisesRegex(SensorTimeout, "DEVICE_ID"):
            sensor.set_device_id(b"\xa0\x01")
        self.assertEqual(sensor.device_id, A160)


class PortHandling(HarnessCase):
    def test_opening_and_closing_sends_nothing(self) -> None:
        sim = self.start(Device())
        with SDS011(sim.port):
            time.sleep(0.05)
        self.assertEqual(sim.received, [])

    def test_second_open_of_the_same_port_fails(self) -> None:
        sim = self.start(Device())
        self.open(sim)
        with self.assertRaises(serial.SerialException):
            SDS011(sim.port)

    def test_borrowed_port_is_left_open(self) -> None:
        with serial.Serial(self.start(Device()).port, timeout=0.05) as port:
            with SDS011(port, timeout=TIMEOUT) as sensor:
                self.assertEqual(sensor.query(), SPEC_READING)
            self.assertTrue(port.is_open)

    def test_borrowed_port_without_timeout_is_refused(self) -> None:
        with serial.Serial(self.start(Device()).port) as port, self.assertRaises(ValueError):
            SDS011(port)

    def test_invalid_arguments_send_nothing(self) -> None:
        sim = self.start(Device())
        sensor = self.open(sim)
        for action in (
            lambda: sensor.set_working_period(31),
            lambda: sensor.set_working_period(-1),
            lambda: sensor.set_device_id(b"\xff\xff"),
            lambda: sensor.set_device_id(b"\x01"),
            lambda: sensor.set_reporting_mode(7),  # type: ignore[arg-type]
            lambda: SDS011(sim.port, device_id=b"\x01\x02\x03\x04"),
        ):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(sim.received, [])

    def test_threads_do_not_mix_replies(self) -> None:
        sim = self.start(Device(query_mode=True, period=3))
        sensor = self.open(sim, timeout=1.0, retries=0)
        wrong: list[object] = []

        def work(action, expected: object) -> None:
            for _ in range(20):
                try:
                    if (result := action()) != expected:
                        wrong.append(result)
                except Exception as exc:  # noqa: BLE001 - reported by the assertion below
                    wrong.append(exc)

        threads = [
            threading.Thread(target=work, args=(sensor.query, SPEC_READING)),
            threading.Thread(target=work, args=(sensor.get_working_period, 3)),
            threading.Thread(target=work, args=(sensor.get_firmware_version, (2015, 7, 10))),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(wrong, [])


if __name__ == "__main__":
    unittest.main()
