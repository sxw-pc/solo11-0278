from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import unittest

from cloudcourt.__main__ import main
from cloudcourt.store import connect
from tools.recovery_reader import run
from tools.retained_chain import prep

ROOT=Path(__file__).resolve().parents[1]


def cli(*argv):
    out=StringIO()
    with redirect_stdout(out):
        main(list(argv))
    return json.loads(out.getvalue())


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

    def test_compiled_orders_meet_the_five_acceptances(self):
        with TemporaryDirectory() as tmp:
            out=run(Path(tmp))
        fast,locked=out['fast'],out['locked']
        # 1. the fast order seals in three ticks by actually crossing carriers
        self.assertEqual(fast['status'],'sealed')
        self.assertEqual(fast['path'],['a12','c34','c56'])
        self.assertEqual([r['carrier'] for r in fast['trace']],['a','c','c'])
        self.assertEqual([r['tick'] for r in fast['trace']],[1,2,3])
        # 2. the locked order seals in four ticks while staying on one carrier
        self.assertEqual(locked['status'],'sealed')
        self.assertEqual(locked['path'],['c12','c34','c56'])
        self.assertEqual({r['carrier'] for r in locked['trace']},{'c'})
        self.assertEqual(locked['trace'][-1]['tick'],4)
        # 3. both whole single-carrier orders are refused on the real remaining sequence
        self.assertEqual(out['ordinary']['status'],'no-order')
        self.assertEqual(out['ordinary']['read']['a']['status'],'reader-deadline')
        self.assertEqual(out['ordinary']['read']['a']['next'],3)
        self.assertEqual(out['ordinary']['read']['c']['status'],'reader-deadline')
        self.assertEqual(out['ordinary']['read']['c']['next'],5)
        # 4. with c34 confirmation withheld the old fast path blocks at 3 and nothing is issued
        self.assertEqual(out['withheld']['c34']['decision'],'ack_denied')
        self.assertEqual(out['withheld']['c56']['decision'],'ack_denied')
        self.assertEqual(out['changed']['status'],'range-unavailable')
        self.assertEqual(out['changed']['next'],3)
        self.assertEqual(out['reissue']['status'],'no-order')
        self.assertEqual(out['withheld_issued'],0)
        # 5. replay from an empty database aligns with the native state readback
        self.assertTrue(out['replay']['verified'],out['replay']['mismatch'])
        self.assertEqual(out['replay']['decisions'],23)
        self.assertEqual(out['cold'],{'fast':fast,'locked':locked})

    def test_compile_cold_and_replay_cli(self):
        with TemporaryDirectory() as tmp:
            db=str(Path(tmp)/'bench.sqlite')
            with closing(connect(db)) as seeded:
                prep(seeded)
            fast=cli('compile','--db',db,'--label','fast','--limit','3','--unavailable','b')
            self.assertEqual(fast['status'],'sealed')
            self.assertEqual(fast['path'],['a12','c34','c56'])
            self.assertEqual(fast['tick'],3)
            locked=cli('compile','--db',db,'--label','locked','--limit','4','--fixed','--unavailable','b')
            self.assertEqual(locked['status'],'sealed')
            self.assertEqual(locked['path'],['c12','c34','c56'])
            tight=cli('compile','--db',db,'--label','tight','--limit','2','--unavailable','b')
            self.assertEqual(tight['status'],'no-order')
            cold=cli('cold','--db',db)
            self.assertEqual(cold,{'fast':fast,'locked':locked})
            one=cli('cold','--db',db,'--label','fast')
            self.assertEqual(one,fast)
            replay=cli('replay','--db',db)
            self.assertTrue(replay['verified'],replay['mismatch'])

    def test_demo_fixture_flow_replays(self):
        cwd=os.getcwd()
        os.chdir(ROOT)
        try:
            with TemporaryDirectory() as tmp:
                db=str(Path(tmp)/'demo.sqlite')
                demo=cli('demo','--db',db)
                replay=cli('replay','--db',db)
        finally:
            os.chdir(cwd)
        by_fixture={entry['fixture']:entry['results'] for entry in demo}
        self.assertEqual(by_fixture['fixtures/recovery-normal.json'][0]['status'],'no-order')
        self.assertEqual([r['status'] for r in by_fixture['fixtures/recovery-failure.json']],
                         ['compile_denied','compile_denied','compile_denied','unknown-order'])
        self.assertTrue(replay['verified'],replay['mismatch'])
