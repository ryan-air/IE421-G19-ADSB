import unittest
from types import SimpleNamespace

from header_inventory import scan


def row(t,df,flags=0):
    p = bytes.fromhex('8D406B902015A678D4D220AA4BDA')
    return SimpleNamespace(rx_ns=t,payload=bytes([df*8+5])+p[1:],flags=flags)


class HeaderInventory(unittest.TestCase):
    def test_anchor_and_flags(self):
        rows = [row(0,17),row(1,16,1),row(2,20),row(60_000_000_000,21),
                row(60_000_000_001,16)]
        self.assertEqual(scan(rows)['counts'],dict(records=5,candidate=2,direct=1))

    def test_no_future_anchor(self):
        result = scan([row(0,16),row(1,17)])
        self.assertEqual(result['counts']['direct'],0)
        with self.assertRaises(ValueError):
            scan([row(1,17),row(0,16)])

    def test_short_or_second_error(self):
        a,b = row(0,16),row(1,21)
        a.payload = a.payload[:7]
        b.payload = b.payload[:-1]+bytes([b.payload[-1]^1])
        self.assertEqual(scan([a,b])['counts']['candidate'],0)
