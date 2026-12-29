"""High-level SDS011 driver."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import NamedTuple, Protocol

import serial

from .protocol import (
    BROADCAST,
    REPLY,
    REPORT,
    Command,
    Frame,
    FrameDecoder,
    ReportingMode,
    encode,
)

_READ = 0
_WRITE = 1


class SDS011Error(Exception):
    """Base class for errors raised by this library."""


class SensorTimeout(SDS011Error, TimeoutError):
    """No matching reply arrived in time.

    A sleeping sensor ignores everything except :meth:`SDS011.wake`, so that is the usual cause.
    The message says what was received instead, which helps tell that apart from bad wiring.
    """


@dataclass(frozen=True)
class Measurement:
    """Particle concentrations in µg/m³."""

    pm25: float
    pm10: float
    device_id: bytes


class FirmwareVersion(NamedTuple):
    """Firmware build date."""

    year: int
    month: int
    day: int

    def __str__(self) -> str:
        return f"{self.year:04}-{self.month:02}-{self.day:02}"


class SerialPort(Protocol):
    """The part of ``serial.Serial`` this library needs."""

    @property
    def timeout(self) -> float | None: ...
    @property
    def in_waiting(self) -> int: ...
    def read(self, size: int = ..., /) -> bytes: ...
    def write(self, data: bytes, /) -> int | None: ...
    def reset_input_buffer(self) -> None: ...
    def close(self) -> None: ...


class SDS011:
    """An SDS011 sensor on a serial port.

    Creating one sends nothing: the sensor keeps its reporting mode, working period and sleep
    state.  Every method that changes a setting waits for the sensor to confirm the new value.

    Args:
        port: Device path (``/dev/ttyUSB0``, ``COM3``), pyserial URL, or an open serial object
            with a finite read timeout.  A port passed in open is left open by :meth:`close`.
        device_id: Two-byte ID of the sensor to address.  The default addresses every sensor on
            the line, which is right when there is only one.
        timeout: Seconds to wait for each reply.
        retries: How many times to send a command again when no reply arrives.
    """

    def __init__(
        self,
        port: str | SerialPort,
        *,
        device_id: bytes = BROADCAST,
        timeout: float = 2.0,
        retries: int = 1,
    ) -> None:
        self.device_id = _checked_id(device_id)
        self.timeout = timeout
        self.retries = retries
        self._decoder = FrameDecoder()
        self._lock = threading.Lock()
        # While readings() is in use: what arrived during another call, up to an hour of it.
        self._kept: deque[Frame] = deque(maxlen=3600)
        self._keeping = False
        self._owns_port = isinstance(port, str)
        self._port: SerialPort
        if isinstance(port, str):
            # Exclusive: a second process on the port would silently steal parts of frames.
            self._port = serial.serial_for_url(
                port, baudrate=9600, timeout=0.05, write_timeout=timeout, exclusive=True
            )
        elif port.timeout is None:
            raise ValueError(
                "the serial port needs a read timeout, or a silent sensor blocks forever"
            )
        else:
            self._port = port

    def __enter__(self) -> SDS011:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the port if this object opened it.  The sensor keeps running."""
        if self._owns_port:
            self._port.close()

    # --- Measurements ---

    def query(self) -> Measurement:
        """Ask for the latest measurement.  Works in both reporting modes.

        Nova recommends at least 3 seconds between queries, and discarding the first 30 seconds
        after waking (some sensors report 0.0 at first).
        """
        frame = self._exchange(Command.QUERY, b"", lambda f: f.kind == REPORT)
        return _measurement(frame)

    def read(self, timeout: float | None = None) -> Measurement:
        """Wait for the next measurement a sensor in active mode sends, sending nothing.

        Anything already buffered is discarded, so the result is never stale.  With a working
        period of ``n`` minutes set, pass a ``timeout`` a little over ``n * 60``.
        """
        timeout = self.timeout if timeout is None else timeout
        with self._lock:
            self._discard_input()
            return _measurement(self._wait(lambda f: f.kind == REPORT, timeout, "measurement"))

    def readings(self, timeout: float | None = None) -> Iterator[Measurement | None]:
        """Yield every measurement a sensor in active mode sends, in order, for ever.

        Unlike :meth:`read`, nothing is discarded: measurements that arrive while your code is
        busy, or while another method talks to the sensor, come next.  Yields None whenever
        ``timeout`` seconds pass without one, so that a loop can notice silence or stop.
        """
        timeout = self.timeout if timeout is None else timeout
        self._keeping = True
        try:
            deadline = time.monotonic() + timeout
            while True:
                with self._lock:
                    if not self._kept:
                        self._keep_reports(self._receive())
                    frame = self._kept.popleft() if self._kept else None
                if frame is not None:
                    yield _measurement(frame)
                elif time.monotonic() < deadline:
                    continue
                else:
                    yield None
                deadline = time.monotonic() + timeout
        finally:
            self._keeping = False
            self._kept.clear()

    @property
    def damaged(self) -> int:
        """Frames received with a wrong checksum or tail since this object was created."""
        return self._decoder.damaged

    def measure(self, warmup: float = 30.0) -> Measurement:
        """Wake the sensor, wait ``warmup`` seconds, query it, and put it back to sleep.

        Running only while needed is what preserves the laser, rated for about 8000 hours.
        """
        self.wake()
        try:
            time.sleep(warmup)
            return self.query()
        finally:
            self.sleep()

    # --- Sleep: lost at power-off; the sensor always starts awake ---

    def sleep(self) -> None:
        """Stop the fan and laser."""
        self._set(Command.SLEEP, 0)

    def wake(self) -> None:
        """Start the fan and laser."""
        # The first reply after sleeping is often garbled or missing, so always allow a retry.
        self._set(Command.SLEEP, 1, retries=max(1, self.retries))

    def is_awake(self) -> bool:
        """Ask whether the sensor is awake.

        Many sensors do not answer this while asleep: expect :class:`SensorTimeout`, not False.
        """
        return self._get(Command.SLEEP) == 1

    # --- Settings: kept by the sensor through power-off ---

    def get_reporting_mode(self) -> ReportingMode:
        return ReportingMode(self._get(Command.REPORTING_MODE))

    def set_reporting_mode(self, mode: ReportingMode) -> None:
        self._set(Command.REPORTING_MODE, ReportingMode(mode))

    def get_working_period(self) -> int:
        """Return the working period in minutes; 0 means continuous."""
        return self._get(Command.WORKING_PERIOD)

    def set_working_period(self, minutes: int) -> None:
        """Make the sensor work 30 seconds out of every ``minutes`` (1-30), or 0 for continuous."""
        if not 0 <= minutes <= 30:
            raise ValueError(f"working period must be 0 to 30 minutes, not {minutes}")
        self._set(Command.WORKING_PERIOD, minutes)

    def set_device_id(self, new_id: bytes) -> None:
        """Give the sensor a new two-byte ID.

        If this object was created without a ``device_id``, every sensor on the line gets it.
        """
        new_id = _checked_id(new_id)
        if new_id == BROADCAST:
            raise ValueError("ff ff is the broadcast address and cannot be a sensor's ID")
        try:
            self._exchange(
                Command.DEVICE_ID,
                bytes(10) + new_id,
                lambda f: _answers(f, Command.DEVICE_ID) and f.device_id == new_id,
                retries=0,
            )
        except SensorTimeout as lost:
            # If only the reply was lost, the sensor no longer answers to its old ID, so
            # resending cannot work.  Look for it under the new one instead.
            try:
                self._firmware(new_id)
            except SensorTimeout:
                raise lost from None
        if self.device_id != BROADCAST:
            self.device_id = new_id

    def get_firmware_version(self) -> FirmwareVersion:
        return self._firmware(self.device_id)

    # --- Internals ---

    def _firmware(self, device_id: bytes) -> FirmwareVersion:
        frame = self._exchange(
            Command.FIRMWARE, b"", lambda f: _answers(f, Command.FIRMWARE), device_id=device_id
        )
        return FirmwareVersion(2000 + frame.body[1], frame.body[2], frame.body[3])

    def _get(self, command: Command) -> int:
        frame = self._exchange(
            command, bytes([_READ]), lambda f: _answers(f, command) and f.body[1] == _READ
        )
        return frame.body[2]

    def _set(self, command: Command, value: int, retries: int | None = None) -> None:
        data = bytes([_WRITE, value])
        self._exchange(
            command, data, lambda f: _answers(f, command) and f.body[1:3] == data, retries=retries
        )

    def _exchange(
        self,
        command: Command,
        data: bytes,
        accept: Callable[[Frame], bool],
        *,
        device_id: bytes | None = None,
        retries: int | None = None,
    ) -> Frame:
        """Send a command and return the first frame ``accept`` recognises as its reply."""
        device_id = self.device_id if device_id is None else device_id
        retries = self.retries if retries is None else retries
        request = encode(command, data, device_id)
        # The reply to a new-ID command carries the new ID; its `accept` checks that itself.
        any_id = device_id == BROADCAST or command is Command.DEVICE_ID
        with self._lock:
            while True:
                self._discard_input()  # A late reply to an earlier command must not match.
                self._port.write(request)
                try:
                    return self._wait(
                        lambda f: accept(f) and (any_id or f.device_id == device_id),
                        self.timeout,
                        f"reply to {command.name}",
                    )
                except SensorTimeout:
                    if retries <= 0:
                        raise
                    retries -= 1

    def _discard_input(self) -> None:
        if self._keeping:
            while self._port.in_waiting:
                self._keep_reports(self._receive())
        else:
            self._port.reset_input_buffer()
            self._decoder.reset()

    def _receive(self) -> list[Frame]:
        """Return the frames completed by what has arrived, waiting briefly for something."""
        return self._decoder.feed(self._port.read(self._port.in_waiting or 1))

    def _keep_reports(self, frames: list[Frame]) -> None:
        self._kept.extend(frame for frame in frames if frame.kind == REPORT)

    def _wait(self, accept: Callable[[Frame], bool], timeout: float, what: str) -> Frame:
        deadline = time.monotonic() + timeout
        received = b""
        while time.monotonic() < deadline:
            data = self._port.read(self._port.in_waiting or 1)
            received = (received + data)[-40:]
            frames = self._decoder.feed(data)
            for position, frame in enumerate(frames):
                if accept(frame):
                    if self._keeping:
                        self._keep_reports(frames[position + 1 :])
                    return frame
                if self._keeping:
                    self._keep_reports([frame])
        seen = f"last bytes received: {received.hex(' ')}" if received else "nothing received"
        raise SensorTimeout(f"no {what} within {timeout:g} s ({seen})")


def _answers(frame: Frame, command: Command) -> bool:
    return frame.kind == REPLY and frame.body[0] == command


def _measurement(frame: Frame) -> Measurement:
    return Measurement(
        pm25=int.from_bytes(frame.body[:2], "little") / 10,
        pm10=int.from_bytes(frame.body[2:], "little") / 10,
        device_id=frame.device_id,
    )


def _checked_id(device_id: bytes) -> bytes:
    if not isinstance(device_id, bytes) or len(device_id) != 2:
        raise ValueError(f"a device ID is two bytes, not {device_id!r}")
    return device_id
