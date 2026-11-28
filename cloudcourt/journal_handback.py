"""Synthetic post-promotion execution of a caller-supplied journal schedule."""
from pathlib import Path
import json

from . import authority, failover, replica
from .store import one, tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
SIGNALS = {
    'a1': ('A', 'add', 2, 0), 'a2': ('A', 'take', 2, 4),
    'b1': ('B', 'double', 0, 0), 'b2': ('B', 'take', 2, 6),
}
QUEUES = (('a1', 'a2'), ('b1', 'b2'))
TIMESTAMP_ORDER = ('a1', 'b1', 'a2', 'b2')
REQUIREMENTS = {
    'all-tickets': {'a2': 'accepted', 'b2': 'accepted'},
    'bench-first': {'a2': 'accepted', 'b2': 'declined'},
}


class Hold(Exception):
    pass


def prepare(db, fenced=True):
    for name, module in (('authority', authority), ('replica', replica), ('failover', failover)):
        for event in json.loads((FIXTURES / f'{name}-normal.json').read_text(encoding='utf-8')):
            assert not module.run(db, event)['decision'].endswith('denied')
    if fenced:
        assert authority.run(db, {'op': 'fence', 'event_id': 'fence', 'lease': 'lease-1',
                                  'writer': 'east', 'receipt': 'synthetic-stop'})['decision'] == 'writer_fenced'
    return failover.run(db, {'op': 'promote', 'event_id': 'promote', 'plan': 'plan-1',
                             'at': 21, 'expires': 100, 'epoch_id': 'epoch-2', 'lease_id': 'lease-2'})


def install(db):
    db.execute('CREATE TABLE handback_results (ticket TEXT PRIMARY KEY, verdict TEXT, balance INTEGER)')


def read(db):
    return [list(row) for row in db.execute('SELECT ticket,verdict,balance FROM handback_results ORDER BY rowid')]


def apply(db, order, contract):
    trial = []
    try:
        with tx(db):
            volume = one(db, 'SELECT current_epoch,writer FROM volumes WHERE id=?', ('volume-a',))
            if volume != {'current_epoch': 2, 'writer': 'west'}:
                raise Hold('west-not-writer')
            if sorted(order) != sorted(SIGNALS) or any(order.index(head) > order.index(tail) for head, tail in QUEUES):
                raise Hold('invalid-local-order')
            balance = 1
            for ticket in order:
                _, op, amount, floor = SIGNALS[ticket]
                verdict = 'accepted'
                if op == 'add':
                    balance += amount
                elif op == 'double':
                    balance *= 2
                elif balance >= floor:
                    balance -= amount
                else:
                    verdict = 'declined'
                db.execute('INSERT INTO handback_results VALUES(?,?,?)', (ticket, verdict, balance))
            trial = read(db)
            verdicts = {ticket: verdict for ticket, verdict, _ in trial}
            if any(verdicts[ticket] != wanted for ticket, wanted in REQUIREMENTS[contract].items()):
                raise Hold('contract-mismatch')
    except Hold as exc:
        return {'status': str(exc), 'trial': trial}
    return {'status': 'issued', 'trial': trial}


def current(db, contract):
    return apply(db, TIMESTAMP_ORDER, contract)
