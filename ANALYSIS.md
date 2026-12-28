# py-sds011 and sds011lib: analysis

Versions: **py-sds011 0.9** (PyPI, 2019; GitHub `c41c5fa`, 2024, only adds a firmware query) and
**sds011lib 0.5.0** (PyPI and GitHub `8e85c97`, October 2026).

Reference: Nova's *Laser Dust Sensor Control Protocol V1.3* and the *SDS011 specification V1.3*.
Findings marked ▶ were reproduced by `harness/compare_existing.py`, which runs both libraries
against a simulated sensor. The rest come from reading the code. Nothing here was run on a
physical sensor, so how *often* each fault occurs in practice is not known.

## Verdict

- **py-sds011**: do not use for unattended logging. It can return a made-up reading, and it hides
  every failure.
- **sds011lib**: sound design, typed, tested and maintained. It validates every frame, so it does
  not invent readings. Its weakness is recovery: one stray byte breaks it until the port is
  reopened. It is also slow, by a fixed 1 s per command.
- **Both** read in blind 10-byte blocks and never look for the start of a frame. Most of the
  problems below follow from that.

## py-sds011

| | Finding | Observed |
|---|---|---|
| **High** ▶ | **Invents a reading.** Replies are not checked for type (`#TODO: also check cmd id`). If a sensor in active mode, the factory default, sends a report just before it acknowledges the constructor's mode change, the acknowledgement stays unread and the first `query()` decodes it as dust. | `(25.8, 0.1)` when the true value was 10.0 |
| **High** ▶ | After that, every `query()` returns the *previous* query's value, permanently. | one reading behind |
| **High** ▶ | One stray byte misaligns every later read. | `None` for ever |
| **High** ▶ | `read()` on a sleeping sensor loops for ever and ignores `timeout`. | killed after 8 s |
| **High** ▶ | `read()` takes 11 bytes for a 10-byte frame, so it eats the next header and drifts through the stream until it realigns. | returns 1 report in 11 |
| Medium ▶ | Setters discard the outcome. | period not set, no error |
| Medium ▶ | A reply cut short crashes `query()`. | `IndexError` |
| Medium | GitHub only: `check_firmware_version()` starts one byte early, so it reports the command code as the year and drops the day. It also crashes if no reply comes. | `7-15-7` for a sensor dated 15-7-10; `TypeError` |
| Medium | The constructor always writes the reporting mode, which the sensor keeps through power-off. | |
| Medium | `read=True` on `sleep`, `set_work_period` and `set_report_mode` queries the value, then throws it away. | |
| Low | No way to set or address a device ID, no `close()`, range check by `assert`, no types, no tests. PyPI lacks the firmware query. | |

## sds011lib

| | Finding | Observed |
|---|---|---|
| **High** ▶ | One stray byte misaligns every later read. Only "wrong command" errors are skipped; header errors propagate and nothing realigns the stream. | `IncorrectWrapperException` on every call |
| Medium ▶ | The constructor wakes the sensor but only tolerates *silence*. Another driver's author ([lewapek](https://github.com/lewapek/sds-dust-sensors-arduino-library#waking-up)) reports random bytes on waking; those make the constructor raise. | `IncorrectWrapperException` |
| Medium ▶ | With several sensors, the replying device's ID is not checked. | asked for `a160`, got `b271`'s reading |
| Medium ▶ | Input is never flushed and set/get replies are not told apart, so an unread acknowledgement answers a later question (low-level `SDS011Reader`). | reported `QUERYING`; sensor was `ACTIVE` |
| Medium ▶ | Fixed sleep after each command instead of waiting for the reply. | constructor 2.0 s, `query()` 1.0 s |
| Medium | A corrupt reply raises with no retry (▶ the next call does recover). | |
| Medium | The constructor always wakes the sensor and writes the reporting mode, which is kept through power-off. | |
| Medium | A setter's reply is returned but not compared with the value requested. | |
| Low | `SDS011ActiveReader` has no getters and reopens the port for every call. `SDS011QueryReader` has no `close()`. Bad arguments raise `AttributeError`. Docs say IDs are 4 bytes; they are 2. | |

**Its tests cannot see these.** The emulator imports the library's own `_constants`, so a wrong
constant would be wrong on both sides and pass. It also runs in-process and always delivers whole,
aligned frames, so there is no noise, timing or misalignment.

**Worth keeping**, and kept here: typed results, a real exception hierarchy, skipping reports
while waiting for a reply, and tolerating firmware that ends sleep replies with `FF` (its issue
15). Here that tolerance covers only those replies, not every frame.

## Issues reported by users

Every issue in both repositories as of 28 December 2026, tried on the current code of each library
and on nova-sds011 (`harness/test_reported_issues.py`).

**py-sds011** (9 issues, 7 open)

