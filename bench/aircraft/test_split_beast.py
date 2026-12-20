import unittest
from split_beast import encode, frames, LIMITS


class Framing(unittest.TestCase):
    def test_roundtrip(self):
        rows = [(26,50,b'\x1a'*8),(2**48-1,51,b'\x1a'*15)]
        data = b''.join(encode(*r) for r in rows)
        self.assertEqual(list(frames(data)),rows)
        for bad in [data[:-1],data+b'x',b'\x1a4']:
            with self.assertRaises(ValueError):
                list(frames(bad))

    def test_gap(self):
        for (_,end),(start,_) in zip(LIMITS,LIMITS[1:]):
            self.assertEqual(start-end,2500000000)
