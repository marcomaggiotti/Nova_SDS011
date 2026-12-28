#!/usr/bin/env python3
"""Byte-level SDS011 simulator on a pseudo-terminal (POSIX, standard library only).

Deliberately imports nothing from any SDS011 library: it is written from Nova's "Laser Dust
Sensor Control Protocol V1.3", so a wrong constant in a driver cannot be mirrored here and
cancel out.  Drivers open ``sim.port`` like a real serial device.

Run it standalone to get a fake sensor for any program:

    python harness/sds011_sim.py
"""

from __future__ import annotations

import argparse
import os
import pty
import select
import threading
import time
import tty
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

Fault = Callable[[bytes], bytes]

# --- Faults: each takes the reply that would be sent and returns what is really sent. ---


def drop(reply: bytes) -> bytes:
    return b""


def corrupt(reply: bytes) -> bytes:
    """Flip a payload bit, leaving the checksum stale."""
    return reply[:4] + bytes([reply[4] ^ 0x01]) + reply[5:]


def truncate(count: int) -> Fault:
    return lambda reply: reply[:count]


def prefix(noise: bytes) -> Fault:
    return lambda reply: noise + reply


def intact(reply: bytes) -> bytes:
    return reply


def counter(start: int = 100) -> Callable[[], tuple[int, int]]:
    """Readings that rise by 0.1 each time, so a stale or skipped one is visible."""
    state = [start - 1]

    def read() -> tuple[int, int]:
        state[0] += 1
        return state[0], state[0] * 2

    return read


@dataclass
class Device:
    """One sensor.  Defaults: factory settings and the reading/ID used in the spec's examples."""

    id: bytes = b"\xa1\x60"
    query_mode: bool = False
    awake: bool = True
    period: int = 0
    firmware: tuple[int, int, int] = (15, 7, 10)
    measure: Callable[[], tuple[int, int]] = lambda: (1236, 2618)
    # Field reports differ on whether a sleeping sensor answers "are you asleep?".
    answers_sleep_query_when_asleep: bool = False
    # Some firmware ends its sleep replies with FF instead of AB.
    bad_sleep_tail: bool = False
    next_report: float = 0.0

    def frame(self, kind: int, body: bytes, tail: int = 0xAB) -> bytes:
        payload = body + self.id
        return bytes([0xAA, kind]) + payload + bytes([sum(payload) & 0xFF, tail])

    def report(self) -> bytes:
        pm25, pm10 = self.measure()
        return self.frame(0xC0, pm25.to_bytes(2, "little") + pm10.to_bytes(2, "little"))

    def handle(self, cmd: bytes) -> bytes:
        """Apply a valid 19-byte command and return the reply (empty for none)."""
        if cmd[15:17] not in (b"\xff\xff", self.id):
            return b""
        code, write, value = cmd[2], cmd[3] == 1, cmd[4]
        if not self.awake and code != 0x06:
            return b""
        if code == 0x02:
            if write:
                self.query_mode = value == 1
            return self.frame(0xC5, bytes([2, write, self.query_mode, 0]))
        if code == 0x04:
            return self.report()
        if code == 0x05:
            self.id = cmd[13:15]
            return self.frame(0xC5, b"\x05\x00\x00\x00")
        if code == 0x06:
            if not write and not self.awake and not self.answers_sleep_query_when_asleep:
                return b""
            if write:
                self.awake = value == 1
            tail = 0xFF if self.bad_sleep_tail else 0xAB
            return self.frame(0xC5, bytes([6, write, self.awake, 0]), tail)
        if code == 0x07:
            return self.frame(0xC5, bytes([7, *self.firmware]))
        if code == 0x08:
            if write:
                self.period = value
            return self.frame(0xC5, bytes([8, write, self.period, 0]))
        return b""


class Simulator:
    """Serves one or more devices on a pty.  Use as a context manager.

    Attributes:
        port: Path to open as the serial port.
        received: Every valid command received.
        rejected: Bytes received that were not a valid command; should stay empty.
        faults: Applied in order, one per reply.  Unsolicited reports are not affected.
        reply_delay: Seconds before replying.
    """

    def __init__(self, *devices: Device, interval: float = 1.0, minute: float = 60.0) -> None:
        self.devices = devices or (Device(),)
        self.interval = interval
        self.minute = minute
        self.received: list[bytes] = []
        self.rejected = b""
        self.faults: deque[Fault] = deque()
        self.reply_delay = 0.0
        self.on_traffic: Callable[[str, bytes], None] = lambda direction, data: None
        self._master, self._slave = pty.openpty()
        tty.setraw(self._slave)
        os.set_blocking(self._master, False)
        self.port = os.ttyname(self._slave)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self) -> Simulator:
        for device in self.devices:
            device.next_report = time.monotonic() + self.interval
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()
        os.close(self._master)
        os.close(self._slave)

    def send(self, data: bytes) -> None:
        """Put raw bytes on the line, as noise or a hand-made frame."""
        if data:
            self.on_traffic("sensor->host", data)
            try:
                os.write(self._master, data)
            except BlockingIOError:
                pass  # Nobody is reading and the buffer is full: lost, as on a real UART.

    def _run(self) -> None:
        pending = b""
        while not self._stop.is_set():
            if select.select([self._master], [], [], 0.002)[0]:
                pending += os.read(self._master, 1024)
            while len(pending) >= 19:
                cmd, rest = pending[:19], pending[19:]
                if cmd[:2] == b"\xaa\xb4" and cmd[18] == 0xAB and cmd[17] == sum(cmd[2:17]) & 0xFF:
                    pending = rest
                    self.received.append(cmd)
                    self.on_traffic("host->sensor", cmd)
                    self._answer(cmd)
                else:
                    self.rejected += pending[:1]
                    pending = pending[1:]
            self._report_if_due()

    def _answer(self, cmd: bytes) -> None:
        for device in self.devices:
            reply = device.handle(cmd)
            if reply:
                time.sleep(self.reply_delay)
                self.send(self.faults.popleft()(reply) if self.faults else reply)

    def _report_if_due(self) -> None:
        now = time.monotonic()
        for device in self.devices:
            if now >= device.next_report:
                device.next_report = now + (device.period * self.minute or self.interval)
                if device.awake and not device.query_mode:
                    self.send(device.report())


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulated SDS011 on a pseudo-terminal.")
    parser.add_argument("--query-mode", action="store_true", help="start in query mode")
    args = parser.parse_args()
    with Simulator(Device(query_mode=args.query_mode, measure=counter())) as sim:
        sim.on_traffic = lambda direction, data: print(direction, data.hex(" "), flush=True)
        print(f"SDS011 simulator on {sim.port}  (Ctrl-C to stop)", flush=True)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
