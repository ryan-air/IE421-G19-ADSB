import unittest
from paired_detours import compare


class Pairing(unittest.TestCase):
    def test_shared(self):
        a = ('a',1,(1,2),True,True)
        b = ('a',5001,(1,2),False,None)
        self.assertEqual(compare([a],[b]),{'isolated_large/equal_True/isolated_False/large_None':1})
        with self.assertRaises(ValueError):
            compare([a,a],[b])
        with self.assertRaises(ValueError):
            compare([a],[b,b])
