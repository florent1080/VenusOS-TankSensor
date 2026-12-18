"""The tank on D-Bus: com.victronenergy.tank.ads1115_tank0, set up like a tank input of a GX device.

Same paths and settings as dbus-adc 1.50 publishes for a resistive tank input, so gui-v2 shows
its own pages (Settings > Devices > <tank>, then Setup): standard (European, US, Custom), sensor
value when empty and when full, live sensor value, capacity, fluid type, custom shape, averaging
time, low and high level alarms, name. Every setting lives in localsettings under
/Settings/Devices/ads1115_tank0 and can be changed from the GUI, the remote console or D-Bus.

The device instance stays 20, the one version 1 used, so VRM goes on with the same tank.
"""

import logging
import math
import time

import common
import hwconfig
import tankcalc as tc

log = logging.getLogger('tanksensor.tank')

IDENT = 'ads1115_tank0'
SERVICE_NAME = 'com.victronenergy.tank.' + IDENT
SETTINGS_ROOT = '/Settings/Devices/' + IDENT
OLD_SETTINGS = '/Settings/Tank/20'            # version 1: Capacity, FluidType
DEFAULT_INSTANCE = 'tank:20'
PRODUCT_ID = 0xFFFF                           # no product id
PRODUCT_NAME = 'Tank sensor (ADS1115)'
CAPACITY_MAX = 1000.0                         # m3, as dbus-adc
SHAPE_MAX_CHARS = 200
ALARM_DEFAULTS = {                            # dbus-adc: enable, active %, restore %, delay s
    'Low': (0, 10, 15, 30),
    'High': (0, 90, 80, 5),
}
ALARM_KEYS = ('Enable', 'Active', 'Restore', 'Delay')


def initial_settings(legacy):
    """Initial values of the settings: those of version 1 (tank-sensor.conf) when present,
    otherwise the defaults of a GX tank input."""
    capacity = legacy.get('CAPACITY', 0.2)
    capacity = float(min(CAPACITY_MAX, max(0.0, capacity)))
    fluid = legacy.get('FLUID_TYPE', 0)
    fluid = int(fluid) if 0 <= fluid <= tc.FLUID_MAX else 0
    if 'R_EMPTY' in legacy or 'R_FULL' in legacy:
        standard = tc.CUSTOM
        empty, full = tc.standard_values(tc.CUSTOM, float(legacy.get('R_EMPTY', 0.0)),
                                         float(legacy.get('R_FULL', 180.0)))
    else:
        standard = tc.EUROPEAN
        empty, full = tc.STANDARD_RANGE[tc.EUROPEAN]
    if 'SAMPLES' in legacy or 'POLL_INTERVAL' in legacy:
        seconds = legacy.get('SAMPLES', 5) * legacy.get('POLL_INTERVAL', 3)
        filter_length = int(min(tc.FILTER_MAX_S, max(tc.FILTER_MIN_S, seconds)))
    else:
        filter_length = tc.FILTER_DEFAULT_S
    return {'capacity': capacity, 'fluid': fluid, 'standard': standard, 'empty': float(empty),
            'full': float(full), 'filter': filter_length}


def _int_in(lo, hi):
    def valid(value):
        return common.is_number(value) and float(value).is_integer() and lo <= value <= hi
    return valid


def _number_in(lo, hi):
    def valid(value):
        return common.is_number(value) and math.isfinite(value) and lo <= value <= hi
    return valid


def _switch(value):
    """0 or 1; a GUI switch may also send a boolean."""
    return isinstance(value, (int, float)) and value in (0, 1)


def _text(value):
    return isinstance(value, str) and len(value.encode('utf-8')) <= common.NAME_MAX_BYTES


def _shape_text(value):
    return isinstance(value, str) and len(value) <= SHAPE_MAX_CHARS


