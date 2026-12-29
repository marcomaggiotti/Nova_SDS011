# SDS011 hardware

Pins, wiring and limits of the sensor. Unless marked otherwise, the facts come from Nova Fitness,
*SDS011 Laser PM2.5 Sensor specification V1.3* (2015-10-09).

## How it works

A fan draws air past a laser. Particles scatter the light, a detector turns it into an electrical
signal, and the shape of that signal gives the number and size of the particles. The sensor
calculates PM2.5 and PM10 from that.

## Pins

Seven pins, 2.54 mm apart. Pin 1 is at the corner of the board, pin 7 further in.

| Pin | Name | Function |
|---|---|---|
| 1 | NC | Not connected (labelled `CTL` in the board drawing) |
| 2 | 1 µm | **PM2.5** as PWM, 0-999 µg/m³ |
| 3 | 5V | Power, 4.7-5.3 V |
| 4 | 2.5 µm | **PM10** as PWM, 0-999 µg/m³ |
| 5 | GND | Ground |
| 6 | R | Serial input (RX), 3.3 V |
| 7 | T | Serial output (TX), 3.3 V |

The names of pins 2 and 4 are misleading: the pin called "2.5 µm" carries PM10, not PM2.5.

## Wiring

**USB adapter (simplest).** It is supplied with many sensors. The sensor then appears as
`/dev/ttyUSB0` on Linux or a `COM` port on Windows. This is what this library is meant for first.

**Directly to a Raspberry Pi.** TX and RX cross over:

| Sensor | Raspberry Pi header |
|---|---|
| 3 (5V) | Pin 2 (5V) |
| 5 (GND) | Pin 6 (GND) |
| 7 (TX) | Pin 10 (GPIO15, RXD) |
| 6 (RX) | Pin 8 (GPIO14, TXD) |

Both sides use 3.3 V signals, so no level shifter is needed. In `sudo raspi-config`, under Interface
Options, Serial Port, turn the login shell off and the serial port on. Then use
`SDS011("/dev/serial0")`. This wiring follows from the two pinouts; it has not been tried with this
library.

**5 V boards, such as an Arduino Uno.** The two Nova documents disagree: the specification says
3.3 V, the protocol document says "5V TTL". Microcontrollers Lab [1] says the pins tolerate 5 V, which
Nova's documents do not confirm. A level shifter or voltage divider on the sensor's RX is the safe choice.

## Specifications

| | |
|---|---|
| Measures | PM2.5 and PM10, 0.0-999.9 µg/m³ |
| Smallest particle | 0.3 µm |
| Counting yield | 70 % at 0.3 µm, 98 % at 0.5 µm |
| Error | At most ±15 % and ±10 µg/m³, at 25 °C and 50 % humidity |
| Output rate | Once per second |
| Response to a change | Less than 10 s |
| Supply | 5 V (4.7-5.3 V), more than 1 W, ripple below 20 mV |
| Current | 70 mA ± 10 mA; asleep, below 4 mA |
| Works at | -10 to +50 °C, at most 70 % humidity, 86-110 kPa |
| Storage | -20 to +60 °C, at most 90 % humidity |
| Laser life | Up to 8000 hours |
| Size | 71 x 70 x 23 mm |
| Certificates | CE, FCC, RoHS |

Outdoors, humidity is often above 70 %, which is outside the range the sensor is specified for.

## Serial port

9600 baud, 8 data bits, no parity, 1 stop bit. In active mode the sensor sends this frame every second:

| Byte | Content |
|---|---|
| 0 | `AA` |
| 1 | `C0` |
| 2, 3 | PM2.5, low byte then high byte |
| 4, 5 | PM10, low byte then high byte |
| 6, 7 | Sensor ID |
| 8 | Checksum: low byte of the sum of bytes 2-7 |
| 9 | `AB` |

Concentration in µg/m³ = (high x 256 + low) / 10. For example, `AA C0 D4 04 3A 0A A1 60 1D AB` is
PM2.5 = 123.6 and PM10 = 261.8. The commands are in `src/nova_sds011/protocol.py`.

## PWM output

For boards without a free serial port. This library does not use it.

Each cycle lasts 1004 ms ± 1 %. The signal is high for 2 ms plus 1 ms per µg/m³, then low:

    concentration in µg/m³ = high time in ms - 2

So 2 ms is 0, 4 ms is 2, and 1001 ms is 999 µg/m³. The resolution is 1 µg/m³, against 0.1 on the
serial port.

## Making it last

8000 hours is 11 months of continuous use. Where a reading every few minutes is enough, use
`measure()` or `set_working_period()`. One 30-second measurement every 5 minutes uses a tenth of the
laser time, which stretches 8000 hours to about 9 years.

## Mounting

- Keep the inlet and the fan outlet clear, and light out of the inlet.
- A hose on the inlet (6 mm inside, 8 mm outside) may be at most 1 m long. Shorter is better.
- Avoid strong vibration.
- Four mounting holes: three of 3.2 mm and one of 3.5 mm.

## Sources

- Nova Fitness, *SDS011 specification V1.3* and *Laser Dust Sensor Control Protocol V1.3*
  ([copies](https://github.com/bi2air/SDS011/tree/master/datasheet))
- [1] Microcontrollers Lab, [Nova PM SDS011 dust sensor: pinout, working, interfacing, datasheet](https://microcontrollerslab.com/nova-pm-sds011-dust-sensor-pinout-working-interfacing-datasheet/),
  read only as excerpts from a web search
