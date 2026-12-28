#!/usr/bin/env python3
"""Exercise nova_sds011 against a real sensor and report what it does.

    python harness/hardware_check.py /dev/ttyUSB0

Takes about 20 seconds.  Settings are only rewritten with the value they already have, and the
sensor is left awake.  It must be awake to start with.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable

from nova_sds011 import SDS011, SDS011Error, SensorTimeout


def main(port: str) -> int:
    failures = 0

    def check(name: str, action: Callable[[], object]) -> object:
        nonlocal failures
        started = time.monotonic()
        try:
            result = action()
        except SDS011Error as exc:
            failures += 1
            result = None
            outcome = f"FAIL  {exc}"
        else:
            outcome = f"ok    {'' if result is None else result}"
        print(f"{name:<34}{time.monotonic() - started:5.2f} s  {outcome}", flush=True)
        return result

    with SDS011(port) as sensor:
        check("firmware version", sensor.get_firmware_version)
        mode = check("reporting mode", sensor.get_reporting_mode)
        period = check("working period", sensor.get_working_period)
        check("is awake", sensor.is_awake)
        if mode is not None:
            check("rewrite reporting mode", lambda: sensor.set_reporting_mode(mode))  # type: ignore[arg-type]
        if period is not None:
            check("rewrite working period", lambda: sensor.set_working_period(period))  # type: ignore[arg-type]
        for _ in range(3):
            check("query", sensor.query)
            time.sleep(3)
        check("sleep", sensor.sleep)
        time.sleep(1)
        try:
            note = f"answers: is_awake() = {sensor.is_awake()}"
        except SensorTimeout:
            note = "does not answer is_awake()"
        print(f"  while asleep, this sensor {note}")
        check("wake", sensor.wake)
        check("query after wake", sensor.query)

    print(f"\n{failures} failure(s)" if failures else "\nall passed")
    return 1 if failures else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