# setting key -> (D-Bus path, cast, validation of a GUI write)
SETTING_PATHS = {
    'name': ('/CustomName', str, _text),
    'filter': ('/FilterLength', int, _int_in(tc.FILTER_MIN_S, tc.FILTER_MAX_S)),
    'capacity': ('/Capacity', float, _number_in(0.0, CAPACITY_MAX)),
    'fluid': ('/FluidType', int, _int_in(0, tc.FLUID_MAX)),
    'standard': ('/Standard', int, _int_in(tc.EUROPEAN, tc.CUSTOM)),
    'empty': ('/RawValueEmpty', float, _number_in(0.0, tc.MAX_RESISTANCE)),
    'full': ('/RawValueFull', float, _number_in(0.0, tc.MAX_RESISTANCE)),
    'shape': ('/Shape', str, _shape_text),
}
for _which in ('Low', 'High'):
    SETTING_PATHS['alarm%sEnable' % _which] = ('/Alarms/%s/Enable' % _which, int, _switch)
    SETTING_PATHS['alarm%sActive' % _which] = ('/Alarms/%s/Active' % _which, int, _int_in(0, 100))
    SETTING_PATHS['alarm%sRestore' % _which] = ('/Alarms/%s/Restore' % _which, int, _int_in(0, 100))
    SETTING_PATHS['alarm%sDelay' % _which] = ('/Alarms/%s/Delay' % _which, int, _int_in(0, 60))

TEXTS = {
    '/Level': common.fmt('%d%%'),
    '/Remaining': common.fmt('%.4f m3'),
    '/Capacity': common.fmt('%.3f m3'),
    '/RawValue': common.fmt('%.1f ohm'),
    '/RawValueEmpty': common.fmt('%.1f ohm'),
    '/RawValueFull': common.fmt('%.1f ohm'),
    '/FilterLength': common.fmt('%d s'),
    '/Status': common.choice(tc.STATUS_TEXT),
    '/FluidType': common.choice(tc.FLUID_TEXT),
    '/Standard': common.choice(tc.STANDARD_TEXT),
}


