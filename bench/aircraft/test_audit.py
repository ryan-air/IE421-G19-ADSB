"""Regression cases for identity, codec and small-cohort reporting."""
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import aircraft_pairs
import assignment
import feed
import holdout


class Diagnostics(unittest.TestCase):
    def test_namespaces(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            (folder/'feed.json').write_text(json.dumps(dict(first_rx_ns=0, t0_wall_ns=0)))
            msg = ['MSG', '3', '', '', '~000001'] + [''] * 9 + ['0', '0', '', '']
            (folder/'sbs.csv').write_text('header\n1,' + ','.join(msg) + '\n')
            raw = bytearray(72)
            struct.pack_into('<BBHIQ', raw, 0, 85, 1, 1, 1, 2)
            for flag in (0, 4):
                raw[54] = flag
                (folder/'new.bin').write_bytes(b'H\0' + raw)
                for unrestricted in (False, True):
                    for strict in (True, False):
                        out = assignment.compare(folder, unrestricted, keep_namespace=strict)
                        self.assertEqual((out['tracker'], out['sbs']), (1, 1))
                        for mode in ('repository', 'first', 'augment'):
                            self.assertEqual(out[mode]['matches'], int(not strict or flag == 4))

    def test_delete_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'stream.bin'
            path.write_bytes(struct.pack('<HBBHIQ', 16, 68, 1, 0, 42, 100))
            self.assertEqual(next(feed.events(path, True))['icao'], 42)
            with patch.object(feed.wire, 'encode_track_delete', return_value=bytes(16)):
                with self.assertRaisesRegex(ValueError, 'delete round trip'):
                    list(feed.events(path, True))

    def test_address_threshold(self):
        run = [(i, (41., -87.), 9 if i < 10 else 10) for i in range(20)]
        for n in (1, 9, 10):
            paired = aircraft_pairs.summarize([(i, run) for i in range(n)] * 2)
            rows = np.zeros((2*n, 33))
            rows[:, 2] = np.arange(2*n) % n
            result = holdout.summarize(rows, np.ones((2*n, 7)), np.ones(3))
            for summary in (paired, result):
                self.assertEqual(summary['addresses'], n)
                self.assertEqual('bootstrap95_m' in summary, n >= 10)
