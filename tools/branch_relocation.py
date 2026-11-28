"""Standard-library replay of the same volume packet through two actual decoders."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.index_head import cold_walk
from cloudcourt.index_install import current, install

RECORDS = {'a': (31, 'd'), 'b': (5, None), 'c': (7, None), 'd': (48, 'e'), 'e': (62, None)}
ENTRIES = {'a': [31, 48, 62], 'b': [5], 'c': [7]}
RESERVED = {2, 5}
SPAN = 9
NARROW = {'a': 6, 'b': 0, 'c': 1, 'd': 7, 'e': 8}


def attempt(root, key, placement, relative, reserved=RESERVED):
    path = root / key
    path.write_bytes(b'OLD')
    try:
        install(path, RECORDS, placement, SPAN, reserved, relative_only=relative, entries=ENTRIES)
    except ValueError as result:
        return {'status': str(result), 'unchanged': path.read_bytes() == b'OLD'}
    return {'status': 'installed', 'a': cold_walk(path, placement['a'], relative_only=relative),
            'b': cold_walk(path, placement['b'], relative_only=relative),
            'reserved_bytes': [path.read_bytes()[slot*3+2] for slot in sorted(reserved)]}


def audit():
    with TemporaryDirectory() as directory:
        root = Path(directory)
        fixed = current(RECORDS, SPAN, RESERVED)
        inspector = attempt(root, 'inspector', fixed, False)
        handoff = attempt(root, 'handoff', NARROW, True)
        ordinary = attempt(root, 'ordinary', fixed, True)
        lost_bay = attempt(root, 'lost-bay', NARROW, True, RESERVED | {7})
    assert inspector == {'status': 'installed', 'a': [[0, 31], [4, 48], [6, 62]],
                         'b': [[1, 5]], 'reserved_bytes': [197, 197]}
    assert handoff == {'status': 'installed', 'a': [[6, 31], [7, 48], [8, 62]],
                       'b': [[0, 5]], 'reserved_bytes': [197, 197]}
    assert ordinary == {'status': 'short-link-outside-range', 'unchanged': True}
    assert lost_bay == {'status': 'slot-unavailable', 'unchanged': True}
    return {'inspector': inspector, 'handoff': handoff, 'ordinary': ordinary, 'lost_bay': lost_bay}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
