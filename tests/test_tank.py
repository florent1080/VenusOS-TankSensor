import unittest

import _path  # noqa: F401
import fake_velib
import hwconfig
import tank
import tankcalc as tc

HW = dict(hwconfig.HARDWARE)
V1 = {'CAPACITY': 0.08, 'FLUID_TYPE': 1, 'R_EMPTY': 10.0, 'R_FULL': 180.0, 'POLL_INTERVAL': 3, 'SAMPLES': 5}
ROOT = tank.SETTINGS_ROOT + '/'


def volts(ohms):
    return tc.volts_for(ohms, HW['R_REF'], HW['V_SUPPLY'])


class Clock(object):
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class TankTests(unittest.TestCase):
    def setUp(self):
        self.bus = fake_velib.FakeBus()
        self.clock = Clock()
        self.retired = []

    def make(self, legacy=V1):
        return tank.TankDevice(HW, legacy, bus=self.bus, vedbus_cls=fake_velib.FakeVeDbusService,
                               settings_cls=fake_velib.FakeSettingsDevice, bus_factory=self.bus.connection,
                               store=fake_velib.FakeStore(self.bus), retire=lambda: self.retired.append(1),
                               clock=self.clock, connection='ADS1115 AIN0, I2C bus 1 address 0x48')

    def start(self, legacy=V1, ohms=95.0):
        dev = self.make(legacy)
        dev.connect()
        if ohms is not None:
            dev.sample(volts(ohms))
        return dev, self.bus.names[tank.SERVICE_NAME]

    def fill(self, dev, ohms, n=60):
        for _ in range(n):
            dev.sample(volts(ohms))

    # ------------------------------------------------------------ publication ----

    def test_published_like_a_gx_tank_input(self):
        dev, svc = self.start()
        self.assertEqual(svc['/DeviceInstance'], 20)
        self.assertEqual(self.bus.settings[ROOT + 'ClassAndVrmInstance'], 'tank:20')
        self.assertEqual((svc['/ProductName'], svc['/Mgmt/ProcessName'], svc['/Connected']),
                         ('Tank sensor (ADS1115)', 'dbus-tank-ads1115', 1))
        self.assertEqual((svc['/Standard'], svc['/RawValueEmpty'], svc['/RawValueFull']), (2, 10.0, 180.0))
        self.assertEqual((svc['/Capacity'], svc['/FluidType'], svc['/FilterLength']), (0.08, 1, 15))
        self.assertEqual((svc['/RawUnit'], svc['/Shape'], svc['/CustomName']), (u'\u03a9', '', ''))
        self.assertEqual((svc['/RawValue'], svc['/Level'], svc['/Remaining'], svc['/Status']), (95.0, 50, 0.04, 0))
        self.assertEqual((svc['/Alarms/Low/State'], svc['/Alarms/High/State']), (None, None))
        self.assertEqual((svc['/Alarms/Low/Enable'], svc['/Alarms/Low/Active'], svc['/Alarms/Low/Restore'],
                          svc['/Alarms/Low/Delay']), (0, 10, 15, 30))
        self.assertEqual((svc['/Alarms/High/Active'], svc['/Alarms/High/Restore'], svc['/Alarms/High/Delay']),
                         (90, 80, 5))
        self.assertEqual(svc.gettext('/Level'), '50%')
        self.assertEqual(svc.gettext('/Standard'), 'Custom')
        self.assertEqual(svc.gettext('/FluidType'), 'Fresh water')
        for path in ('/Capacity', '/FluidType', '/Standard', '/RawValueEmpty', '/Shape', '/FilterLength',
                     '/CustomName', '/Alarms/High/Enable'):
            self.assertIn(path, svc.writeable)
        for path in ('/Level', '/RawValue', '/Status', '/Alarms/Low/State'):
            self.assertNotIn(path, svc.writeable)

    def test_instance_20_taken(self):
        self.bus.settings['/Settings/Devices/other/ClassAndVrmInstance'] = 'tank:20'
        dev, svc = self.start()
        self.assertEqual(svc['/DeviceInstance'], 21)

    # ------------------------------------------------------------ version 1 ----

    def test_first_start_takes_over_version_1(self):
        self.bus.settings['/Settings/Tank/20/Capacity'] = 0.08
        self.bus.settings['/Settings/Tank/20/FluidType'] = 1
        dev, svc = self.start()
        self.assertFalse(any(p.startswith('/Settings/Tank/') for p in self.bus.settings))
        self.assertEqual(self.retired, [1])
        self.assertEqual((self.bus.settings[ROOT + 'RawValueEmpty'], self.bus.settings[ROOT + 'RawValueFull'],
                          self.bus.settings[ROOT + 'Standard']), (10.0, 180.0, 2))

    def test_settings_win_over_the_file_later(self):
        dev, svc = self.start()
        self.assertTrue(svc.set_from_gui('/Capacity', 0.1))
        dev.stop()
        del self.bus.names[tank.SERVICE_NAME]
        dev2, svc2 = self.start(legacy=V1)               # lines put back in the file: ignored
        self.assertEqual(svc2['/Capacity'], 0.1)

    def test_fresh_install_gets_gx_defaults(self):
        dev, svc = self.start(legacy={}, ohms=90.0)
        self.assertEqual((svc['/Standard'], svc['/RawValueEmpty'], svc['/RawValueFull']), (0, 0.0, 180.0))
        self.assertEqual((svc['/Capacity'], svc['/FluidType'], svc['/FilterLength']), (0.2, 0, 10))
        self.assertEqual(svc['/Level'], 50)
        self.assertEqual(self.retired, [])

    # ------------------------------------------------------------ readings ----

    def test_reading_on_the_van_is_out_of_range_with_10_180(self):
        dev, svc = self.start(ohms=0.63)
        self.assertEqual((svc['/RawValue'], svc['/Level'], svc['/Remaining'], svc['/Status']),
                         (0.6, None, None, tc.STATUS_ERROR))

    def test_open_circuit(self):
        dev, svc = self.start(ohms=None)
        dev.sample(HW['V_SUPPLY'])
        self.assertEqual((svc['/RawValue'], svc['/Level'], svc['/Status']), (None, None, tc.STATUS_OPEN))
        dev.sample(volts(250.0))                          # beyond 1.2 x 180
        self.assertEqual((svc['/RawValue'], svc['/Status']), (250.0, tc.STATUS_OPEN))

    def test_adc_unreadable(self):
        dev, svc = self.start()
        dev.sample(None)
        self.assertEqual((svc['/RawValue'], svc['/Level'], svc['/Remaining'], svc['/Status']),
                         (None, None, None, tc.STATUS_UNKNOWN))
        dev.sample(volts(180.0))
        self.assertEqual((svc['/Level'], svc['/Status']), (100, 0))

    def test_averaging_time(self):
        dev, svc = self.start(ohms=95.0)                  # 15 s (5 readings x 3 s in version 1)
        self.fill(dev, 95.0)
        dev.sample(volts(180.0))
        self.assertTrue(50 < svc['/Level'] < 60)
        self.fill(dev, 180.0, n=14)
        self.assertEqual(svc['/Level'], 100)
        self.assertTrue(svc.set_from_gui('/FilterLength', 1))
        dev.sample(volts(95.0))
        self.assertEqual(svc['/Level'], 50)
        self.assertEqual(self.bus.settings[ROOT + 'FilterLength'], 1)

    def test_error_restarts_the_average(self):
        dev, svc = self.start(ohms=95.0)
        self.fill(dev, 95.0)
        dev.sample(None)
        dev.sample(volts(180.0))
        self.assertEqual(svc['/Level'], 100)

    def test_remaining_follows_capacity(self):
        dev, svc = self.start(ohms=95.0)
        self.assertTrue(svc.set_from_gui('/Capacity', 0.1))
        self.assertEqual(svc['/Remaining'], 0.05)

    # ------------------------------------------------------------ standards ----

    def test_european_standard(self):
        dev, svc = self.start(ohms=0.63)
        self.assertTrue(svc.set_from_gui('/Standard', 0))
        self.assertEqual((svc['/RawValueEmpty'], svc['/RawValueFull']), (0.0, 180.0))
        self.assertEqual((self.bus.settings[ROOT + 'RawValueEmpty'], self.bus.settings[ROOT + 'RawValueFull']),
                         (0.0, 180.0))
        self.assertEqual((svc['/Level'], svc['/Status']), (0, 0))       # recomputed at once

    def test_us_standard(self):
        dev, svc = self.start(ohms=None)
        self.assertTrue(svc.set_from_gui('/Standard', 1))
        self.assertEqual((svc['/RawValueEmpty'], svc['/RawValueFull']), (240.0, 30.0))
        dev.sample(volts(135.0))
        self.assertEqual(svc['/Level'], 50)
        dev.sample(volts(20.0))
        self.assertEqual(svc['/Status'], tc.STATUS_SHORT)

    def test_empty_full_only_set_in_custom(self):
        dev, svc = self.start()
        self.assertTrue(svc.set_from_gui('/Standard', 0))
        self.assertFalse(svc.set_from_gui('/RawValueEmpty', 5.0))
        self.assertTrue(svc.set_from_gui('/Standard', 2))
        self.assertEqual((svc['/RawValueEmpty'], svc['/RawValueFull']), (0.0, 180.0))
        self.assertTrue(svc.set_from_gui('/RawValueEmpty', 0.6))
        self.assertFalse(svc.set_from_gui('/RawValueFull', 300.5))
        self.assertEqual(self.bus.settings[ROOT + 'RawValueEmpty'], 0.6)

    def test_calibration_from_the_gui(self):
        dev, svc = self.start(ohms=0.63)
        self.assertEqual(svc['/Status'], tc.STATUS_ERROR)
        self.assertTrue(svc.set_from_gui('/RawValueEmpty', svc['/RawValue']))   # "empty now"
        self.assertEqual((svc['/Level'], svc['/Status']), (0, 0))

    # ------------------------------------------------------------ shape ----

    def test_shape(self):
        dev, svc = self.start(ohms=95.0)
        self.assertTrue(svc.set_from_gui('/Shape', '50:25'))
        self.assertEqual(svc['/Level'], 25)
        self.assertEqual(self.bus.settings[ROOT + 'Shape'], '50:25')
        with self.assertLogs('tanksensor.tank', 'WARNING'):
            self.assertTrue(svc.set_from_gui('/Shape', '50:25,40:60'))
        self.assertEqual(svc['/Level'], 50)                              # invalid: linear
        self.assertTrue(svc.set_from_gui('/Shape', ''))
        self.assertEqual(svc['/Level'], 50)

    # ------------------------------------------------------------ alarms ----

    def test_low_level_alarm(self):
        dev, svc = self.start(ohms=180.0)
        dev.filter.set_length(1)
        self.assertTrue(svc.set_from_gui('/Alarms/Low/Enable', 1))
        dev.sample(volts(180.0))
        self.assertEqual(svc['/Alarms/Low/State'], 0)
        dev.sample(volts(18.5))                               # 5 %
        self.assertEqual(svc['/Alarms/Low/State'], 0)
        self.clock.t += 30
        dev.sample(volts(18.5))
        self.assertEqual(svc['/Alarms/Low/State'], 2)
        dev.sample(volts(35.5))                               # 15 %: restore level reached, not passed
        self.assertEqual(svc['/Alarms/Low/State'], 2)
        dev.sample(volts(37.2))                               # 16 %
        self.assertEqual(svc['/Alarms/Low/State'], 0)
        self.assertTrue(svc.set_from_gui('/Alarms/Low/Enable', False))
        dev.sample(volts(18.5))
        self.assertEqual(svc['/Alarms/Low/State'], None)

    def test_high_level_alarm_kept_during_an_error(self):
        dev, svc = self.start(ohms=180.0)
        self.assertTrue(svc.set_from_gui('/Alarms/High/Enable', 1))
        self.assertTrue(svc.set_from_gui('/Alarms/High/Delay', 0.0))     # spin boxes may send doubles
        self.assertEqual(self.bus.settings[ROOT + 'Alarms/High/Delay'], 0)
        dev.sample(volts(180.0))
        self.assertEqual(svc['/Alarms/High/State'], 2)
        dev.sample(None)
        self.assertEqual(svc['/Alarms/High/State'], 2)

    # ------------------------------------------------------------ settings ----

    def test_gui_writes_saved(self):
        dev, svc = self.start()
        for path, value in (('/CustomName', 'Eau propre'), ('/FluidType', 2), ('/FilterLength', 20),
                            ('/Alarms/Low/Active', 20), ('/Alarms/Low/Restore', 25), ('/Alarms/Low/Delay', 60)):
            self.assertTrue(svc.set_from_gui(path, value), path)
        self.assertEqual(self.bus.settings[ROOT + 'CustomName'], 'Eau propre')
        self.assertEqual(self.bus.settings[ROOT + 'FluidType'], 2)
        self.assertEqual(self.bus.settings[ROOT + 'Alarms/Low/Delay'], 60)

    def test_gui_writes_refused(self):
        dev, svc = self.start()
        for path, value in (('/CustomName', 'x' * 33), ('/CustomName', 5), ('/FilterLength', 0),
                            ('/FilterLength', 61), ('/FilterLength', 2.5), ('/Capacity', -0.01),
                            ('/Capacity', float('nan')), ('/Capacity', 'big'), ('/Standard', 3),
                            ('/FluidType', -1), ('/Alarms/Low/Enable', 2), ('/Alarms/Low/Delay', 61),
                            ('/Alarms/High/Active', 101), ('/Shape', 'x' * 201)):
            self.assertFalse(svc.set_from_gui(path, value), (path, value))
        self.assertEqual(self.bus.settings[ROOT + 'FilterLength'], 15)

    def test_changed_in_localsettings(self):
        dev, svc = self.start(ohms=95.0)
        dev.settings.settings.change('capacity', 0.12)
        self.assertEqual((svc['/Capacity'], svc['/Remaining']), (0.12, 0.06))
        dev.settings.settings.change('standard', 0)
        self.assertEqual((svc['/RawValueEmpty'], svc['/RawValueFull']), (0.0, 180.0))
        dev.settings.settings.change('instance', 'tank:23')
        self.assertEqual(svc['/DeviceInstance'], 23)

    def test_late_signals_of_velib(self):
        self.bus.delay_signals = True                     # velib v3.85-v3.86
        dev, svc = self.start(ohms=0.63)
        self.bus.deliver_signals()
        self.assertTrue(svc.set_from_gui('/Standard', 0))
        self.assertEqual((svc['/RawValueEmpty'], svc['/RawValueFull'], svc['/Level']), (0.0, 180.0, 0))
        self.assertFalse(svc.set_from_gui('/RawValueEmpty', 5.0))         # Europe already, before the signal
        self.bus.deliver_signals()
        self.assertEqual((svc['/Standard'], svc['/RawValueEmpty'], svc['/RawValueFull']), (0, 0.0, 180.0))
        self.assertEqual(self.bus.settings[ROOT + 'RawValueEmpty'], 0.0)

    def test_localsettings_late(self):
        self.bus.fail_settings = True
        dev = self.make()
        dev.sample(volts(95.0))                            # readings go on before D-Bus
        with self.assertRaises(Exception):
            dev.connect()
        self.assertEqual(self.bus.names, {})
        self.bus.fail_settings = False
        dev.connect()
        dev.refresh()
        self.assertEqual(self.bus.names[tank.SERVICE_NAME]['/Level'], 50)


class InitialSettingsTests(unittest.TestCase):
    def test_values_put_in_range(self):
        init = tank.initial_settings({'CAPACITY': 5000.0, 'FLUID_TYPE': -3, 'R_EMPTY': 400.0, 'SAMPLES': 50,
                                      'POLL_INTERVAL': 3})
        self.assertEqual((init['capacity'], init['fluid'], init['standard'], init['empty'], init['full'],
                          init['filter']), (1000.0, 0, 2, 0.0, 180.0, 60))


if __name__ == '__main__':
    unittest.main()
