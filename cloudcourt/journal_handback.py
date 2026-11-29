"""Synthetic post-promotion replay of two offline inventory journals.

Two inventory machines recorded relative inventory tickets while the volume was
unreachable.  Each machine's own issue order is authoritative; the beat numbers
printed on the tickets come from different table clocks, so the merged beat
order is only a *conventional* ordering hint.  After the native cutover hands
the second writing epoch to the west replica the archivist replays every ticket
exactly once, checking the live inventory before it really deducts stock, and
records either a real acceptance or a real rejection for the ticket.

A replay is delivered as one fulfilment batch: when the agreed acceptances and
rejections are not all present, every write of the batch is rolled back.
"""
from dataclasses import dataclass
from pathlib import Path
import json

from . import authority, failover, replica
from .store import one, tx

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures'
OPERATIONS = frozenset(('add', 'double', 'take'))
MAX_TICKETS_PER_MACHINE = 8

# ticket -> (machine, operation, amount, floor)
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
    """Raised inside a replay transaction to force a full rollback."""


@dataclass(frozen=True)
class Ticket:
    """One authenticated relative inventory ticket."""

    name: str
    machine: str
    op: str
    amount: int = 0
    floor: int = 0


@dataclass(frozen=True)
class Case:
    """Two-machine journal plus the conventional merged beat order."""

    tickets: dict
    queues: tuple
    beats: tuple
    initial: int = 1
    volume: str = 'volume-a'


def make_case(tickets, queues, beats=None, initial=1, volume='volume-a'):
    """Build a validated case from up to eight tickets per machine.

    ``tickets`` maps a ticket name to either a :class:`Ticket` or a
    ``(machine, op, amount, floor)`` tuple.  ``queues`` holds the trustworthy
    per-machine issue order.  ``beats`` is the cross-machine ordering hint and
    defaults to ticket declaration order.
    """
    normalized = {}
    for name, spec in tickets.items():
        if isinstance(spec, Ticket):
            if spec.name != name:
                raise ValueError(f'ticket name mismatch: {name}')
            normalized[name] = spec
        else:
            machine, op, amount, floor = spec
            normalized[name] = Ticket(name, machine, op, amount, floor)

    queues = tuple(tuple(queue) for queue in queues)
    flat = [ticket for queue in queues for ticket in queue]
    if len(flat) != len(set(flat)) or set(flat) != set(normalized):
        raise ValueError('queues must partition the ticket set exactly once')

    beats = tuple(normalized) if beats is None else tuple(beats)
    if sorted(beats) != sorted(normalized):
        raise ValueError('beat order must permute the ticket set exactly once')

    for count in (sum(1 for ticket in normalized.values() if ticket.machine == machine)
                  for machine in {ticket.machine for ticket in normalized.values()}):
        if count > MAX_TICKETS_PER_MACHINE:
            raise ValueError(f'at most {MAX_TICKETS_PER_MACHINE} tickets per machine')

    for ticket in normalized.values():
        if ticket.op not in OPERATIONS:
            raise ValueError(f'unknown ticket operation: {ticket.op}')
        if ticket.amount < 0 or ticket.floor < 0:
            raise ValueError('ticket quantities must be non-negative')
    return Case(normalized, queues, beats, initial, volume)


DEFAULT_CASE = make_case(
    {name: Ticket(name, *signal) for name, signal in SIGNALS.items()},
    QUEUES, TIMESTAMP_ORDER,
)


def settle(balance, ticket):
    """Apply one ticket, returning the post-operation balance and verdict.

    The verdict and the post-operation balance are produced together, so an
    acceptance is always bound to the balance that was actually on the board
    when the stock moved; a rejection never moves stock.
    """
    if ticket.op == 'add':
        return balance + ticket.amount, 'accepted'
    if ticket.op == 'double':
        return balance * 2, 'accepted'
    if balance >= ticket.floor:
        return balance - ticket.amount, 'accepted'
    return balance, 'declined'


def requirements(contract):
    if isinstance(contract, str):
        if contract not in REQUIREMENTS:
            raise Hold('unknown-contract')
        return dict(REQUIREMENTS[contract])
    return dict(contract)


def contract_key(contract):
    if isinstance(contract, str):
        return contract
    return json.dumps(contract, sort_keys=True, ensure_ascii=False)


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
    db.executescript('''
        CREATE TABLE IF NOT EXISTS handback_results (
            ticket TEXT PRIMARY KEY, verdict TEXT, balance INTEGER);
        CREATE TABLE IF NOT EXISTS handback_batches (
            id INTEGER PRIMARY KEY CHECK(id=1), contract_key TEXT, status TEXT,
            order_json TEXT, trial_json TEXT);
    ''')


def read(db):
    return [list(row) for row in db.execute(
        'SELECT ticket,verdict,balance FROM handback_results ORDER BY rowid')]


