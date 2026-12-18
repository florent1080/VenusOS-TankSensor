import math
import unittest

import _path  # noqa: F401
import tankcalc as tc


class ResistanceTests(unittest.TestCase):
    def test_divider(self):
        self.assertEqual(tc.resistance(0.0, 100.0, 3.3), 0.0)
        self.assertAlmostEqual(tc.resistance(1.65, 100.0, 3.3), 100.0)
        self.assertTrue(math.isinf(tc.resistance(3.3, 100.0, 3.3)))
        self.assertTrue(math.isinf(tc.resistance(3.5, 100.0, 3.3)))
        self.assertEqual(tc.resistance(-0.001, 100.0, 3.3), 0.0)        # ADC offset below 0 V

    def test_reading_on_the_van(self):
        # 2026-12-18: 20.5 mV on AIN0 -> 0.63 ohm (what version 1 shows as 0 %)
        self.assertAlmostEqual(tc.resistance(0.0205, 100.0, 3.3), 0.625, places=3)

    def test_inverse(self):
        for ohms in (0.0, 10.0, 95.0, 180.0, 300.0):
            self.assertAlmostEqual(tc.resistance(tc.volts_for(ohms, 100.0, 3.3), 100.0, 3.3), ohms)
        self.assertEqual(tc.volts_for(math.inf, 100.0, 3.3), 3.3)


class StandardTests(unittest.TestCase):
    def test_fixed_standards(self):
        self.assertEqual(tc.standard_values(tc.EUROPEAN, 10.0, 170.0), (0.0, 180.0))
        self.assertEqual(tc.standard_values(tc.US, 10.0, 170.0), (240.0, 30.0))

    def test_custom_kept_in_range(self):
        self.assertEqual(tc.standard_values(tc.CUSTOM, 10.0, 180.0), (10.0, 180.0))
        self.assertEqual(tc.standard_values(tc.CUSTOM, 240.0, 30.0), (240.0, 30.0))   # reversed: fine
        self.assertEqual(tc.standard_values(tc.CUSTOM, -5.0, 400.0), (0.0, 300.0))


class CheckInputTests(unittest.TestCase):
    def test_european(self):
        self.assertEqual(tc.check_input(0.0, 0.0, 180.0), tc.STATUS_OK)
        self.assertEqual(tc.check_input(216.0, 0.0, 180.0), tc.STATUS_OK)
        self.assertEqual(tc.check_input(216.1, 0.0, 180.0), tc.STATUS_OPEN)
        self.assertEqual(tc.check_input(math.inf, 0.0, 180.0), tc.STATUS_OPEN)

    def test_custom_10_180(self):
        self.assertEqual(tc.check_input(9.0, 10.0, 180.0), tc.STATUS_OK)
        self.assertEqual(tc.check_input(8.9, 10.0, 180.0), tc.STATUS_ERROR)      # below 90 % of empty
        self.assertEqual(tc.check_input(0.63, 10.0, 180.0), tc.STATUS_ERROR)

    def test_us_short(self):
        self.assertEqual(tc.check_input(27.0, 240.0, 30.0), tc.STATUS_OK)
        self.assertEqual(tc.check_input(26.9, 240.0, 30.0), tc.STATUS_SHORT)
        self.assertEqual(tc.check_input(288.1, 240.0, 30.0), tc.STATUS_OPEN)


class ShapeTests(unittest.TestCase):
    def test_parse(self):
        shape, error = tc.parse_shape('2:5,64:13,89:32')
        self.assertIsNone(error)
        self.assertEqual(shape, [(0.0, 0.0), (0.02, 0.05), (0.64, 0.13), (0.89, 0.32), (1.0, 1.0)])

    def test_no_shape(self):
        self.assertEqual(tc.parse_shape(''), (None, None))
        self.assertEqual(tc.parse_shape(None), (None, None))

    def test_invalid(self):
        for text in ('50', '50:x', '0:10', '50:100', '50:40,40:60', '50:40,60:40'):
            shape, error = tc.parse_shape(text)
            self.assertIsNone(shape, text)
            self.assertTrue(error, text)

    def test_ten_points_at_most(self):
        text = ','.join('%d:%d' % (i * 8, i * 8) for i in range(1, 13))
        shape, error = tc.parse_shape(text)
        self.assertEqual(len(shape), 12)                  # (0,0) + 10 points + (1,1)


