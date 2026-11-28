"""Cold receipt proof with a fixed card and two independently signed uses."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.rotor_publish import publish, reopen


def pages(tape):
    return ''.join(row[0] for row in tape)


def audit():
    tracks = [[('K', 1), ('A', 11), ('P', 2), ('B', 13), ('Q', 3), ('C', 17)],
              [('V', 4), ('U', 5), ('D', 19), ('W', 6), ('E', 23), ('X', 7)]]
    prior = 'KVUPWQX'
    mirror = [('A', 'D'), ('D', 'B'), ('B', 'E'), ('E', 'C')]
    custody = [('E', 'B'), ('B', 'D'), ('D', 'A'), ('A', 'C')]
    forward = {'start': 1, 'step': 1}
    reverse = {'start': 4, 'step': -1}
    latest = {'start': 5, 'step': 1}  # The last source receipt was Q, now at column 4.
    with TemporaryDirectory() as tmp:
        a, b, c = (Path(tmp) / name for name in ('mirror', 'custody', 'latest'))
        assert pages(publish(a, forward, tracks, prior, mirror)) == 'ADBEC'
        assert pages(publish(b, reverse, tracks, prior, custody)) == 'EBDAC'
        c.write_text(json.dumps(latest), encoding='utf-8')
        missed = pages(reopen(c, tracks, prior))
        assert missed == 'CADBE'
        rejection = status(a, latest, tracks, prior, mirror)
        assert rejection == 'receiver-order-denied'
        assert pages(reopen(a, tracks, prior)) == 'ADBEC'
        moved = [tracks[0][:], tracks[1]]
        moved[0][1], moved[0][4] = moved[0][4], moved[0][1]
        changed = pages(reopen(a, moved, prior))
        assert changed == 'DBAEC'
        assert status(a, forward, moved, prior, mirror) == 'receiver-order-denied'
        return {'mirror': reopen(a, tracks, prior), 'custody': reopen(b, tracks, prior),
                'ordinary': missed, 'ordinary_publish': rejection, 'move_A': changed}


def status(path, program, tracks, prior, contract):
    try:
        publish(path, program, tracks, prior, contract)
    except ValueError as exc:
        return str(exc)
    return 'signed'


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
