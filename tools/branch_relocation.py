"""Standard-library replay of the same volume packet through actual decoders.

Two independent authorizations share one base: a nine-slot physical index
page, reserved slots 2 and 5, and a five-record packet (a->d->e chain, b and
c terminating alone).  The address-proofreading contract keeps probes a and b
on slots 0 and 1 behind an absolute-capable head; the narrow-head handoff
contract may re-issue entry addresses but every branch must land on the
physically adjacent slot, so its placement is solved against the real
short-link arithmetic instead of being hand-filled.
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.index_head import cold_walk
from cloudcourt.index_install import current, install

RECORDS = {'a': (31, 'd'), 'b': (5, None), 'c': (7, None), 'd': (48, 'e'), 'e': (62, None)}
ENTRIES = {'a': [31, 48, 62], 'b': [5], 'c': [7]}
TERMINALS = {'a': 62, 'b': 5, 'c': 7}
RESERVED = {2, 5}
SPAN = 9

# Two entries converge on one shared tail: q joins the p->s->t chain at t.
# The tail is shared by targeting the same records, never by duplicating them.
SHARED_RECORDS = {'p': (10, 's'), 'q': (20, 't'), 's': (30, 't'), 't': (40, None)}
SHARED_ENTRIES = {'p': [10, 30, 40], 'q': [20, 40]}
SHARED_SPAN = 12


def attempt(root, key, records, entries, span, reserved, *, relative, placement=None, pinned=None):
    path = root / key
    path.write_bytes(b'OLD')
    try:
        issued = install(path, records, placement, span, reserved,
                         relative_only=relative, entries=entries, pinned=pinned)
    except ValueError as result:
        return {'status': str(result), 'unchanged': path.read_bytes() == b'OLD'}
    walks = {name: cold_walk(path, issued[name], relative_only=relative) for name in entries}
    return {'status': 'installed',
            'entries': {name: issued[name] for name in entries},
            'walks': walks,
            'terminals': {name: walks[name][-1][1] for name in entries},
            'reserved_bytes': [path.read_bytes()[slot * 3 + 2] for slot in sorted(reserved)]}


def audit():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        fixed = current(RECORDS, SPAN, RESERVED)
        # Address-proofreading contract: original address table, absolute head.
        inspector = attempt(root, 'inspector', RECORDS, ENTRIES, SPAN, RESERVED,
                            relative=False, placement=fixed)
        # Narrow-head handoff contract: entries re-issued by the auto-placement.
        handoff = attempt(root, 'handoff', RECORDS, ENTRIES, SPAN, RESERVED, relative=True)
        # Full ordinary path: compact map against the narrow head must fail.
        ordinary = attempt(root, 'ordinary', RECORDS, ENTRIES, SPAN, RESERVED,
                           relative=True, placement=fixed)
        # Two entries share one tail segment behind the narrow head.
        shared = attempt(root, 'shared-tail', SHARED_RECORDS, SHARED_ENTRIES,
                         SHARED_SPAN, RESERVED, relative=True)
        # Extra reserved slot leaves no room for the chain: page stays untouched.
        lost_bay = attempt(root, 'lost-bay', RECORDS, ENTRIES, SPAN, RESERVED | {7},
                           relative=True)
        # Fixed probes at 0 and 1 block the only adjacent slot: no solution.
        pinned_bay = attempt(root, 'pinned-bay', RECORDS, ENTRIES, SPAN, RESERVED,
                             relative=True, pinned={'a': 0, 'b': 1})
    assert inspector == {'status': 'installed',
                         'entries': {'a': 0, 'b': 1, 'c': 3},
                         'walks': {'a': [[0, 31], [4, 48], [6, 62]],
                                   'b': [[1, 5]], 'c': [[3, 7]]},
                         'terminals': TERMINALS,
                         'reserved_bytes': [197, 197]}
    assert handoff == {'status': 'installed',
                       'entries': {'a': 6, 'b': 0, 'c': 1},
                       'walks': {'a': [[6, 31], [7, 48], [8, 62]],
                                 'b': [[0, 5]], 'c': [[1, 7]]},
                       'terminals': TERMINALS,
                       'reserved_bytes': [197, 197]}
    assert ordinary == {'status': 'short-link-outside-range', 'unchanged': True}
    assert shared == {'status': 'installed',
                      'entries': {'p': 6, 'q': 9},
                      'walks': {'p': [[6, 10], [7, 30], [8, 40]],
                                'q': [[9, 20], [8, 40]]},
                      'terminals': {'p': 40, 'q': 40},
                      'reserved_bytes': [197, 197]}
    assert lost_bay == {'status': 'no-placement', 'unchanged': True}
    assert pinned_bay == {'status': 'no-placement', 'unchanged': True}
    return {'inspector': inspector, 'handoff': handoff, 'ordinary': ordinary,
            'shared_tail': shared, 'lost_bay': lost_bay, 'pinned_bay': pinned_bay}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