class TankDevice(object):
    def __init__(self, hardware, legacy, bus=None, vedbus_cls=None, settings_cls=None, bus_factory=None,
                 store=None, retire=None, clock=time.monotonic, connection='ADS1115'):
        self.hardware = hardware
        self.legacy = legacy
        self.bus = bus
        self._classes = (vedbus_cls, settings_cls) if vedbus_cls else None
        self.bus_factory = bus_factory
        self.store = store
        self.retire = retire if retire is not None else (lambda: hwconfig.retire_legacy())
        self.clock = clock
        self.connection = connection
        self.svc = None
        self.svc_bus = None
        self.settings = None
        self.instance = None
        self.filter = tc.MovingAverage()
        self.alarms = {'Low': tc.LevelAlarm(high=False), 'High': tc.LevelAlarm(high=True)}
        self.shape = None
        self.raw_volts = None         # last reading (None: the ADC could not be read)
        self.filtered_volts = None    # its moving average, while the input is valid
        self.has_reading = False
        self._fraction = None         # level of the last computation (None: invalid)

    # ------------------------------------------------------------------ settings ----

    def settings_spec(self):
        init = initial_settings(self.legacy)
        r = SETTINGS_ROOT
        spec = {
            'instance': [r + '/ClassAndVrmInstance', DEFAULT_INSTANCE, 0, 0],
            'name': [r + '/CustomName', '', 0, 0],
            'filter': [r + '/FilterLength', init['filter'], tc.FILTER_MIN_S, tc.FILTER_MAX_S],
            'capacity': [r + '/Capacity', init['capacity'], 0.0, CAPACITY_MAX],
            'fluid': [r + '/FluidType', init['fluid'], 0, tc.FLUID_MAX],
            'standard': [r + '/Standard', init['standard'], tc.EUROPEAN, tc.CUSTOM],
            'empty': [r + '/RawValueEmpty', init['empty'], 0.0, tc.MAX_RESISTANCE],
            'full': [r + '/RawValueFull', init['full'], 0.0, tc.MAX_RESISTANCE],
            'shape': [r + '/Shape', '', 0, 0],
        }
        for which, defaults in ALARM_DEFAULTS.items():
            for key, default in zip(ALARM_KEYS, defaults):
                hi = 1 if key == 'Enable' else 60 if key == 'Delay' else 100
                spec['alarm%s%s' % (which, key)] = [r + '/Alarms/%s/%s' % (which, key), default, 0, hi]
        return spec

    def _migrate(self):
        """Once settings exist: version 1 settings removed, version 1 lines of the wiring file
        commented out (their values were the initial settings)."""
        try:
            store = self.store or common.LocalSettingsStore(self.bus)
            old = store.get(OLD_SETTINGS)
            if old:
                store.remove(OLD_SETTINGS, list(old))
                log.info('version 1 settings %s removed', OLD_SETTINGS)
        except Exception:
            log.exception('version 1 settings not removed')
        if self.legacy:
            self.retire()

    def _value(self, key):
        return SETTING_PATHS[key][1](self.settings[key])

    def _alarm_settings(self, which):
        return [int(self.settings['alarm%s%s' % (which, key)]) for key in ALARM_KEYS]

    # ------------------------------------------------------------------ D-Bus ----

    def connect(self):
        if self.svc is not None:
            return
        VeDbusService, SettingsDevice = self._classes or common.velib()
        if self.settings is None:
            self.settings = common.FreshSettings(
                SettingsDevice(self.bus, self.settings_spec(), self._setting_changed, timeout=0))
            self._migrate()
        self.instance = common.parse_instance(self.settings['instance'])
        self._apply_standard()
        self._load_shape()
        self.filter.set_length(self._value('filter'))
        conn = common.new_connection(self.bus_factory)
        try:
            svc = VeDbusService(SERVICE_NAME, bus=conn, register=False)
            add = svc.add_path
            add('/Mgmt/ProcessName', common.PROCESS_NAME)
            add('/Mgmt/ProcessVersion', common.VERSION)
            add('/Mgmt/Connection', self.connection)
            add('/DeviceInstance', self.instance)
            add('/ProductId', PRODUCT_ID, gettextcallback=common.fmt('0x%X'))
            add('/ProductName', PRODUCT_NAME)
            add('/FirmwareVersion', common.VERSION)
            add('/Connected', 1)
            add('/RawUnit', u'\u03a9')
            for key, (path, cast, valid) in sorted(SETTING_PATHS.items(), key=lambda kv: kv[1][0]):
                add(path, self._value(key), writeable=True, onchangecallback=self._writer(key),
                    gettextcallback=TEXTS.get(path))
            for path, value in sorted(self.values().items()):
                add(path, value, gettextcallback=TEXTS.get(path))
            svc.register()
        except Exception:
            common.close_connection(conn)
            raise
        self.svc, self.svc_bus = svc, conn
        log.info('tank published as %s, device instance %d', SERVICE_NAME, self.instance)

    def stop(self):
        if self.svc_bus is not None:
            common.close_connection(self.svc_bus)
        self.svc = self.svc_bus = None

    # ------------------------------------------------------------------ readings ----

    def sample(self, volts):
        """One reading a second: the voltage across the sender, None when the ADC could not be
        read. Feeds the average and the alarms, then publishes."""
        self.raw_volts = volts
        self.has_reading = True
        values = self.values(feed=True)
        if self.settings is not None and values['/Level'] is not None:
            now = self.clock()
            fraction = self._fraction
            for which, alarm in self.alarms.items():
                enabled, active, restore, delay = self._alarm_settings(which)
                values['/Alarms/%s/State' % which] = alarm.update(fraction, enabled, active, restore, delay, now)
        self._publish(values)

    def values(self, feed=False):
        """The measured paths, as dbus-adc updateTank computes them. With feed, the reading goes
        into the average (once per reading); otherwise (a setting changed) the last average is
        used again."""
        out = {'/Alarms/Low/State': self.alarms['Low'].state, '/Alarms/High/State': self.alarms['High'].state}
        self._fraction = None
        hw = self.hardware
        volts = self.raw_volts
        if volts is None or self.settings is None:
            self.filter.reset()
            self.filtered_volts = None
            out.update({'/RawValue': None, '/Level': None, '/Remaining': None, '/Status': tc.STATUS_UNKNOWN})
            return out
        ohms = tc.resistance(volts, hw['R_REF'], hw['V_SUPPLY'])
        out['/RawValue'] = round(ohms, 1) if math.isfinite(ohms) else None
        empty, full, capacity = self._value('empty'), self._value('full'), self._value('capacity')
        status = tc.STATUS_UNKNOWN if full == empty else tc.check_input(ohms, empty, full)
        if status != tc.STATUS_OK:
            self.filter.reset()
            self.filtered_volts = None
            out.update({'/Level': None, '/Remaining': None, '/Status': status})
            return out
        if feed or self.filtered_volts is None:
            self.filtered_volts = self.filter.add(volts)
        ohms = tc.resistance(self.filtered_volts, hw['R_REF'], hw['V_SUPPLY'])
        fraction = tc.level(ohms, empty, full, self.shape)
        self._fraction = fraction
        # whole percent, cut down like dbus-adc; the 1e-6 keeps 0.5 from reading 49 % (float noise)
        out.update({'/Level': int(100 * fraction + 1e-6), '/Remaining': round(fraction * capacity, 4),
                    '/Status': tc.STATUS_OK})
        return out

    def refresh(self):
        """Publishes again after a setting changed, without a new reading."""
        if self.has_reading:
            self._publish(self.values())

    def _publish(self, values):
        if self.svc is None:
            return
        with self.svc as s:
            for path, value in values.items():
                if s[path] != value:
                    s[path] = value

    # ------------------------------------------------------------------ changes ----

    def _apply_standard(self):
        """Empty and full values kept in line with the standard (dbus-adc updateTankLevels)."""
        standard = self._value('standard')
        if standard not in tc.STANDARD_RANGE:
            return
        empty, full = tc.standard_values(standard, self._value('empty'), self._value('full'))
        for key, value in (('empty', empty), ('full', full)):
            if self._value(key) != value:
                self.settings[key] = float(value)
            if self.svc is not None and self.svc[SETTING_PATHS[key][0]] != value:
                self.svc[SETTING_PATHS[key][0]] = float(value)

    def _load_shape(self):
        shape, error = tc.parse_shape(self._value('shape'))
        if error:
            log.warning('%s: linear level used', error)
        self.shape = shape

    def _after(self, key):
        if key == 'standard':
            self._apply_standard()
        elif key == 'shape':
            self._load_shape()
        elif key == 'filter':
            self.filter.set_length(self._value('filter'))
        if key in ('standard', 'empty', 'full', 'capacity', 'shape'):
            self.refresh()

    def _writer(self, key):
        path, cast, valid = SETTING_PATHS[key]

        def write(p, value):
            if not valid(value):
                log.info('%s: value %r refused', path, value)
                return False
            if key in ('empty', 'full') and self._value('standard') != tc.CUSTOM:
                log.info('%s: only set with the Custom standard, %r refused', path, value)
                return False
            try:
                self.settings[key] = cast(value)
            except Exception:
                log.exception('%s: cannot save %r', path, value)
                return False
            self._after(key)
            return True
        return write

    def _setting_changed(self, setting, old, new):
        if self.settings is not None:
            self.settings.signalled(setting)
        if self.svc is None or new is None:
            return
        if setting == 'instance':
            try:
                instance = common.parse_instance(new)
            except (ValueError, IndexError):
                return
            if instance != self.instance:
                self.instance = instance
                self.svc['/DeviceInstance'] = instance
            return
        if setting not in SETTING_PATHS:
            return
        path, cast, valid = SETTING_PATHS[setting]
        try:
            value = cast(new)
        except (TypeError, ValueError):
            return
        if self.svc[path] != value:
            self.svc[path] = value
        self._after(setting)