| Issue | In py-sds011 today | In nova-sds011 |
|---|---|---|
| [#1](https://github.com/ikalchev/py-sds011/issues/1) Crash when opened while asleep (closed) | No crash, but the requested mode is silently not set | Solved: opening sends nothing, then `wake()` |
| [#3](https://github.com/ikalchev/py-sds011/issues/3) Is the sensor asleep? | **Still broken**: always `None` | `is_awake()`; a sleeping sensor that does not answer gives `SensorTimeout`, which is not proof of sleep |
| [#4](https://github.com/ikalchev/py-sds011/issues/4) Example waits 15 s, datasheet says 30 | **Still 15 s** (PR #7 open) | Solved: `measure()` waits 30 s |
| [#5](https://github.com/ikalchev/py-sds011/issues/5) Which unit? (closed) | Stated in the docstring | Stated: µg/m³ |
| [#8](https://github.com/ikalchev/py-sds011/issues/8) `read()` does not work | **Still broken**: returns 1 report in 11 | Solved |
| [#9](https://github.com/ikalchev/py-sds011/issues/9) Read mode of the setters returns nothing | **Still broken**: always `None` | Solved: separate getters |
| [#10](https://github.com/ikalchev/py-sds011/issues/10) Wake every 10 minutes | Possible with `set_work_period`, unconfirmed. The `config.txt` in the report is not part of this library | `set_working_period(10)`, confirmed by the sensor |
| [#11](https://github.com/ikalchev/py-sds011/issues/11) Sleep if the script crashes | Not done | **Partly**: `measure()` does; otherwise use `try/finally`, as closing leaves the sensor running |
| [#12](https://github.com/ikalchev/py-sds011/issues/12) `IndexError` in `_get_reply` | **Still broken** for replies cut to 3-8 bytes; the fix for #1 covers 0-2 | Solved for every length |

**sds011lib** (2 issues, both closed)

| Issue | In sds011lib today | In nova-sds011 |
|---|---|---|
| [#15](https://github.com/TimOrme/sds011lib/issues/15) `IncorrectWrapperException` on sleep | Fixed in 0.5.0; 0.4.0 fails | Solved. Tested with the reply captured from a real sensor, `AA C5 06 01 00 00 12 23 3C FF` |
| [#14](https://github.com/TimOrme/sds011lib/issues/14) Install error on Debian 11 | Closed as a Debian problem (invalid `gpg` package version) | Not applicable |

In #15, firmware 2021-05-16 and 2023-06-26 was affected; the maintainer's 2018-11-16 unit was not
said to be. [aqimon #48](https://github.com/TimOrme/aqimon/issues/48) is thought to be the same
fault, but nobody has confirmed that yet.

One fixed bug supports the point about independent tests. Until
[PR #8](https://github.com/TimOrme/sds011lib/pull/8) (May 2023), sds011lib returned PM10 as PM2.5
and the device ID as PM10. Its emulator did not reveal it. The PDF's worked example would have.

**Not reported by anyone** in either repository: the made-up reading, the reading that stays one behind
and the wrong firmware date in py-sds011, and the wrong-sensor reading in sds011lib.

## What nova-sds011 does instead

| Problem | Approach |
|---|---|
| Misalignment | Incremental decoder that hunts for a valid frame, advancing one byte at a time |
| Wrong or stale reply | Flush before sending; match the reply's type, command, get/set flag, value and device ID |
| Hidden failure | Setters return only when the sensor echoes the value; otherwise `SensorTimeout` with the bytes seen |
| Hangs | Every wait has a deadline |
| Fixed delays | Returns as soon as the reply arrives |
| Lost or garbled reply | One retry by default; always at least one for `wake()` |
| Lost reply to an ID change | Looks for the sensor under its new ID, as resending to the old one cannot work |
| Changing saved settings | Opening the port sends nothing |
| Two programs on one port | Port opened exclusively |

## The harness

`harness/sds011_sim.py` imports no SDS011 library. It is written from the protocol PDF and serves a
fake sensor on a pseudo-terminal, so the driver goes through real `pyserial` and real timing. It
can add noise, corrupt, truncate, drop or delay replies, and simulate several sensors. The tests
compare against hex copied from the PDF, covering every worked example in it.

To check that the tests detect bugs, 23 faults were planted in copies of the library. 22 were
caught; the last, a wrong retry count, led to an added test that catches it.

## Not settled by the documents

- **Whether a sleeping sensor answers "are you asleep?"** The PDF's table defines a "sleep" answer,
  but its example labels that same reply "working mode", apparently a typo.
  [pysds011](https://github.com/michelepagot/pysds011) says there is no answer; sds011lib's
  emulator answers. `is_awake()` handles both, and `hardware_check.py` tells you what yours does.
- **Real reply times.** sds011lib's docs say about a second. The 2 s default allows for that.
- **Queries during the off phase of a working period** are not described. The simulator answers
  them; a real sensor may not.
- **0.0 readings after waking.** [PyPMS](https://github.com/avaldebe/PyPMS) treats all-zero data as
  "warming up". This library returns it as sent, since 0.0 is within the specified range.
