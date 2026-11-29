"""Exercise native cutover plus hand-filled and automatic replay, then cold-read."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from cloudcourt.journal_handback import (
    DEFAULT_CASE, apply, current, install, issue, prepare, read,
)
from cloudcourt.store import connect

DUAL = ('a1', 'b1', 'b2', 'a2')


def run_case(root, name, contract, order=None, fenced=True, execute=issue, case=None):
    path = root / name
    db = connect(path)
    promotion = prepare(db, fenced)
    install(db)
    if execute is issue:
        result = issue(db, contract, case)
    elif order is None:
        result = current(db, contract, case)
    else:
        result = apply(db, order, contract, case)
    db.close()
    reopened = connect(path)
    cold = read(reopened)
    reopened.close()
    return {'promotion': promotion['decision'], 'status': result['status'],
            'trial': result['trial'], 'cold': cold}


def audit():
    with TemporaryDirectory() as folder:
        root = Path(folder)
        dual = run_case(root, 'dual', 'all-tickets', DUAL, execute=apply)
        bench = run_case(root, 'bench', 'bench-first')
        ordinary = run_case(root, 'ordinary', 'all-tickets', execute=current)
        unfenced = run_case(root, 'unfenced', 'all-tickets', DUAL, False, execute=apply)
    assert dual['cold'] == [['a1', 'accepted', 3], ['b1', 'accepted', 6],
                            ['b2', 'accepted', 4], ['a2', 'accepted', 2]]
    assert bench['cold'] == ordinary['trial'] == [['a1', 'accepted', 3], ['b1', 'accepted', 6],
                                                  ['a2', 'accepted', 4], ['b2', 'declined', 4]]
    assert (dual['status'], bench['status']) == ('issued', 'issued')
    assert (ordinary['status'], ordinary['cold']) == ('contract-mismatch', [])
    assert unfenced == {'promotion': 'cutover_denied', 'status': 'west-not-writer', 'trial': [], 'cold': []}
    return {'dual': dual, 'bench': bench, 'ordinary': ordinary, 'unfenced': unfenced}


def self_check(folder):
    """Five acceptance checks for the extended regression tool."""
    root = Path(folder)
    checks = {}

    checks['automatic-plans-bind'] = (
        run_case(root, 'plan-bind', 'all-tickets')['cold'] ==
        [['a1', 'accepted', 3], ['b1', 'accepted', 6],
         ['b2', 'accepted', 4], ['a2', 'accepted', 2]] and
        run_case(root, 'plan-bench', 'bench-first')['cold'] ==
        [['a1', 'accepted', 3], ['b1', 'accepted', 6],
         ['a2', 'accepted', 4], ['b2', 'declined', 4]]
    )

    rerun = run_case(root, 'ordinary-again', 'all-tickets', execute=current)
    again = run_case(root, 'ordinary-once-more', 'all-tickets', execute=current)
    checks['ordinary-rerun-stable'] = (
        rerun == again
        and rerun['status'] == 'contract-mismatch' and rerun['cold'] == []
        and rerun['trial'] == [['a1', 'accepted', 3], ['b1', 'accepted', 6],
                               ['a2', 'accepted', 4], ['b2', 'declined', 4]]
    )

    checks['unfenced-loses-eligibility'] = run_case(
        root, 'unfenced-again', 'all-tickets', DUAL, False, execute=apply
    ) == {'promotion': 'cutover_denied', 'status': 'west-not-writer', 'trial': [], 'cold': []}

    checks['no-interleaving-writes-nothing'] = run_case(
        root, 'no-plan', {'a2': 'accepted', 'b2': 'accepted', 'a1': 'declined'}
    )['cold'] == []

    path = root / 'resubmit'
    db = connect(path)
    prepare(db)
    install(db)
    first = issue(db, 'all-tickets')
    before = read(db)
    second = issue(db, 'all-tickets')
    after = read(db)
    db.close()
    reopened = connect(path)
    cold = read(reopened)
    reopened.close()
    checks['resubmit-returns-original'] = (
        first['status'] == second['status'] == 'issued'
        and first['trial'] == second['trial'] == before == after == cold
        and len(cold) == len(DEFAULT_CASE.tickets)
    )
    return checks


if __name__ == '__main__':
    with TemporaryDirectory() as folder:
        checks = self_check(folder)
    assert all(checks.values()), checks
    print(json.dumps({'audit': audit(), 'checks': checks}, sort_keys=True))
