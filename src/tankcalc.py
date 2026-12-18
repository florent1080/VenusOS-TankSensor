"""Tank level computation, as Venus OS computes it for the tank inputs of a GX device.

Everything here follows dbus-adc 1.50 (victronenergy/dbus-adc, software/src/sensors.c and
adc.c), the service behind the resistive tank inputs of a Cerbo GX or Venus GX, so that this
sensor behaves like one: same standards, same status rules, same shape and alarm logic.
Only the electrical front end differs: dbus-adc reads a 680 ohm pull-up to 5 V, this package a
reference resistor to the 3.3 V of the Raspberry Pi (see resistance()).
"""

import math

# /Standard (localsettings: 0..2)
EUROPEAN, US, CUSTOM = 0, 1, 2
STANDARD_TEXT = {EUROPEAN: 'European (0 to 180 Ohm)', US: 'US (240 to 30 Ohm)', CUSTOM: 'Custom'}
# (empty, full) of each standard; for Custom: the range the two values must stay in
STANDARD_RANGE = {EUROPEAN: (0.0, 180.0), US: (240.0, 30.0), CUSTOM: (0.0, 300.0)}
MAX_RESISTANCE = 300.0           # TANK_MAX_RESISTANCE: highest empty/full value accepted

# /Status (gui-v2 VenusOS.Tank_Status_*)
STATUS_OK, STATUS_OPEN, STATUS_SHORT, STATUS_REVERSE, STATUS_UNKNOWN, STATUS_ERROR = 0, 1, 2, 3, 4, 5
STATUS_TEXT = {STATUS_OK: 'Ok', STATUS_OPEN: 'Open circuit', STATUS_SHORT: 'Short circuited',
               STATUS_REVERSE: 'Reverse polarity', STATUS_UNKNOWN: 'Unknown', STATUS_ERROR: 'Error'}

# /FluidType (dbus-adc fluidTypeDef)
FLUID_TEXT = {0: 'Fuel', 1: 'Fresh water', 2: 'Waste water', 3: 'Live well', 4: 'Oil',
              5: 'Black water (sewage)', 6: 'Gasoline', 7: 'Diesel', 8: 'LPG', 9: 'LNG',
              10: 'Hydraulic oil', 11: 'Raw water'}
FLUID_MAX = 2 ** 31 - 4          # dbus-adc accepts any value up to INT32_MAX - 3

SHAPE_MAX_POINTS = 10            # what the GUI lets you enter
FILTER_MIN_S, FILTER_MAX_S, FILTER_DEFAULT_S = 1, 60, 10
FILTER_RING = 64                 # FILTER_LEN


def resistance(volts, r_ref, v_supply):
    """Resistance of the sender, in ohms, from the voltage across it. Wiring:
    v_supply -- r_ref -- (ADC input) -- sender -- GND. infinite = open circuit."""
    if volts >= v_supply:
        return math.inf
    return max(0.0, r_ref * volts / (v_supply - volts))


def volts_for(ohms, r_ref, v_supply):
    """The inverse of resistance(): what the ADC reads for a sender of `ohms` (simulation)."""
    if math.isinf(ohms):
        return v_supply
    return v_supply * ohms / (r_ref + ohms)


def in_range(x, a, b):
    return min(a, b) <= x <= max(a, b)


def standard_values(standard, empty, full):
    """The (empty, full) values a standard imposes (dbus-adc updateTankLevels): the standard's
    own for European and US; for Custom the given ones, each put back in range if it is not."""
    lo, hi = STANDARD_RANGE[standard]
    if standard != CUSTOM:
        return lo, hi
    if not in_range(empty, lo, hi):
        empty = lo
    if not in_range(full, lo, hi):
        full = hi
    return empty, full


def check_input(ohms, empty, full):
    """Status of a resistive input (dbus-adc checkTankInput)."""
    lo, hi = min(empty, full), max(empty, full)
    if lo > 20 and ohms < 0.9 * lo:
        return STATUS_SHORT
    if ohms > 1.2 * hi:
        return STATUS_OPEN
    if lo > 0 and ohms < 0.9 * lo:
        return STATUS_ERROR                 # SENSOR_STATUS_RANGE
    return STATUS_OK


def parse_shape(text):
    """'<sensor level>:<volume>,...' (percentages, 1-99, both strictly increasing) -> list of
    (sensor fraction, volume fraction) points from (0, 0) to (1, 1); None for no shape (empty or
    invalid text: then the level is linear), and the reason when invalid."""
    if not isinstance(text, str) or not text.strip():
        return None, None
    points = [(0, 0)]
    for item in text.split(',')[:SHAPE_MAX_POINTS]:
        parts = item.split(':')
        try:
            s, v = int(parts[0]), int(parts[1])
        except (IndexError, ValueError):
            return None, 'malformed shape %r' % text
        if not (1 <= s <= 99 and 1 <= v <= 99):
            return None, 'shape level out of range 1-99: %r' % text
        if s <= points[-1][0] or v <= points[-1][1]:
            return None, 'shape level not increasing: %r' % text
        points.append((s, v))
    points.append((100, 100))
    return [(s / 100.0, v / 100.0) for s, v in points], None


def level(ohms, empty, full, shape=None):
    """Fraction 0..1 of the tank (dbus-adc updateTank): linear between empty and full, clamped,
    then mapped through the shape when there is one."""
    x = (ohms - empty) / (full - empty)
    x = min(1.0, max(0.0, x))
    if shape:
        for (s0, v0), (s1, v1) in zip(shape, shape[1:]):
            if s1 >= x:
                return v0 + (x - s0) / (s1 - s0) * (v1 - v0)
    return x


class MovingAverage(object):
    """dbus-adc adcFilter: the mean of the last `length` samples (one a second, so the length is
    the averaging time in seconds); the first sample after a reset fills the whole history."""

    def __init__(self, length=FILTER_DEFAULT_S):
        self.length = length
        self.values = None

    def set_length(self, length):
        self.length = max(1, min(FILTER_RING, int(length)))

    def reset(self):
        self.values = None

    def add(self, x):
        if self.values is None:
            self.values = [x] * FILTER_RING
        self.values = self.values[1:] + [x]
        return sum(self.values[-self.length:]) / self.length


class LevelAlarm(object):
    """A low or high level alarm (dbus-adc checkTankAlarm). update() returns /Alarms/<x>/State:
    None (invalid) when disabled, 2 when active, 0 otherwise. It goes active once the level has
    stayed beyond the active level for `delay` seconds, and back once it crosses the restore
    level."""

    def __init__(self, high):
        self.high = high
        self.state = None
        self.trip_time = None

    def update(self, fraction, enabled, active, restore, delay, now):
        if not enabled:
            self.state, self.trip_time = None, None
            return self.state
        is_active = self.state == 2
        limit = restore if is_active else active
        percent = 100 * fraction
        new_active = percent >= limit if self.high else percent <= limit
        if not new_active:
            self.trip_time = None
        if not is_active and new_active:
            if self.trip_time is None:
                self.trip_time = now
            if now - self.trip_time < delay:
                new_active = False
        self.state = 2 if new_active else 0
        return self.state
