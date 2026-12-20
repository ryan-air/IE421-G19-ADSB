import unittest
from refresh_precision import sampled



class Checks(unittest.TestCase):
    def test_refresh_view_does_not_mutate(self):
        a = [dict(update_mask=4096+16),dict(update_mask=1),dict(icao=10)]
        self.assertEqual(list(sampled(a)),[dict(update_mask=17),a[1],a[2]])
        self.assertEqual(a[0]['update_mask'],4112)
        with self.assertRaises(ValueError):
            list(sampled([dict(update_mask=4097)]))
