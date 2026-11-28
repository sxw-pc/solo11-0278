from unittest import TestCase

from tools.receipt_rotor import audit, pages


class RotorTest(TestCase):
    def test_complete_order_before_publish(self):
        runs = audit()
        self.assertEqual(pages(runs['mirror']), 'ADBEC')
        self.assertEqual(pages(runs['custody']), 'EBDAC')
        self.assertEqual(runs['ordinary_publish'], 'receiver-order-denied')
        self.assertEqual(runs['move_A'], 'DBAEC')
