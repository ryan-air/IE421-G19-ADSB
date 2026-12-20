"""Compare change-only and accepted-position sampling in parked analysis."""
from pathlib import Path
import json
import sys
from refresh_compare import replay_feed

from feed import events
from parked import intervals
from precision import summarize


def sampled(rows):
    for row in rows:
        if row.get('update_mask',0)&4096:
            if row['update_mask']&1:
                raise ValueError('overlapping position bits')
            # Private view for the change-only interval selector. Never serialized.
            yield dict(row,update_mask=(row['update_mask']^4096)|1)
        else:
            yield row


def study(tools,path):
    with replay_feed(tools,path,path.stem[-1]) as dst:
        return [summarize(intervals(rows,with_address=True)) for rows in
                (events(dst,True),sampled(events(dst,True)))]


if __name__=='__main__':
    for p in sys.argv[2:]:
        print(json.dumps(study(Path(sys.argv[1]),Path(p)),allow_nan=False),flush=True)
