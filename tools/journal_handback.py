"""Exercise the full native cutover and handback executor, then cold-read."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.journal_handback import apply, current, install, prepare, read
from cloudcourt.store import connect

DUAL = ('a1', 'b1', 'b2', 'a2')


def run_case(root, name, contract, order=None, fenced=True):
    path = root / name
    db = connect(path)
    promotion = prepare(db, fenced)
    install(db)
    result = current(db, contract) if order is None else apply(db, order, contract)
    db.close()
    reopened = connect(path)
    cold = read(reopened)
    reopened.close()
    return {'promotion': promotion['decision'], 'status': result['status'], 'trial': result['trial'], 'cold': cold}


def audit():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        dual = run_case(root, 'dual', 'all-tickets', DUAL)
        bench = run_case(root, 'bench', 'bench-first')
        ordinary = run_case(root, 'ordinary', 'all-tickets')
        unfenced = run_case(root, 'unfenced', 'all-tickets', DUAL, False)
    assert dual['cold'] == [['a1', 'accepted', 3], ['b1', 'accepted', 6],
                            ['b2', 'accepted', 4], ['a2', 'accepted', 2]]
    assert bench['cold'] == ordinary['trial'] == [['a1', 'accepted', 3], ['b1', 'accepted', 6],
                                                  ['a2', 'accepted', 4], ['b2', 'declined', 4]]
    assert (dual['status'], bench['status']) == ('issued', 'issued')
    assert (ordinary['status'], ordinary['cold']) == ('contract-mismatch', [])
    assert unfenced == {'promotion': 'cutover_denied', 'status': 'west-not-writer', 'trial': [], 'cold': []}
    return {'dual': dual, 'bench': bench, 'ordinary': ordinary, 'unfenced': unfenced}


if __name__ == '__main__':
    print(json.dumps(audit(), sort_keys=True))
