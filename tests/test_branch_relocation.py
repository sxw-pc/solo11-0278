from unittest import TestCase

from tools.branch_relocation import audit


class BranchRelocationTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = audit()

    def test_real_cold_heads_and_atomic_rejection(self):
        audit()

    def test_both_contracts_cold_read_the_real_paths(self):
        inspector, handoff = self.report['inspector'], self.report['handoff']
        self.assertEqual(inspector['walks']['a'], [[0, 31], [4, 48], [6, 62]])
        self.assertEqual(inspector['walks']['b'], [[1, 5]])
        self.assertEqual(handoff['entries'], {'a': 6, 'b': 0, 'c': 1})
        self.assertEqual(handoff['walks']['a'], [[6, 31], [7, 48], [8, 62]])
        self.assertEqual(handoff['walks']['b'], [[0, 5]])

    def test_ordinary_same_case_fails_and_keeps_old_bytes(self):
        self.assertEqual(self.report['ordinary'],
                         {'status': 'short-link-outside-range', 'unchanged': True})

    def test_two_entries_share_one_tail_segment(self):
        shared = self.report['shared_tail']
        self.assertEqual(shared['status'], 'installed')
        self.assertEqual(shared['walks']['p'], [[6, 10], [7, 30], [8, 40]])
        self.assertEqual(shared['walks']['q'], [[9, 20], [8, 40]])
        self.assertEqual(shared['walks']['p'][-1], shared['walks']['q'][-1])

    def test_unsolvable_page_is_not_replaced(self):
        self.assertEqual(self.report['lost_bay'],
                         {'status': 'no-placement', 'unchanged': True})
        self.assertEqual(self.report['pinned_bay'],
                         {'status': 'no-placement', 'unchanged': True})

    def test_terminals_and_reserved_marks_match_the_original(self):
        for key in ('inspector', 'handoff'):
            self.assertEqual(self.report[key]['terminals'], {'a': 62, 'b': 5, 'c': 7})
            self.assertEqual(self.report[key]['reserved_bytes'], [197, 197])
