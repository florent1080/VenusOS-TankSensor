import os
import shutil
import tempfile
import unittest

import _path
import hwconfig

V1_CONF = os.path.join(_path.ROOT, 'tests', 'fixtures', 'tank-sensor-v1.conf')


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'tank-sensor.conf')

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write(self, text):
        with open(self.path, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)

    def test_version_1_file(self):
        hardware, legacy = hwconfig.load(V1_CONF)
        self.assertEqual(hardware, {'I2C_BUS': 1, 'I2C_ADDR': 0x48, 'ADC_CHANNEL': 0, 'R_REF': 100.0,
                                    'V_SUPPLY': 3.3})
        self.assertEqual(legacy, {'CAPACITY': 0.08, 'FLUID_TYPE': 1, 'R_EMPTY': 10.0, 'R_FULL': 180.0,
                                  'POLL_INTERVAL': 3, 'SAMPLES': 5})

    def test_missing_file(self):
        with self.assertLogs('tanksensor.config', 'WARNING'):
            hardware, legacy = hwconfig.load(os.path.join(self.dir, 'none.conf'))
        self.assertEqual((hardware, legacy), (hwconfig.HARDWARE, {}))

    def test_bad_lines_ignored(self):
        self.write('I2C_ADDR=0x49  # second board\nADC_CHANNEL=7\nR_REF=abc\nFOO=1\nV_SUPPLY = 3.28\n')
        with self.assertLogs('tanksensor.config', 'WARNING') as logs:
            hardware, legacy = hwconfig.load(self.path)
        self.assertEqual(len(logs.output), 3)
        self.assertEqual((hardware['I2C_ADDR'], hardware['ADC_CHANNEL'], hardware['R_REF'], hardware['V_SUPPLY']),
                         (0x49, 0, 100.0, 3.28))
        self.assertEqual(legacy, {})


class RetireTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'tank-sensor.conf')
        shutil.copy(V1_CONF, self.path)

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_legacy_lines_commented_out(self):
        with open(self.path, encoding='utf-8') as f:
            before = f.read()
        with self.assertLogs('tanksensor.config', 'INFO'):
            retired = hwconfig.retire_legacy(self.path, now=0)
        self.assertEqual(sorted(retired), sorted(hwconfig.LEGACY))
        with open(self.path, 'rb') as f:
            after = f.read().decode('utf-8')
        self.assertNotIn('\r', after)
        self.assertIn('# R_EMPTY=10   <- moved to the GUI settings on 1970-01-01', after)
        self.assertEqual(len(after.splitlines()), len(before.splitlines()))
        for line in before.splitlines():                        # comments and wiring untouched
            if line.startswith('#') or line.split('=')[0] in hwconfig.HARDWARE:
                self.assertIn(line, after)
        hardware, legacy = hwconfig.load(self.path)
        self.assertEqual((hardware, legacy), (hwconfig.HARDWARE, {}))
        self.assertEqual(hwconfig.retire_legacy(self.path), [])          # once
        self.assertFalse(os.path.exists(self.path + '.tmp'))

    def test_missing_file(self):
        self.assertEqual(hwconfig.retire_legacy(os.path.join(self.dir, 'none.conf')), [])


if __name__ == '__main__':
    unittest.main()
