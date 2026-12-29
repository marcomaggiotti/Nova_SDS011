# nova-sds011

Python driver for the Nova Fitness SDS011 PM2.5/PM10 dust sensor. Python 3.10+, needs only
`pyserial`.

It has been tested against a simulator written from Nova's protocol document, **not yet against a
physical sensor**. Run `harness/hardware_check.py` on yours first.

```python
from nova_sds011 import SDS011

with SDS011("/dev/ttyUSB0") as sensor:
    print(sensor.measure())  # wake, wait 30 s for stable air flow, read, sleep
    # Measurement(pm25=12.3, pm10=26.1, device_id=b'\xa1`')
```

## Installation

From PyPI, once it is released there:

```sh
pip install nova-sds011
```

Until then, from GitHub:

```sh
pip install git+https://github.com/marcomaggiotti/Nova_SDS011
```

## Continuous readings

A sensor in active mode (the factory default) sends one measurement a second. `readings()` gives you
all of them, also those that arrive while your code is busy:

```python
with SDS011("/dev/ttyUSB0") as sensor:
    for measurement in sensor.readings():
        if measurement is None:
            print("no data: asleep?")
        else:
            print(measurement.pm25, measurement.pm10)
```

## Coming from sds011lib

| sds011lib | nova-sds011 |
|---|---|
| `SDS011QueryReader(port)` | `SDS011(port)`, then `wake()` and `set_reporting_mode(ReportingMode.QUERY)`, which sds011lib did for you |
| `SDS011ActiveReader(port)` | `SDS011(port)` and `readings()` |
| `query()`, `sleep()`, `wake()` | the same |
| `get_sleep_state().state` | `is_awake()` |
| `get_working_period().interval` | `get_working_period()` |
| `set_device_id(new, target)` | `SDS011(port, device_id=target).set_device_id(new)` |
| `Sds011Exception` | `SDS011Error` |

## API

| Method | |
|---|---|
| `query()` | Ask for the latest measurement. Works in both reporting modes. |
| `read(timeout=None)` | Wait for the next unprompted measurement (active mode). |
| `readings(timeout=None)` | Every unprompted measurement in order; None after `timeout` s without one. |
| `measure(warmup=30)` | Wake, wait, query, sleep. |
| `sleep()`, `wake()`, `is_awake()` | Fan and laser. Not kept through power-off. |
| `get_reporting_mode()`, `set_reporting_mode(ReportingMode.QUERY)` | Kept through power-off. |
| `get_working_period()`, `set_working_period(minutes)` | 0 = continuous. Kept through power-off. |
| `set_device_id(b"\xa0\x01")` | Kept through power-off. |
| `get_firmware_version()` | |
| `damaged` | Frames with a wrong checksum so far. |

- **Opening the port sends nothing**, so your sensor's saved settings are not touched.
- **Setters return only once the sensor confirms the new value.** Otherwise they raise.
- **`SensorTimeout`** means no valid reply came. Usually the sensor is asleep: it then ignores
  everything except `wake()`. The message includes the last bytes received. A disconnected
  adapter raises pyserial's own `SerialException`.
- `SDS011(port, timeout=2.0, retries=1)`: a call can take up to `timeout * (retries + 1)`.
- The laser is rated for about 8000 hours, which is 11 months of continuous use. Sleep between
  readings, or set a working period.

Several sensors on one line: open the port yourself and share it. Give each sensor its own ID first,
while it is the only one connected.

```python
port = serial.Serial("/dev/ttyUSB0", 9600, timeout=0.05)
indoor = SDS011(port, device_id=b"\xa1\x60")
outdoor = SDS011(port, device_id=b"\xb2\x71")
```

Do not use drivers that share a port from different threads at once; one driver is thread-safe.

## Hardware

[docs/HARDWARE.md](https://github.com/marcomaggiotti/Nova_SDS011/blob/main/docs/HARDWARE.md) has the
pinout, wiring to a Raspberry Pi, specifications, PWM output and mounting advice.

## Test harness

`harness/` is separate from the library and uses only its public API (POSIX only: it needs a pty).

```sh
pip install -e .
python -m unittest discover -s harness         # the test suite
python harness/hardware_check.py /dev/ttyUSB0  # the same driver on a real sensor
python harness/sds011_sim.py                   # a fake sensor for any program to open
python harness/compare_existing.py             # py-sds011 and sds011lib on the simulator
```

[ANALYSIS.md](https://github.com/marcomaggiotti/Nova_SDS011/blob/main/ANALYSIS.md) covers what those two libraries do and why this one differs.

## Releasing

Once only: on PyPI, under *Publishing*, add a pending publisher with project `nova-sds011`, owner
`marcomaggiotti`, repository `Nova_SDS011`, workflow `publish.yml` and environment `pypi`.

For each version: change `version` in `pyproject.toml`, merge it, and publish a GitHub release with
the tag `v` plus that version. The workflow runs the tests and uploads the package.

## Licence

[MIT](https://github.com/marcomaggiotti/Nova_SDS011/blob/main/LICENSE)
