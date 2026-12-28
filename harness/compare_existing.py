#!/usr/bin/env python3
"""Run py-sds011 and sds011lib against the simulator; reproduces the findings in ANALYSIS.md.

pip install py-sds011 sds011lib && python harness/compare_existing.py
"""

from __future__ import annotations

import multiprocessing
import time
from collections.abc import Callable

from sds011_sim import Device, Simulator, corrupt, counter, prefix, truncate


def attempt(action: Callable[[], object]) -> object:
    try:
        return action()
    except Exception as exc:  # noqa: BLE001 - the exception type is the observation
        return f"{type(exc).__name__}({exc})"


def queries(action: Callable[[], object], n: int = 4) -> str:
    return ", ".join(str(attempt(action)) for _ in range(n))


def values(reader: object, **kwargs: object) -> Callable[[], object]:
    def query() -> object:
        r = reader.query(**kwargs)  # type: ignore[attr-defined]
        return (r.pm25, r.pm10, r.device_id.hex())

    return query


# --- py-sds011 -------------------------------------------------------------------------


def py_connect_to_active_sensor() -> None:
    """Sensor in factory (active) mode; a report lands just before the constructor's reply."""
    from sds011 import SDS011

    with Simulator(Device(measure=counter()), interval=60) as sim:
        report = Device().report()
        sim.faults.append(prefix(report))
        sensor = SDS011(sim.port, timeout=0.5)
        print("true values start at 10.0; query() ->", queries(sensor.query))


def py_stray_byte() -> None:
    from sds011 import SDS011

    with Simulator(Device(query_mode=True)) as sim:
        sensor = SDS011(sim.port, timeout=0.5)
        sim.faults.append(prefix(b"\x00"))
        print("one noise byte, then clean; query() ->", queries(sensor.query))


def py_truncated() -> None:
    from sds011 import SDS011

    with Simulator(Device(query_mode=True)) as sim:
        sensor = SDS011(sim.port, timeout=0.5)
        sim.faults.append(truncate(6))
        print("reply cut to 6 bytes; query() ->", queries(sensor.query, 1))


def py_active_read() -> None:
    from sds011 import SDS011

    with Simulator(Device(measure=counter()), interval=0.1) as sim:
        sensor = SDS011(sim.port, timeout=2, use_query_mode=False)
        got = [attempt(sensor.read) for _ in range(5)]
        print("sensor counts 10.0, 10.1, 10.2 ...; read() ->", got)


def py_read_asleep() -> None:
    from sds011 import SDS011

    with Simulator(Device(query_mode=True)) as sim:
        sensor = SDS011(sim.port, timeout=0.2)
        sensor.sleep()
        print("read() with 0.2 s timeout on a sleeping sensor ...", flush=True)
        sensor.read()
        print("returned")


def py_failed_command() -> None:
    from sds011 import SDS011

    with Simulator(Device(query_mode=True)) as sim:
        sensor = SDS011(sim.port, timeout=0.2)
        sensor.sleep()
        result = attempt(lambda: sensor.set_work_period(work_time=5))
        print(f"set_work_period(5) while asleep -> {result}; actual: {sim.devices[0].period}")


# --- sds011lib -------------------------------------------------------------------------


def lib_timing() -> None:
    from sds011lib import SDS011QueryReader

    with Simulator(Device(query_mode=True)) as sim:
        start = time.monotonic()
        reader = SDS011QueryReader(sim.port)
        built = time.monotonic()
        reader.query()
        print(f"constructor {built - start:.2f} s, query() {time.monotonic() - built:.2f} s")


def lib_stray_byte() -> None:
    from sds011lib import SDS011QueryReader

    with Simulator(Device(query_mode=True)) as sim:
        reader = SDS011QueryReader(sim.port, send_command_sleep=0)
        reader.get_reporting_mode()
        sim.faults.append(prefix(b"\x00"))
        print("one noise byte, then clean; query() ->", queries(values(reader)))


def lib_corrupt() -> None:
    from sds011lib import SDS011QueryReader

    with Simulator(Device(query_mode=True)) as sim:
        reader = SDS011QueryReader(sim.port, send_command_sleep=0)
        reader.get_reporting_mode()
        sim.faults.append(corrupt)
        print("one corrupt reply, then clean; query() ->", queries(values(reader), 2))


def lib_noisy_wake() -> None:
    from sds011lib import SDS011QueryReader

    with Simulator(Device(query_mode=True, awake=False)) as sim:
        sim.faults.append(prefix(b"\x00\x7f"))
        print(
            "garbage before the wake reply; SDS011QueryReader() ->",
            attempt(lambda: type(SDS011QueryReader(sim.port, send_command_sleep=0)).__name__),
        )


def lib_stale_reply() -> None:
    from sds011lib import SDS011Reader

    with Simulator(Device(query_mode=True), interval=60) as sim:
        reader = SDS011Reader(sim.port, send_command_sleep=0)
        reader.set_query_mode()  # Its acknowledgement is never read ...
        reader.set_active_mode()
        time.sleep(0.1)
        reader.request_reporting_mode()
        state = reader.query_reporting_mode().state.name  # ... until here.
        actual = "QUERYING" if sim.devices[0].query_mode else "ACTIVE"
        print(f"query_reporting_mode() -> {state}; sensor's mode: {actual}")


def lib_two_sensors() -> None:
    from sds011lib import SDS011QueryReader

    a = Device(id=b"\xa1\x60", query_mode=True, measure=lambda: (100, 100))
    b = Device(id=b"\xb2\x71", query_mode=True, measure=lambda: (900, 900))
    with Simulator(a, b) as sim:
        reader = SDS011QueryReader(sim.port, send_command_sleep=0)
        reader.query()  # Broadcast: both answer, only one answer is consumed.
        time.sleep(0.1)
        print("asked only for sensor a160 ->", attempt(values(reader, device_id=b"\xa1\x60")))


SCENARIOS = [
    py_connect_to_active_sensor, py_stray_byte, py_truncated, py_active_read, py_read_asleep,
    py_failed_command, lib_timing, lib_stray_byte, lib_corrupt, lib_noisy_wake, lib_stale_reply,
    lib_two_sensors,
]  # fmt: skip


def main() -> None:
    for scenario in SCENARIOS:
        print(f"\n[{scenario.__name__}]", flush=True)
        process = multiprocessing.Process(target=scenario)
        process.start()
        process.join(8)
        if process.is_alive():
            process.terminate()
            process.join()
            print("HANGS: still blocked after 8 s, killed")


if __name__ == "__main__":
    main()
