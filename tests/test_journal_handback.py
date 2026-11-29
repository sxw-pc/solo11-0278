import json
import tempfile
import unittest
from pathlib import Path

from cloudcourt.journal_handback import (
    DEFAULT_CASE, MAX_TICKETS_PER_MACHINE, Ticket, apply, current, install, issue,
    make_case, plan, prepare, read,
)
from cloudcourt.store import connect
from tools.journal_handback import audit, self_check


class JournalHandbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def session(self, name, fenced=True):
        path = self.root / name
        db = connect(path)
        promotion = prepare(db, fenced)
        install(db)
        return path, db, promotion

    def cold(self, path):
        db = connect(path)
        try:
            return read(db)
        finally:
            db.close()

    def test_native_promotion_contract_execution_and_cold_read(self):
        self.assertEqual(audit()['dual']['promotion'], 'new_writer_active')

    def test_same_inputs_bind_distinct_real_receipts(self):
        path_a, db, _ = self.session('dual')
        dual = issue(db, 'all-tickets')
        db.close()
        path_b, db, _ = self.session('bench')
        bench = issue(db, 'bench-first')
        db.close()
        self.assertEqual(self.cold(path_a), [
            ['a1', 'accepted', 3], ['b1', 'accepted', 6],
            ['b2', 'accepted', 4], ['a2', 'accepted', 2]])
        self.assertEqual(self.cold(path_b), [
            ['a1', 'accepted', 3], ['b1', 'accepted', 6],
            ['a2', 'accepted', 4], ['b2', 'declined', 4]])
        self.assertEqual((dual['status'], bench['status']), ('issued', 'issued'))

    def test_acceptance_is_bound_to_the_actual_post_balance(self):
        path, db, _ = self.session('bound')
        result = issue(db, 'all-tickets')
        db.close()
        balances = {ticket: balance for ticket, _, balance in result['trial']}
        self.assertEqual(balances['a2'], 2)
        self.assertEqual(balances['b2'], 4)
        self.assertEqual(result['trial'], self.cold(path))

    def test_conventional_beat_order_reproducibly_declines(self):
        first = audit()['ordinary']
        second = audit()['ordinary']
        self.assertEqual(first, second)
        self.assertEqual(first['status'], 'contract-mismatch')
        self.assertEqual(first['cold'], [])
        self.assertEqual(first['trial'], [
            ['a1', 'accepted', 3], ['b1', 'accepted', 6],
            ['a2', 'accepted', 4], ['b2', 'declined', 4]])

    def test_missing_native_fence_revokes_west_delivery(self):
        path, db, promotion = self.session('unfenced', fenced=False)
        self.assertEqual(promotion['decision'], 'cutover_denied')
        result = issue(db, 'all-tickets')
        db.close()
        self.assertEqual(result, {'status': 'west-not-writer', 'trial': []})
        self.assertEqual(self.cold(path), [])

    def test_fence_event_alone_is_not_authorization(self):
        path, db, _ = self.session('promotion-denied')
        db.execute("UPDATE writer_leases SET status='fenced' WHERE id='lease-2'")
        result = issue(db, 'all-tickets')
        db.close()
        self.assertEqual(result['status'], 'west-not-writer')
        self.assertEqual(self.cold(path), [])

    def test_no_feasible_interleaving_writes_nothing(self):
        path, db, _ = self.session('infeasible')
        result = issue(db, {'a2': 'accepted', 'b2': 'accepted', 'a1': 'declined'})
        db.close()
        self.assertEqual(result, {'status': 'no-feasible-interleaving', 'trial': []})
        self.assertEqual(self.cold(path), [])

    def test_feasible_resubmission_returns_original_without_double_deduction(self):
        path, db, _ = self.session('resubmit')
        first = issue(db, 'all-tickets')
        after_first = read(db)
        second = issue(db, 'all-tickets')
        after_second = read(db)
        db.close()
        self.assertEqual(first['status'], second['status'], 'issued')
        self.assertEqual(first['trial'], second['trial'])
        self.assertEqual(after_first, after_second)
        self.assertEqual(self.cold(path), first['trial'])

    def test_hand_filled_executor_still_available(self):
        path, db, _ = self.session('hand')
        result = apply(db, ('a1', 'b1', 'b2', 'a2'), 'all-tickets')
        db.close()
        self.assertEqual(result['status'], 'issued')
        self.assertEqual(self.cold(path), [
            ['a1', 'accepted', 3], ['b1', 'accepted', 6],
            ['b2', 'accepted', 4], ['a2', 'accepted', 2]])

    def test_hand_filled_rejects_inverted_local_order(self):
        path, db, _ = self.session('inverted')
        result = apply(db, ('a2', 'a1', 'b1', 'b2'), 'all-tickets')
        db.close()
        self.assertEqual(result['status'], 'invalid-local-order')
        self.assertEqual(self.cold(path), [])

    def test_each_ticket_executes_exactly_once(self):
        path, db, _ = self.session('once')
        result = issue(db, 'all-tickets')
        db.close()
        names = [ticket for ticket, _, _ in result['trial']]
        self.assertEqual(sorted(names), sorted(DEFAULT_CASE.tickets))
        self.assertEqual(len(names), len(set(names)))

    def test_plan_is_a_legal_interleaving_in_beat_order_when_possible(self):
        self.assertEqual(plan('bench-first'), ('a1', 'b1', 'a2', 'b2'))
        self.assertEqual(plan('all-tickets'), ('a1', 'b1', 'b2', 'a2'))
        self.assertIsNone(plan({'a1': 'declined'}))

    def test_case_supports_eight_tickets_per_machine(self):
        tickets = {}
        queues = []
        for machine in ('A', 'B'):
            queue = []
            for index in range(MAX_TICKETS_PER_MACHINE):
                name = f'{machine.lower()}{index}'
                op = 'add' if index % 2 == 0 else 'take'
                tickets[name] = Ticket(name, machine, op, 1, 1)
                queue.append(name)
            queues.append(tuple(queue))
        case = make_case(tickets, queues)
        self.assertEqual(sum(1 for t in case.tickets.values() if t.machine == 'A'),
                         MAX_TICKETS_PER_MACHINE)
        order = plan({'a0': 'accepted', 'b0': 'accepted'}, case)
        self.assertIsNotNone(order)
        self.assertEqual(sorted(order), sorted(tickets))

    def test_more_than_eight_tickets_per_machine_is_rejected(self):
        tickets = {f'a{index}': Ticket(f'a{index}', 'A', 'add', 1, 0)
                   for index in range(MAX_TICKETS_PER_MACHINE + 1)}
        with self.assertRaises(ValueError):
            make_case(tickets, (tuple(tickets),))

    def test_self_check_acceptance_criteria(self):
        with tempfile.TemporaryDirectory() as folder:
            checks = self_check(folder)
        self.assertTrue(all(checks.values()), checks)


if __name__ == '__main__':
    unittest.main()
