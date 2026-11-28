import unittest
from tools.journal_handback import audit


class JournalHandbackTests(unittest.TestCase):
    def test_native_promotion_contract_execution_and_cold_read(self):
        self.assertEqual(audit()['dual']['promotion'], 'new_writer_active')
