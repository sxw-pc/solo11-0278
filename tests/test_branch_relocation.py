from unittest import TestCase

from tools.branch_relocation import audit


class BranchRelocationTest(TestCase):
    def test_real_cold_heads_and_atomic_rejection(self):
        audit()
