import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('allow_ips', Path(__file__).resolve().parents[1] / 'ops/aws/allow_ips.py')
allow_ips = importlib.util.module_from_spec(spec)
spec.loader.exec_module(allow_ips)


class AllowIpsTests(unittest.TestCase):
    def test_public_addresses_become_single_host_ranges(self):
        self.assertEqual(allow_ips.cidrs(' 8.8.8.8, 1.1.1.1 ,8.8.8.8'), ['1.1.1.1/32', '8.8.8.8/32'])

    def test_anything_wider_or_private_is_refused(self):
        for text in ('', '0.0.0.0/0', '10.0.0.1', '192.168.1.5', '127.0.0.1', '8.8.8.0/24', '2001:4860::8888', 'example.com',
                     '8.8.8.8;rm -rf ~', ','.join(f'8.8.8.{i}' for i in range(1, 11))):
            with self.subTest(text=text), self.assertRaises(ValueError):
                allow_ips.cidrs(text)


if __name__ == '__main__':
    unittest.main()
