from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from tools.retained_chain import run


class RetentionTest(unittest.TestCase):
    def test_complete_carrier_retention_and_exact_swappable_chains(self):
        with TemporaryDirectory() as tmp:
            out=run(Path(tmp))
        self.assertEqual(out['ordinary']['status'],'over-quota')
        self.assertEqual(out['ordinary']['cost'],8)
        self.assertEqual(out['swapping']['cost'],7)
        self.assertEqual(out['swapping']['traces']['b']['path'],['a12','c34','c56'])
        self.assertEqual(out['isolated']['traces']['b']['path'],['c12','c34','c56'])
        self.assertEqual(out['swapping']['traces']['b']['words'],'abcdef')
        self.assertEqual(out['changed']['traces']['b']['next'],3)
        self.assertEqual(out['withheld_ack']['c56']['decision'],'ack_denied')
        self.assertEqual(set(out['reopened']),{'swapping','isolated'})
