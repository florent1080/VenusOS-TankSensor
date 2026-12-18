"""What the modules of VenusOS-TankSensor share: version, velib, localsettings helpers."""

import logging
import sys

log = logging.getLogger('tanksensor')

VERSION = '2.0'
PROCESS_NAME = 'dbus-tank-ads1115'
VELIB = '/opt/victronenergy/dbus-systemcalc-py/ext/velib_python'
SETTINGS_SERVICE = 'com.victronenergy.settings'
NAME_MAX_BYTES = 32            # /CustomName: 32 bytes of UTF-8, like the GUI allows


def velib():
    """VeDbusService and SettingsDevice from the copy of velib_python shipped with Venus OS."""
    if VELIB not in sys.path:
        sys.path.insert(1, VELIB)
    from settingsdevice import SettingsDevice
    from vedbus import VeDbusService
    return VeDbusService, SettingsDevice


def new_connection(bus_factory=None):
    """A private system bus connection for the service: a retry after a failure starts clean."""
    if bus_factory is not None:
        return bus_factory()
    import dbus
    return dbus.SystemBus(private=True)


def close_connection(conn):
    try:
        conn.close()
    except Exception as e:
        log.debug('closing a D-Bus connection: %s', e)


def parse_instance(value):
    """'tank:20' -> 20"""
    return int(str(value).split(':')[1])


class FreshSettings(object):
    """velib's SettingsDevice (Venus OS v3.85-v3.86) keeps returning the old value of a setting
    until localsettings signals the change back. This wrapper returns what was written meanwhile;
    signalled(key) is called from the change callback."""

    def __init__(self, settings):
        self.settings = settings
        self.written = {}

    def __getitem__(self, key):
        if key in self.written:
            return self.written[key]
        return self.settings[key]

    def __setitem__(self, key, value):
        self.settings[key] = value
        self.written[key] = value

    def signalled(self, key):
        self.written.pop(key, None)

    def __getattr__(self, name):
        return getattr(self.settings, name)


class LocalSettingsStore(object):
    """Reads and removes whole groups of localsettings (settings this package does not own:
    the ones version 1 left behind)."""

    def __init__(self, bus):
        self.bus = bus

    def get(self, group):
        """{relative path: value} of a group, None when it does not exist."""
        import dbus
        try:
            obj = self.bus.get_object(SETTINGS_SERVICE, group)
            value = obj.GetValue(dbus_interface='com.victronenergy.BusItem')
        except dbus.exceptions.DBusException:
            return None
        if not isinstance(value, dict):
            return None
        return dict((str(k), v) for k, v in value.items())

    def remove(self, group, keys):
        if not keys:
            return
        obj = self.bus.get_object(SETTINGS_SERVICE, group)
        obj.RemoveSettings(sorted(keys), dbus_interface='com.victronenergy.Settings')


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def fmt(pattern):
    """GetText callback: '---' for an invalid value."""
    def text(path, value):
        if value is None or value == []:
            return '---'
        try:
            return pattern % value
        except (TypeError, ValueError):
            return str(value)
    return text


def choice(table):
    def text(path, value):
        if value is None or value == []:
            return '---'
        return table.get(value, str(value))
    return text
