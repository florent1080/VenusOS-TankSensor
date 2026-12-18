#!/usr/bin/python3 -u
"""VenusOS-TankSensor: a resistive tank sender read by an ADS1115 on the Raspberry Pi, published
on D-Bus like a tank input of a GX device.

  main.py [--simulate FILE] [--config PATH] [--log-level LEVEL]   run the service (runit)
  main.py --print [--seconds N] [--config PATH]                    show the readings, no D-Bus

--simulate FILE: the sender resistance is read from FILE (ohms, or "open") instead of the ADC,
to try levels, shapes and alarms without touching the tank.
"""

import argparse
import json
import logging
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import common  # noqa: E402
import hwconfig  # noqa: E402
import tank  # noqa: E402
import tankcalc  # noqa: E402

log = logging.getLogger('tanksensor')

SAMPLE_MS = 1000            # one reading a second, as dbus-adc
CONNECT_RETRY_S = 5
ADC_GAIN = 4.096            # full scale of the ADS1115 (V): room for the 3.3 V divider


def describe(hw):
    return 'ADS1115 AIN%d, I2C bus %d address 0x%02X' % (hw['ADC_CHANNEL'], hw['I2C_BUS'], hw['I2C_ADDR'])


class AdcReader(object):
    """Volts across the sender; None while the ADS1115 cannot be read (reopened at each try).
    Logs only when that changes."""

    def __init__(self, hardware, adc_factory=None):
        self.hw = hardware
        self.factory = adc_factory or self._ads1115
        self.adc = None
        self.failing = False

    def _ads1115(self):
        from ads1115 import ADS1115
        adc = ADS1115(bus=self.hw['I2C_BUS'], address=self.hw['I2C_ADDR'], gain=ADC_GAIN)
        adc.open()
        return adc

    def read(self):
        try:
            if self.adc is None:
                self.adc = self.factory()
            volts = self.adc.read_voltage(channel=self.hw['ADC_CHANNEL'])
        except Exception as e:
            if not self.failing:
                log.warning('%s not readable: %s', describe(self.hw), e)
            self.failing = True
            self.close()
            return None
        if self.failing:
            log.info('%s readable again', describe(self.hw))
            self.failing = False
        return volts

    def close(self):
        if self.adc is not None:
            try:
                self.adc.close()
            except Exception:
                pass
            self.adc = None


class SimulatedReader(object):
    """Volts the ADC would read for the resistance written in a file ("open": open circuit)."""

    def __init__(self, path, hardware):
        self.path = path
        self.hw = hardware

    def read(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                text = f.read().strip().lower()
            ohms = float('inf') if text == 'open' else float(text)
        except (OSError, ValueError):
            return None
        return tankcalc.volts_for(max(0.0, ohms), self.hw['R_REF'], self.hw['V_SUPPLY'])

    def close(self):
        pass


def print_readings(reader, hardware, seconds):
    end = time.monotonic() + seconds
    while True:
        volts = reader.read()
        ohms = None if volts is None else tankcalc.resistance(volts, hardware['R_REF'], hardware['V_SUPPLY'])
        print(json.dumps({'volts': None if volts is None else round(volts, 4),
                          'ohms': None if ohms is None else (round(ohms, 2) if ohms != float('inf') else 'open')}))
        if time.monotonic() >= end:
            break
        time.sleep(1.0)
    reader.close()


def guarded(name, fn):
    """GLib timer callback that survives an exception (logged) and keeps repeating."""
    def run():
        try:
            fn()
        except Exception:
            log.exception('%s failed', name)
        return True
    return run


def run_service(reader, hardware, legacy, config_path):
    import dbus
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib
    DBusGMainLoop(set_as_default=True)

    log.info('VenusOS-TankSensor %s starting, %s', common.VERSION, describe(hardware))
    bus = dbus.SystemBus()
    device = tank.TankDevice(hardware, legacy, bus=bus, connection=describe(hardware),
                             retire=lambda: hwconfig.retire_legacy(config_path))
    mainloop = GLib.MainLoop()

    GLib.timeout_add(SAMPLE_MS, guarded('sample', lambda: device.sample(reader.read())))

    def connect():
        try:
            device.connect()
        except Exception as e:
            log.warning('tank not published yet (%s), retrying in %d s', e, CONNECT_RETRY_S)
            return True
        device.refresh()            # the readings taken meanwhile, without waiting for the next one
        return False
    if connect():
        GLib.timeout_add_seconds(CONNECT_RETRY_S, connect)

    def on_signal():
        device.stop()
        reader.close()
        mainloop.quit()
        return False
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, on_signal)

    mainloop.run()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description='VenusOS-TankSensor ' + common.VERSION)
    parser.add_argument('--print', action='store_true', dest='print_only',
                        help='print the readings (volts, ohms) once a second and exit (no D-Bus)')
    parser.add_argument('--seconds', type=float, default=5.0, help='with --print: how long (default 5)')
    parser.add_argument('--simulate', metavar='FILE', help='read the sender resistance from FILE')
    parser.add_argument('--config', default=hwconfig.CONFIG_FILE, help='wiring file (%(default)s)')
    parser.add_argument('--log-level', default=None, help='default: WARNING with --print, INFO otherwise')
    args = parser.parse_args(argv)
    level = args.log_level or ('WARNING' if args.print_only else 'INFO')
    # multilog adds the timestamps
    logging.basicConfig(level=getattr(logging, level.upper(), logging.INFO),
                        format='%(levelname)s %(name)s: %(message)s')
    hardware, legacy = hwconfig.load(args.config)
    reader = SimulatedReader(args.simulate, hardware) if args.simulate else AdcReader(hardware)
    if args.print_only:
        print_readings(reader, hardware, args.seconds)
        return 0
    return run_service(reader, hardware, legacy, args.config)


if __name__ == '__main__':
    sys.exit(main())
