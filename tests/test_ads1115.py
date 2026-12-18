import struct
import sys
import types
import unittest

import _path  # noqa: F401

if 'fcntl' not in sys.modules:                      # Windows: the driver only needs fcntl.ioctl
    sys.modules['fcntl'] = types.SimpleNamespace(ioctl=lambda *a: 0)
import ads1115  # noqa: E402


class FakeI2c(object):
    """The ADS1115 behind /dev/i2c-N: register pointer, config, conversion result."""

    def __init__(self, conversion):
        self.conversion = conversion
        self.pointer = 0
        self.config = None

    def write(self, data):
        self.pointer = data[0]
        if len(data) == 3:
            self.config = struct.unpack('>H', data[1:])[0]

    def read(self, n):
        if self.pointer == 1:
            return struct.pack('>H', 0x8000 | (self.config or 0))      # conversion done
        return struct.pack('>h', self.conversion)

    def close(self):
        pass


class Ads1115Tests(unittest.TestCase):
    def adc(self, conversion):
        adc = ads1115.ADS1115(bus=1, address=0x48, gain=4.096)
        adc._fd = FakeI2c(conversion)
        return adc

    def test_single_shot_config(self):
        adc = self.adc(1000)
        adc.read_raw(channel=2)
        # start, AIN2 vs GND, +-4.096 V, single shot, 128 SPS, comparator off
        self.assertEqual(adc._fd.config, 0x8000 | 0x6000 | 0x0200 | 0x0100 | 0x0080 | 0x0003)

    def test_voltage(self):
        self.assertAlmostEqual(self.adc(32767).read_voltage(0), 4.096)
        self.assertAlmostEqual(self.adc(164).read_voltage(0), 0.0205, places=4)     # 0.63 ohm on the van
        self.assertLess(self.adc(-5).read_voltage(0), 0)

    def test_channel_checked(self):
        with self.assertRaises(ValueError):
            self.adc(0).read_raw(channel=4)


if __name__ == '__main__':
    unittest.main()
