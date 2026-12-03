"""Unit tests for carrier-study.py's aircraft database lookup and grouping.

    python3 -m unittest discover -s core/scripts -p 'test_carrier_study.py'
"""

import gzip
import importlib.util
from pathlib import Path
import tempfile
import unittest

_spec = importlib.util.spec_from_file_location("carrier_study", Path(__file__).with_name("carrier-study.py"))
study = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(study)

# Lines in tar1090-db's layout (real entries from the 2026-11-30 copy, plus
# malformed ones that must be skipped).
DB_LINES = [
    "AC00B1;N8724J;B38M;00;BOEING 737 MAX 8;2018;UMB BANK NA TRUSTEE;",
    "48ae07;SP-LRH;B788;00;BOEING 787-8 Dreamliner;;;",
    "000001;;;10;;;Miscode - VARIOUS;",
    "XYZ123;N1;C172;00;CESSNA;2000;someone;",  # not a hex address
    "A5AA78;N464WN;B737",                      # too few fields
    "",
]


class AircraftDbTest(unittest.TestCase):
    def check(self, db):
        self.assertEqual(set(db), {"AC00B1", "48AE07", "000001"})
        self.assertEqual(db["AC00B1"], {"registration": "N8724J", "type_code": "B38M",
                                        "description": "BOEING 737 MAX 8", "year_built": 2018,
                                        "owner": "UMB BANK NA TRUSTEE"})
        self.assertIsNone(db["48AE07"]["year_built"])
        self.assertEqual(db["48AE07"]["type_code"], "B788")

    def test_plain_and_gzip_files_read_the_same(self):
        with tempfile.TemporaryDirectory() as d:
            plain, packed = Path(d) / "aircraft.csv", Path(d) / "aircraft.csv.gz"
            text = "\n".join(DB_LINES) + "\n"
            plain.write_text(text)
            with gzip.open(packed, "wt") as f:
                f.write(text)
            self.check(study.load_aircraft_db(str(plain)))
            self.check(study.load_aircraft_db(str(packed)))


class OperatorTest(unittest.TestCase):
    def test_airline_callsigns_give_the_designator(self):
        for cs, op in (("SWA1234", "SWA"), ("UAL12A", "UAL"), ("FFT2071", "FFT"), ("EJA507", "EJA"),
                       (" aal3 ", "AAL")):
            self.assertEqual(study.operator_of(cs), op, cs)

    def test_registrations_and_others_give_none(self):
        for cs, reg in (("", ""), ("N8724J", "N8724J"), ("N464WN", ""), ("DAIXP", "D-AIXP"),
                        ("CGABC", ""), ("TEST", ""), ("SWA", ""), ("SWA12345X", "")):
            self.assertEqual(study.operator_of(cs, reg), "", cs)

    def test_a_registration_callsign_that_looks_like_an_airline_is_dropped(self):
        # Some registrations start with three letters and a digit.
        self.assertEqual(study.operator_of("HBA1", "HB-A1"), "")
        self.assertEqual(study.operator_of("HBA1", ""), "HBA")
        # ... and is then marked as a guess.
        self.assertFalse(study.operator_checked("HBA", ""))
        self.assertFalse(study.operator_checked("HBA", "  "))
        self.assertTrue(study.operator_checked("SWA", "N8724J"))
        self.assertFalse(study.operator_checked("", "HB-A1"))


class GroupTest(unittest.TestCase):
    def test_year_bins(self):
        self.assertEqual(study.year_bin(2018), "2015-2019")
        self.assertEqual(study.year_bin(2020), "2020-2024")
        self.assertEqual(study.year_bin(None), "")

    def test_group_counts_and_order(self):
        def ac(op, off, group):
            return {"operator": op, "offset_t0_hz": off, "drift_hz_per_s": 1.0, "residual_sd_hz": 100.0,
                    "main_group": group}
        aircraft = [ac("SWA", 1e5, "above"), ac("SWA", 1.2e5, "above"), ac("SWA", 0.0, "in"),
                    ac("UAL", 0.0, "in"), ac("", 5e4, "above")]
        aircraft[0]["operator_checked"] = True
        aircraft[1]["operator_checked"] = True
        g = study.group_stats(aircraft, "operator")
        self.assertEqual([x["group"] for x in g], ["SWA", "UAL"])  # largest first, '' left out
        self.assertEqual((g[0]["n"], g[0]["above_main_group"], g[0]["in_main_group"]), (3, 2, 1))
        self.assertEqual(g[0]["offset_p50_hz"], 1e5)
        self.assertEqual(g[1]["below_main_group"], 0)
        self.assertEqual((g[0]["operator_unchecked"], g[1]["operator_unchecked"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
