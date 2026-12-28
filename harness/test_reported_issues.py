"""Problems users reported against py-sds011 and sds011lib, checked on nova_sds011.

Issue numbers refer to github.com/ikalchev/py-sds011 and github.com/TimOrme/sds011lib.
"""

from __future__ import annotations

import inspect
import time

from sds011_sim import Device, truncate
from test_nova_sds011 import SPEC_READING, HarnessCase, h

from nova_sds011 import SDS011, SensorTimeout


class PySds011Issues(HarnessCase):
    def test_1_open_while_asleep(self) -> None:
        """#1: the constructor crashed if the sensor was asleep."""
        sim = self.start(Device(query_mode=True, awake=False))
        sensor = self.open(sim)
        sensor.wake()
        self.assertEqual(sensor.query(), SPEC_READING)

    def test_3_ask_whether_asleep(self) -> None:
        """#3, #9: asking for the sleep state always returned None."""
        for answers in (True, False):
            with self.subTest(answers_while_asleep=answers):
                device = Device(answers_sleep_query_when_asleep=answers)
                sensor = self.open(self.start(device), retries=0)
                self.assertIs(sensor.is_awake(), True)
                sensor.sleep()
                if answers:
                    self.assertIs(sensor.is_awake(), False)
                else:
                    with self.assertRaises(SensorTimeout):
                        sensor.is_awake()

    def test_4_warmup_matches_the_datasheet(self) -> None:
        """#4: the example waited 15 s; the protocol document says 30."""
        self.assertEqual(inspect.signature(SDS011.measure).parameters["warmup"].default, 30.0)

    def test_8_read_in_active_mode(self) -> None:
        """#8: read() did not work."""
        sensor = self.open(self.start(Device(), interval=0.03))
        self.assertEqual([sensor.read() for _ in range(5)], [SPEC_READING] * 5)

    def test_12_short_reply(self) -> None:
        """#12: a reply cut short while waking raised IndexError."""
        for length in range(10):
            with self.subTest(length=length):
                device = Device(awake=False)
                sim = self.start(device)
                sim.faults.append(truncate(length))
                self.open(sim, timeout=0.05).wake()
                self.assertTrue(device.awake)


class Sds011libIssues(HarnessCase):
    def test_15_real_malformed_sleep_reply(self) -> None:
        """#15: bytes captured from a physical sensor; the tail is FF instead of AB."""
        sim = self.start(Device(query_mode=True))
        sensor = self.open(sim, retries=0)
        sim.faults.append(lambda reply: h("AA C5 06 01 00 00 12 23 3C FF"))
        started = time.monotonic()
        sensor.sleep()
        self.assertLess(time.monotonic() - started, 0.1)
        self.assertEqual(
            sim.received[0].hex(), "aab406010000000000000000000000ffff05ab"
        )  # The exact command the reporter sent.