class LevelTests(unittest.TestCase):
    def test_linear_clamped(self):
        self.assertEqual(tc.level(10.0, 10.0, 180.0), 0.0)
        self.assertAlmostEqual(tc.level(95.0, 10.0, 180.0), 0.5)
        self.assertEqual(tc.level(5.0, 10.0, 180.0), 0.0)
        self.assertEqual(tc.level(200.0, 10.0, 180.0), 1.0)

    def test_us_reversed(self):
        self.assertAlmostEqual(tc.level(135.0, 240.0, 30.0), 0.5)

    def test_shape(self):
        shape, _ = tc.parse_shape('50:25')
        self.assertAlmostEqual(tc.level(95.0, 10.0, 180.0, shape), 0.25)
        self.assertAlmostEqual(tc.level(52.5, 10.0, 180.0, shape), 0.125)
        self.assertAlmostEqual(tc.level(137.5, 10.0, 180.0, shape), 0.625)
        self.assertEqual(tc.level(180.0, 10.0, 180.0, shape), 1.0)


class MovingAverageTests(unittest.TestCase):
    def test_first_sample_fills(self):
        f = tc.MovingAverage(10)
        self.assertEqual(f.add(2.0), 2.0)
        self.assertAlmostEqual(f.add(3.0), 2.1)

    def test_length_change_uses_history(self):
        f = tc.MovingAverage(10)
        for x in (1.0, 1.0, 4.0, 4.0):
            f.add(x)
        f.set_length(2)
        self.assertEqual(f.add(4.0), 4.0)
        f.set_length(5)                                   # history: ... 1 1 4 4 4 + 4
        self.assertAlmostEqual(f.add(4.0), 17.0 / 5)

    def test_reset(self):
        f = tc.MovingAverage(5)
        f.add(1.0)
        f.reset()
        self.assertEqual(f.add(3.0), 3.0)


class AlarmTests(unittest.TestCase):
    def test_low_with_delay_and_restore(self):
        a = tc.LevelAlarm(high=False)
        self.assertEqual(a.update(0.05, 1, 10, 15, 30, now=100), 0)       # below 10 %: waits 30 s
        self.assertEqual(a.update(0.05, 1, 10, 15, 30, now=129), 0)
        self.assertEqual(a.update(0.05, 1, 10, 15, 30, now=130), 2)
        self.assertEqual(a.update(0.12, 1, 10, 15, 30, now=131), 2)       # restore at 15 %
        self.assertEqual(a.update(0.15, 1, 10, 15, 30, now=132), 2)
        self.assertEqual(a.update(0.16, 1, 10, 15, 30, now=133), 0)

    def test_low_delay_restarts(self):
        a = tc.LevelAlarm(high=False)
        a.update(0.05, 1, 10, 15, 30, now=100)
        a.update(0.20, 1, 10, 15, 30, now=110)                            # back up: timer cleared
        self.assertEqual(a.update(0.05, 1, 10, 15, 30, now=135), 0)
        self.assertEqual(a.update(0.05, 1, 10, 15, 30, now=165), 2)

    def test_high(self):
        a = tc.LevelAlarm(high=True)
        self.assertEqual(a.update(0.95, 1, 90, 80, 0, now=0), 2)
        self.assertEqual(a.update(0.85, 1, 90, 80, 0, now=1), 2)
        self.assertEqual(a.update(0.79, 1, 90, 80, 0, now=2), 0)

    def test_disabled(self):
        a = tc.LevelAlarm(high=False)
        a.update(0.0, 1, 10, 15, 0, now=0)
        self.assertEqual(a.update(0.0, 0, 10, 15, 0, now=1), None)


if __name__ == '__main__':
    unittest.main()
