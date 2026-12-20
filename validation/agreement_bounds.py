"""Separate count, spatial eligibility and assignment losses at the 99.9% gate."""
import json
from pathlib import Path
import sys


def bounds(tracker, sbs, maximum, primary):
    if any(type(n) is not int for n in (tracker, sbs, maximum, primary)):
        raise ValueError('expected integer counts')
    capacity = min(tracker, sbs)
    if capacity <= 0 or not 0 <= primary <= maximum <= capacity:
        raise ValueError('inconsistent or empty counts')
    required = (999*max(tracker, sbs)+999)//1000
    result = dict(required=required, feasible_by_counts=capacity>=required,
                  feasible_by_edges=maximum>=required, passed=primary>=required,
                  minimum_count_shortfall=max(0, required-capacity))
    for name, n in [('tracker',tracker), ('sbs',sbs)]:
        result[name] = dict(total=n, primary=primary, agreement=primary/n,
                            count_loss=n-capacity, spatial_loss=capacity-maximum,
                            assignment_loss=maximum-primary)
    return result


def audit(primary, graph):
    a,b = graph['tracker'],graph['sbs']
    n = primary['primary_matches']
    if (primary['primary_positions'] != a['total'] or n+primary['sbs_only'] != b['total']
            or a['matches'] != b['matches']):
        raise ValueError('different denominators or maxima')
    return bounds(a['total'], b['total'], a['matches'], n)


if __name__ == '__main__':
    first, second = sys.argv[1:]
    print(json.dumps(audit(json.loads(Path(first).read_text()),
                           json.loads(Path(second).read_text())), indent=2))