def validate(order, case):
    """Return a Hold reason when the order is not an exact legal permutation."""
    if sorted(order) != sorted(case.tickets):
        return 'invalid-ticket-set'
    position = {name: index for index, name in enumerate(order)}
    for queue in case.queues:
        for head, tail in zip(queue, queue[1:]):
            if position[head] > position[tail]:
                return 'invalid-local-order'
    return None


def writer_ready(db, case):
    """The native cutover must have handed epoch 2 to an active west writer."""
    volume = one(db, 'SELECT current_epoch,writer FROM volumes WHERE id=?', (case.volume,))
    if volume != {'current_epoch': 2, 'writer': 'west'}:
        return False
    return one(db, '''SELECT 1 FROM writer_leases l JOIN write_epochs e ON e.id=l.epoch_id
                      WHERE e.volume=? AND e.epoch=2 AND e.writer='west'
                        AND l.writer='west' AND l.status='active' ''', (case.volume,)) is not None


def plan(contract, case=None):
    """Find a replay order satisfying the contract, or return ``None``.

    Search is a depth-first walk over the interleavings of the two trustworthy
    per-machine queues.  Available tickets are tried in conventional beat
    order, which keeps the plan deterministic and makes it prefer the merged
    timestamp ordering whenever that ordering already satisfies the contract.
    """
    case = case or DEFAULT_CASE
    wanted = requirements(contract)
    if any(ticket not in case.tickets for ticket in wanted):
        return None

    rank = {name: index for index, name in enumerate(case.beats)}
    for index, name in enumerate(case.tickets):
        rank.setdefault(name, len(rank) + index)
    progress = [0] * len(case.queues)
    order = []
    verdicts = {}

    def walk(balance):
        if len(order) == len(case.tickets):
            return all(verdicts.get(ticket) == verdict
                       for ticket, verdict in wanted.items())
        choices = sorted(
            (rank[queue[progress[index]]], index)
            for index, queue in enumerate(case.queues)
            if progress[index] < len(queue)
        )
        for _, index in choices:
            ticket = case.tickets[case.queues[index][progress[index]]]
            after, verdict = settle(balance, ticket)
            if ticket.name in wanted and wanted[ticket.name] != verdict:
                continue
            progress[index] += 1
            order.append(ticket.name)
            verdicts[ticket.name] = verdict
            if walk(after):
                return True
            verdicts.pop(ticket.name)
            order.pop()
            progress[index] -= 1
        return False

    return tuple(order) if walk(case.initial) else None


def apply(db, order, contract, case=None):
    """Hand-filled executor: replay exactly ``order`` inside one transaction."""
    case = case or DEFAULT_CASE
    trial = []
    try:
        with tx(db):
            key = contract_key(contract)
            batch = one(db, 'SELECT * FROM handback_batches WHERE id=1')
            if batch:
                if (batch['contract_key'] == key
                        and list(json.loads(batch['order_json'])) == list(order)):
                    return {'status': batch['status'], 'trial': json.loads(batch['trial_json'])}
                raise Hold('fulfillment-conflict')

            if not writer_ready(db, case):
                raise Hold('west-not-writer')
            problem = validate(order, case)
            if problem:
                raise Hold(problem)
            wanted = requirements(contract)
            if any(ticket not in case.tickets for ticket in wanted):
                raise Hold('invalid-contract')

            balance = case.initial
            verdicts = {}
            for name in order:
                ticket = case.tickets[name]
                balance, verdict = settle(balance, ticket)
                verdicts[name] = verdict
                db.execute('INSERT INTO handback_results(ticket,verdict,balance) VALUES(?,?,?)',
                           (name, verdict, balance))
            trial = read(db)
            if any(verdicts[ticket] != verdict for ticket, verdict in wanted.items()):
                raise Hold('contract-mismatch')
            db.execute('INSERT INTO handback_batches(id,contract_key,status,order_json,trial_json) '
                       'VALUES(1,?,?,?,?)',
                       (key, 'issued', json.dumps(list(order)), json.dumps(trial)))
    except Hold as exc:
        return {'status': str(exc), 'trial': trial}
    return {'status': 'issued', 'trial': trial}


def current(db, contract, case=None):
    """Replay the conventional merged beat order through the transaction."""
    case = case or DEFAULT_CASE
    return apply(db, case.beats, contract, case)


def issue(db, contract, case=None):
    """Automatically plan a feasible interleaving and execute it.

    With no feasible interleaving nothing is written, so a cold read sees zero
    tickets.  Resubmitting an already issued order returns the original
    receipts through :func:`apply` instead of moving stock a second time.
    """
    case = case or DEFAULT_CASE
    try:
        order = plan(contract, case)
    except Hold as exc:
        return {'status': str(exc), 'trial': []}
    if order is None:
        return {'status': 'no-feasible-interleaving', 'trial': []}
    return apply(db, order, contract, case)
