"""The wiring file, /data/dbus-tank-ads1115/tank-sensor.conf: KEY=value lines, # comments.

Since version 2 it only describes the wiring (I2C bus and address, ADC input, reference
resistor, supply voltage). The tank itself (capacity, fluid, empty and full values...) is set in
the GUI, like a tank input of a GX device, and kept in localsettings.

Version 1 kept the tank in this file too (LEGACY keys). At the first start of version 2 those
values become the initial GUI settings; the lines are then commented out, so the file never
shows a value that is no longer used.
"""

import logging
import os
import time

log = logging.getLogger('tanksensor.config')

CONFIG_FILE = '/data/dbus-tank-ads1115/tank-sensor.conf'

HARDWARE = {
    'I2C_BUS': 1,            # /dev/i2c-1: GPIO header of the Raspberry Pi
    'I2C_ADDR': 0x48,        # ADS1115 ADDR pin to GND
    'ADC_CHANNEL': 0,        # AIN0..AIN3
    'R_REF': 100.0,          # ohms, from the supply to the ADC input
    'V_SUPPLY': 3.3,         # volts across the divider
}
LEGACY = {
    'CAPACITY': 0.08,        # m3
    'FLUID_TYPE': 1,
    'R_EMPTY': 10.0,         # ohms
    'R_FULL': 180.0,
    'POLL_INTERVAL': 3,      # s, version 1 read the sender every POLL_INTERVAL s...
    'SAMPLES': 5,            # ... and averaged the last SAMPLES readings
}
LIMITS = {
    'I2C_BUS': (0, 99), 'I2C_ADDR': (0x48, 0x4B), 'ADC_CHANNEL': (0, 3),
    'R_REF': (1.0, 100000.0), 'V_SUPPLY': (1.0, 6.0),
}


def _parse(key, text, default):
    if isinstance(default, float):
        return float(text)
    if text.lower().startswith('0x'):
        return int(text, 16)
    return int(text)


def load(path=CONFIG_FILE):
    """(hardware, legacy): the wiring (defaults for missing or invalid keys) and the version 1
    tank values still present in the file (only those)."""
    hardware, legacy = dict(HARDWARE), {}
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.readlines()
    except OSError as e:
        log.warning('%s not read (%s): default wiring', path, e)
        return hardware, legacy
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        value = value.split('#', 1)[0].strip()
        table = HARDWARE if key in HARDWARE else LEGACY if key in LEGACY else None
        if table is None:
            log.warning('%s line %d: unknown key %s ignored', path, number, key)
            continue
        try:
            parsed = _parse(key, value, table[key])
        except ValueError:
            log.warning('%s line %d: invalid value %r for %s ignored', path, number, value, key)
            continue
        lo, hi = LIMITS.get(key, (None, None))
        if lo is not None and not lo <= parsed <= hi:
            log.warning('%s line %d: %s=%s out of range %s-%s, ignored', path, number, key, value, lo, hi)
            continue
        (hardware if table is HARDWARE else legacy)[key] = parsed
    return hardware, legacy


def retire_legacy(path=CONFIG_FILE, now=None):
    """Comments out the version 1 tank lines (atomically). Returns the keys retired."""
    try:
        with open(path, encoding='utf-8') as f:
            lines = f.readlines()
    except OSError:
        return []
    day = time.strftime('%Y-%m-%d', time.localtime(now))
    retired, out = [], []
    for line in lines:
        stripped = line.strip()
        key = stripped.split('=', 1)[0].strip() if '=' in stripped and not stripped.startswith('#') else None
        if key in LEGACY:
            retired.append(key)
            out.append('# %s   <- moved to the GUI settings on %s (Settings > Devices > tank > Setup)\n'
                       % (stripped, day))
        else:
            out.append(line if line.endswith('\n') else line + '\n')
    if not retired:
        return []
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            f.writelines(out)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        log.warning('cannot update %s: %s', path, e)
        return []
    log.info('%s: %s now set in the GUI, lines commented out', path, ', '.join(retired))
    return retired
