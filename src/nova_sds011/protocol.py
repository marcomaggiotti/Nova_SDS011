"""SDS011 wire format: bytes in, frames out.  No I/O and no timing.

Reference: Nova Fitness, "Laser Dust Sensor Control Protocol V1.3" (2015-07-20).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

HEAD = 0xAA
TAIL = 0xAB
HOST_COMMAND = 0xB4
REPORT = 0xC0  # A measurement, whether queried or sent unprompted.
REPLY = 0xC5  # The answer to any command other than a data query.

FRAME_LENGTH = 10
BROADCAST = b"\xff\xff"


class Command(IntEnum):
    REPORTING_MODE = 0x02
    QUERY = 0x04
    DEVICE_ID = 0x05
    SLEEP = 0x06
    FIRMWARE = 0x07
    WORKING_PERIOD = 0x08


class ReportingMode(IntEnum):
    """When the sensor sends measurements."""

    ACTIVE = 0
    """Unprompted, about once a second (factory default)."""
    QUERY = 1
    """Only when asked."""


@dataclass(frozen=True)
class Frame:
    """A valid frame from the sensor, without its header, checksum and tail."""

    kind: int
    body: bytes
    device_id: bytes


def encode(command: Command, data: bytes = b"", device_id: bytes = BROADCAST) -> bytes:
    """Build the 19-byte frame for a command; ``data`` is zero-padded to 12 bytes."""
    payload = bytes([command]) + data.ljust(12, b"\0") + device_id
    return bytes([HEAD, HOST_COMMAND]) + payload + bytes([sum(payload) & 0xFF, TAIL])


class FrameDecoder:
    """Incremental decoder that finds valid frames in a noisy or misaligned byte stream."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self.damaged = 0
        """Frames that began correctly but had a wrong checksum or tail."""

    def reset(self) -> None:
        self._buffer.clear()

    def feed(self, data: bytes) -> list[Frame]:
        """Add received bytes and return the frames they complete."""
        self._buffer += data
        frames = []
        while len(self._buffer) >= FRAME_LENGTH:
            candidate = bytes(self._buffer[:FRAME_LENGTH])
            if _is_valid(candidate):
                frames.append(Frame(candidate[1], candidate[2:6], candidate[6:8]))
                del self._buffer[:FRAME_LENGTH]
            else:
                if candidate[0] == HEAD and candidate[1] in (REPORT, REPLY):
                    self.damaged += 1
                # 0xAA may also occur inside a payload, so advance one byte, not one frame.
                del self._buffer[0]
        return frames


def _is_valid(raw: bytes) -> bool:
    if raw[0] != HEAD or raw[1] not in (REPORT, REPLY) or raw[8] != sum(raw[2:8]) & 0xFF:
        return False
    # Some firmware ends its sleep/wake replies with 0xFF (TimOrme/sds011lib issue 15).
    return raw[9] == TAIL or (raw[9] == 0xFF and raw[1] == REPLY and raw[2] == Command.SLEEP)
