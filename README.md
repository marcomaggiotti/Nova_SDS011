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

## API

| Method | |
|---|---|
| `query()` | Ask for the latest measurement. Works in both reporting modes. |
| `read(timeout=None)` | Wait for the next unprompted measurement (active mode). |
| `measure(warmup=30)` | Wake, wait, query, sleep. |
| `sleep()`, `wake()`, `is_awake()` | Fan and laser. Not kept through power-off. |
| `get_reporting_mode()`, `set_reporting_mode(ReportingMode.QUERY)` | Kept through power-off. |
| `get_working_period()`, `set_working_period(minutes)` | 0 = continuous. Kept through power-off. |
| `set_device_id(b"\xa0\x01")` | Kept through power-off. |
| `get_firmware_version()` | |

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

## Test harness

`harness/` is separate from the library and uses only its public API (POSIX only: it needs a pty).

```sh
pip install -e .
python -m unittest discover -s harness         # the test suite
python harness/hardware_check.py /dev/ttyUSB0  # the same driver on a real sensor
python harness/sds011_sim.py                   # a fake sensor for any program to open
python harness/compare_existing.py             # py-sds011 and sds011lib on the simulator
```

[ANALYSIS.md](ANALYSIS.md) covers what those two libraries do and why this one differs.

## Licence

[MIT](LICENSE)
