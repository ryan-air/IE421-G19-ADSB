import unittest
from refresh_compare import collect,compare


class Refresh(unittest.TestCase):
    def test_refresh_is_not_a_change(self):
        r = dict(update_mask=1,icao=1,event_ts_ns=3,lat_e7=0,lon_e7=0,nic=1,nac_p=1,sil=1,nuc_p=1)
        a = collect([r])
        b = collect([dict(r,nic=2),dict(r,update_mask=4096)])
        d = compare(a,b)
        self.assertEqual((d['common'],d['common_quality'],d['refresh']),(1,0,[0,1]))
        with self.assertRaises(ValueError):
            collect([dict(r,update_mask=4097)])
