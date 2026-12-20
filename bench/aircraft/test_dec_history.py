import contextlib
import io
import json
import unittest
from unittest.mock import patch

import numpy as np
import dec_history as d


class Transfer(unittest.TestCase):
    def test_split_indices(self):
        cut = d.DAY5
        train = dict(id='a', start=0, end=1, points=[])
        cross = dict(train, start=cut-1, end=cut+1)
        other = dict(train, points=[dict(timestamp=1)])
        out, labels = io.StringIO(), io.StringIO()
        with patch.object(d, 'read', side_effect=[[train,cross],[other]]), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(labels):
            d.stream(['old','new'])
        self.assertEqual(json.loads(labels.getvalue()), {'1':0,'2':1})
        row = json.loads(out.getvalue().splitlines()[-1])
        self.assertEqual((row['id'],row['points'][0]['timestamp']),('1/a',cut+1))

    def test_external_training_forbidden(self):
        x = np.array([[0,1,1,0,0,30]])
        with self.assertRaisesRegex(ValueError, 'external training'):
            d.study(x, {1:1})
