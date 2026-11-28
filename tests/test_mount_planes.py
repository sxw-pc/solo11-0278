from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from tools.mount_planes import probe


class MountPlanesTest(unittest.TestCase):
    def test_shared_read_is_not_an_independent_write_mount(self):
        with TemporaryDirectory() as tmp:
            out=probe(Path(tmp))
        self.assertEqual(out['read']['reads'],{'A':[7,9],'B':[7,11]})
        self.assertEqual(out['read']['writes'],['read-only','read-only'])
        self.assertEqual(out['write']['reads'],{'A':[31,32],'B':[41,42]})
        self.assertEqual(out['ordinary']['install']['read_after_probe']['A'],[41,32])
        self.assertEqual(out['keep_a']['install']['status'],'layout-read-mismatch')
        self.assertFalse(out['ordinary']['planes'])
        self.assertEqual(out['unconfirmed']['install']['status'],'source-unsealed')
