# VenusOS-TankSensor

Reads a **resistive tank sender** (European 0-180 Ω, US 240-30 Ω or any custom range up to
300 Ω) with an **ADS1115** ADC on the I2C bus of a Raspberry Pi running Venus OS, and publishes it
**like a tank input of a GX device**: the tank is set up from the GUI, with the very pages of a
Cerbo GX tank input (standard, sensor value when empty and when full, live sensor value, capacity,
fluid type, custom shape, averaging time, low and high level alarms, name).

The computation follows Venus OS's own service for GX tank inputs, `dbus-adc` (1.50): same
standards, same status rules (open circuit, short circuit, out of range), same shape and alarm
logic. Only the electrical front end differs (see [How it measures](#how-it-measures)).

Tested on Venus OS v3.86 (gui-v2 1.3.29) on a Raspberry Pi 5. Installed with
[SetupHelper](https://github.com/kwindrem/SetupHelper).

## What appears in Venus OS

- **Levels > Tanks** and the **Brief** page: the tank, as any tank.
- **Settings > Devices > <tank>**: status, level, remaining volume, and when an alarm is enabled
  its state; **Setup** holds every setting:
  - **Capacity** and **Volume unit**
  - **Standard**: European (0 to 180 Ω), US (240 to 30 Ω) or Custom; with Custom, **Sensor value
    when empty** and **Sensor value when full**
  - **Fluid type**
  - **Custom shape**: up to ten points (sensor level % : volume %) for a tank that is not straight
  - **Averaging time**: 1 to 60 s
  - **Sensor value**: the resistance read now, in Ω (for the calibration)
  - **Low level alarm** and **High level alarm**: enable, active level, restore level, delay. An
    active alarm shows as a Venus OS notification (red banner, Notifications page).
- **Device**: name (editable), VRM device instance (20 by default).

Every setting is kept in localsettings (`/Settings/Devices/ads1115_tank0`): it survives reboots,
updates and reinstalls, and can also be changed from the VRM remote console.

## Calibration

1. With the tank **empty**, open *Setup*, read **Sensor value**, and enter it as **Sensor value
   when empty** (Standard: Custom).
2. With the tank **full**, do the same for **Sensor value when full**.

Or pick the European or US standard when the sender follows it. A reading more than 10 % below
the empty value (or 20 % above the full value) shows the tank as *Error* (out of range), like on a
GX device: check the wiring, or calibrate again.

## Wiring

    3.3 V ── R_REF (100 Ω) ──┬── ADS1115 AIN0
                             │
                        tank sender
                             │
    GND ─────────────────────┴── ADS1115 GND

ADS1115 breakout: VDD to 3.3 V, GND, SDA to GPIO2, SCL to GPIO3, ADDR to GND (address 0x48). The
I2C bus must be on (`dtparam=i2c_arm=on` in `/u-boot/config.txt`).

The wiring is set in `/data/dbus-tank-ads1115/tank-sensor.conf` (installed with the defaults
below when missing, never overwritten):

| Key | Default | |
|---|---|---|
| `I2C_BUS` | 1 | `/dev/i2c-N` |
| `I2C_ADDR` | 0x48 | 0x48-0x4B |
| `ADC_CHANNEL` | 0 | AIN0-AIN3 |
| `R_REF` | 100 | reference resistor, Ω |
| `V_SUPPLY` | 3.3 | voltage across the divider, V |

Restart the service after a change: `svc -t /service/dbus-tank-ads1115`.

## Installation

With SetupHelper's PackageManager (Settings > PackageManager > Inactive packages > new):
package name `VenusOS-TankSensor`, GitHub user `florent1080`, branch/tag `latest`.

Or by hand, as root on the GX device:

    cd /data && wget -qO - https://github.com/florent1080/VenusOS-TankSensor/archive/latest.tar.gz | tar -xzf -
    rm -rf /data/VenusOS-TankSensor && mv /data/VenusOS-TankSensor-latest /data/VenusOS-TankSensor
    /data/VenusOS-TankSensor/setup install

### Upgrading from version 1

Version 1 kept the tank in `tank-sensor.conf` (`CAPACITY`, `FLUID_TYPE`, `R_EMPTY`, `R_FULL`,
`POLL_INTERVAL`, `SAMPLES`). At the first start of version 2 these become the GUI settings:
Custom standard with `R_EMPTY` / `R_FULL`, capacity, fluid type, averaging time
`SAMPLES` x `POLL_INTERVAL` seconds. The lines are then commented out in the file, with the date.
The device keeps its name on D-Bus (`com.victronenergy.tank.ads1115_tank0`) and its device
instance, 20, so VRM goes on with the same tank. The version 1 settings `/Settings/Tank/20` are
removed, and the setup removes the copy of the version 1 code from `/data/dbus-tank-ads1115`.

Version 1 showed any reading below `R_EMPTY` as 0 %; version 2, like a GX device, shows it as out
of range: calibrate the empty value if the tank reads *Error* when empty.

## D-Bus and MQTT

Service `com.victronenergy.tank.ads1115_tank0`, device instance 20 (MQTT: `N/<portal id>/tank/20/...`).

| Path | |
|---|---|
| `/Level` | % (whole number), invalid on error |
| `/Remaining` | m³, invalid on error |
| `/Status` | 0 OK, 1 open circuit, 2 short circuited, 4 unknown (ADC not readable), 5 error (out of range) |
| `/RawValue`, `/RawUnit` | sender resistance, "Ω" |
| `/Capacity` | m³ |
| `/FluidType` | 0 fuel, 1 fresh water, 2 waste water, 3 live well, 4 oil, 5 black water, 6 gasoline, 7 diesel, 8 LPG, 9 LNG, 10 hydraulic oil, 11 raw water |
| `/Standard` | 0 European, 1 US, 2 Custom |
| `/RawValueEmpty`, `/RawValueFull` | Ω (only writable with Custom) |
| `/Shape` | `"<sensor %>:<volume %>,..."`, empty = linear |
| `/FilterLength` | averaging time, s |
| `/Alarms/Low/{Enable,Active,Restore,Delay}`, `/Alarms/High/...` | alarm settings |
| `/Alarms/Low/State`, `/Alarms/High/State` | 0 OK, 2 alarm, invalid when disabled |
| `/CustomName` | name |

Writable paths are saved in localsettings, under `/Settings/Devices/ads1115_tank0` (`Standard`,
`FluidType`, etc.; `ClassAndVrmInstance` = `tank:20`).

## How it measures

Once a second the ADS1115 converts the voltage across the sender (single shot, ±4.096 V range,
128 samples/s). The resistance is `R_REF × V / (V_SUPPLY − V)`. As in `dbus-adc`:

- the status is checked on the reading itself: open circuit above 1.2 × the highest of empty and
  full; short circuit below 0.9 × the lowest when it is above 20 Ω (US senders); out of range
  below 0.9 × the lowest otherwise;
- the level uses the mean of the last *averaging time* readings (restarted after an error),
  linear between empty and full, clamped to 0-100 %, then mapped through the shape;
- an alarm goes active once the level has stayed beyond its active level for its delay, and goes
  back when it crosses its restore level.

Only changes are sent on D-Bus (and MQTT): the sender value is rounded to 0.1 Ω and the level to
the percent.

## Limits

- `dbus-adc` reads a 680 Ω pull-up to 5 V; here the divider runs on the 3.3 V of the Pi, which is
  assumed exact (`V_SUPPLY`): a supply 1 % off moves the resistance read by about 1 %.
- One sender per service. A second sender would need a second service (not provided).
- No temperature input, no voltage or current senders (`/SenseType`).

## Files and logs

- `/data/VenusOS-TankSensor/`: the package; the service runs `src/main.py` from there.
- `/data/dbus-tank-ads1115/tank-sensor.conf`: the wiring.
- Log: `/var/log/dbus-tank-ads1115/current` (`tai64nlocal < /var/log/dbus-tank-ads1115/current`).

Readings without D-Bus (does not disturb the service):

    python3 /data/VenusOS-TankSensor/src/main.py --print --seconds 10

## Development

    src/tankcalc.py   level, status, shape, average and alarms (as dbus-adc)
    src/tank.py       the D-Bus service and its settings
    src/hwconfig.py   the wiring file, version 1 take-over
    src/ads1115.py    ADS1115 driver (raw I2C ioctl, no smbus)
    src/main.py       service, --print, --simulate

Tests (no Venus OS needed, velib is faked), from the package directory:

    python -m unittest discover -s tests -t tests -v

To try levels, shapes and alarms on a GX device without touching the tank, stop the service and
run it with a simulated sender, whose resistance is read from a file (ohms, or `open`):

    svc -d /service/dbus-tank-ads1115
    echo 95 > /tmp/ohms
    python3 /data/VenusOS-TankSensor/src/main.py --simulate /tmp/ohms
    svc -u /service/dbus-tank-ads1115      # afterwards
