import os
import shutil
import tempfile
import unittest

import _path  # noqa: F401
import hwconfig
import main
import tankcalc as tc

HW = dict(hwconfig.HARDWARE)


class FakeAdc(object):
    def __init__(self, volts):
        self.volts = volts
        self.closed = False

    def read_voltage(self, channel=0):
        if isinstance(self.volts, Exception):
            raise self.volts
        return self.volts

    def close(self):
        self.closed = True


class AdcReaderTests(unittest.TestCase):
    def test_reopens_after_errors_and_logs_changes_only(self):
        adcs = [OSError(121, 'Remote I/O error'), FakeAdc(OSError(5, 'EIO')), FakeAdc(1.0)]

        def factory():
            item = adcs.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        reader = main.AdcReader(HW, adc_factory=factory)
        with self.assertLogs('tanksensor', 'INFO') as logs:
            self.assertIsNone(reader.read())          # cannot open
            self.assertIsNone(reader.read())          # opens, read fails: closed again
            self.assertEqual(reader.read(), 1.0)
            self.assertEqual(reader.read(), 1.0)
        self.assertEqual(len(logs.output), 2)         # not readable, readable again

    def test_describe(self):
        self.assertEqual(main.describe(HW), 'ADS1115 AIN0, I2C bus 1 address 0x48')


class SimulatedReaderTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'ohms')

    def tearDown(self):
        shutil.rmtree(self.dir)

    def read(self, text):
        with open(self.path, 'w') as f:
            f.write(text)
        return main.SimulatedReader(self.path, HW).read()

    def test_values(self):
        self.assertAlmostEqual(tc.resistance(self.read('95\n'), 100.0, 3.3), 95.0)
        self.assertEqual(self.read('open'), 3.3)
        self.assertIsNone(self.read('abc'))
        os.remove(self.path)
        self.assertIsNone(main.SimulatedReader(self.path, HW).read())


if __name__ == '__main__':
    unittest.main()
