from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.recovery_reader import run


class RecoveryReaderTest(unittest.TestCase):
    def test_only_change_at_a_whole_confirmed_segment(self):
        with TemporaryDirectory() as tmp:
            out=run(Path(tmp))
        self.assertEqual(out['fast']['tick'],3)
        self.assertEqual(out['locked']['tick'],4)
        self.assertEqual(out['fast']['text'],out['locked']['text'])
        self.assertEqual(out['ordinary']['read']['a']['finish_tick'],5)
        self.assertEqual(out['ordinary']['read']['c']['finish_tick'],4)
        self.assertEqual(out['wrong_reader']['status'],'locked-to-carrier')
        self.assertEqual(out['changed']['next'],3)
        self.assertEqual(out['cold'],{'fast':out['fast'],'locked':out['locked']})
