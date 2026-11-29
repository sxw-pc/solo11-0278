"""Automatic mount compilation from signed window tables and client contracts."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from cloudcourt.mount_planes import (
    CHANGES, INITIAL, MAX_CANDIDATES, MAX_CLIENTS, MAX_WINDOW, ORIGINAL, PLANES,
    READ_CONTRACT, WRITE_CONTRACT, cold, complement, install_contract, mounted,
    normalize_contract, plan, search, write_view)
from cloudcourt.store import connect
from tools.mount_planes import auto_scenario, probe, provision, restricted


def play(db,contract=None,mode='write',**kwargs):
    return install_contract(db,contract=contract,mode=mode,**kwargs)


class CompilerHarnessTest(unittest.TestCase):
    """The five acceptance points, measured on real mounted cells."""

    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as tmp:
            cls.out=probe(Path(tmp))

    def test_read_contract_mounts_first_qualifying_windows(self):
        out=self.out['compiled_read']
        self.assertEqual(out['install']['status'],'mounted')
        self.assertEqual(out['install']['plan'],{'A':(0,1),'B':(0,4)})
        self.assertEqual(out['reads'],{'A':[7,9],'B':[7,11]})
        self.assertEqual(out['writes'],[])
        self.assertEqual(out['cells'],list(ORIGINAL))
        self.assertEqual([row['can_write'] for row in out['planes']],[0,0])

    def test_write_contract_survives_real_trial_in_both_orders(self):
        out=self.out['compiled_write']
        self.assertEqual(out['install']['status'],'mounted')
        self.assertEqual(out['install']['plan'],{'A':(2,3),'B':(0,4)})
        self.assertEqual(out['writes'],['written','written'])
        self.assertEqual(out['reads'],{'A':[31,32],'B':[41,42]})
        self.assertEqual(out['cells'],[41,9,31,32,42,11])
        self.assertEqual([row['can_write'] for row in out['planes']],[1,1])

    def test_reverse_client_order_keeps_the_same_physical_result(self):
        out=self.out['reverse_write']
        self.assertEqual(out['install']['status'],'mounted')
        self.assertEqual(out['install']['plan'],{'A':(2,3),'B':(0,4)})
        self.assertEqual(out['reads'],{'A':[31,32],'B':[41,42]})
        self.assertEqual(out['cells'],[41,9,31,32,42,11])

    def test_ordinary_first_choice_is_really_refused(self):
        out=self.out['compiled_ordinary']
        self.assertEqual(out['install']['status'],'no-compatible-plan')
        self.assertIsNone(out['install']['plan'])
        self.assertEqual(out['planes'],[])
        self.assertEqual(out['cells'],list(ORIGINAL))
        self.assertEqual(out['reads'],{'A':None,'B':None})
        # The first rejected plan is exactly the naive first-window choice.
        self.assertEqual(out['install']['attempts'][0]['client'],'B')
        self.assertEqual(out['install']['attempts'][0]['window'],[0,4])

    def test_keep_a_rearrangement_leaves_no_half_mount(self):
        out=self.out['compiled_keep_a']
        self.assertEqual(out['install']['status'],'no-compatible-plan')
        self.assertEqual(out['planes'],[])
        self.assertEqual(out['cells'],list(ORIGINAL))
        self.assertEqual(out['reads'],{'A':None,'B':None})

    def test_unsolvable_contract_changes_nothing_and_reopens_clean(self):
        out=self.out['unsolvable']
        self.assertEqual(out['install']['status'],'no-compatible-plan')
        self.assertEqual(out['planes'],[])
        self.assertEqual(out['cells'],list(ORIGINAL))
        self.assertFalse([row for row in out['planes']])

    def test_unconfirmed_source_segment_mounts_nothing(self):
        out=self.out['unconfirmed_compiled']
        self.assertEqual(out['install']['status'],'source-unsealed')
        self.assertEqual(out['planes'],[])
        self.assertEqual(out['writes'],[])
        self.assertEqual(out['cells'],list(ORIGINAL))

    def test_legacy_hand_entries_keep_their_decisions(self):
        self.assertEqual(self.out['read']['reads'],{'A':[7,9],'B':[7,11]})
        self.assertEqual(self.out['read']['writes'],['read-only','read-only'])
        self.assertEqual(self.out['write']['reads'],{'A':[31,32],'B':[41,42]})
        self.assertEqual(self.out['ordinary']['install']['status'],'cross-write-alias')
        self.assertEqual(self.out['ordinary']['install']['read_after_probe']['A'],[41,32])
        self.assertEqual(self.out['keep_a']['install']['status'],'layout-read-mismatch')
        self.assertEqual(self.out['unconfirmed']['install']['status'],'source-unsealed')


class RequestIdentityTest(unittest.TestCase):
    def test_repeated_request_keeps_identity_and_conflicts_are_refused(self):
        with TemporaryDirectory() as tmp:
            out=probe(Path(tmp))['reopen']
        plan={'A':(2,3),'B':(0,4)}
        self.assertEqual(out['install']['status'],'mounted')
        self.assertEqual(out['install']['plan'],plan)
        self.assertEqual(out['repeat']['status'],'mounted')
        self.assertEqual(out['repeat']['plan'],plan)
        self.assertEqual(out['conflict']['status'],'event_identity_conflict')
        self.assertEqual(out['cold_repeat']['status'],'mounted')
        self.assertEqual(out['cold_repeat']['plan'],plan)
        self.assertEqual(out['cold']['reads'],{'A':[31,32],'B':[41,42]})
        self.assertEqual(out['cold']['cells'],[41,9,31,32,42,11])

    def test_same_request_after_real_writes_is_idempotent(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'idem.sqlite'
            with closing(connect(path)) as db:
                provision(db,True)
                first=play(db,WRITE_CONTRACT,request='r1')
                for name in first['plan']:
                    write_view(db,name,CHANGES[name])
                repeat=play(db,WRITE_CONTRACT,request='r1')
                self.assertEqual(first,repeat)
                self.assertEqual(cold(db)['reads'],{'A':[31,32],'B':[41,42]})
            with closing(connect(path)) as db:
                self.assertEqual(play(db,WRITE_CONTRACT,request='r1'),first)

    def test_same_request_with_different_contract_is_refused(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'conflict.sqlite'
            with closing(connect(path)) as db:
                provision(db,True)
                self.assertEqual(play(db,WRITE_CONTRACT,request='shared')['status'],'mounted')
                conflict=play(db,READ_CONTRACT,mode='read',request='shared')
                self.assertEqual(conflict['status'],'event_identity_conflict')


class PlanUnitTest(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory()
        self.path=Path(self.tmp.name)/'unit.sqlite'
        self.db=connect(self.path)
        provision(self.db,True)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def reset(self):
        for name in ('mount_planes','mount_requests'):
            self.db.execute(f'DELETE FROM {name}')
        self.db.executemany('UPDATE cells SET word=? WHERE slot=?',zip(ORIGINAL,range(6)))

    def test_dry_run_search_leaves_no_rows_or_trial_words(self):
        found,attempts=search(self.db,WRITE_CONTRACT,'write')
        self.assertEqual(found,{'A':(2,3),'B':(0,4)})
        self.assertTrue(attempts)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM mount_planes').fetchone()[0],0)
        self.assertEqual([row[0] for row in self.db.execute('SELECT word FROM cells ORDER BY slot')],
                         list(ORIGINAL))

    def test_plan_alias_is_the_same_first_complete_plan(self):
        self.assertEqual(plan(self.db,WRITE_CONTRACT,'write'),{'A':(2,3),'B':(0,4)})
        self.assertEqual(plan(self.db,READ_CONTRACT,'read'),{'A':(0,1),'B':(0,4)})

    def test_complement_reports_attempts_without_mounting(self):
        report=complement(self.db,WRITE_CONTRACT,'write')
        self.assertEqual(report['status'],'mounted')
        self.assertEqual(report['plan'],{'A':(2,3),'B':(0,4)})
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM mount_planes').fetchone()[0],0)

    def test_windows_are_whole_and_never_recombined(self):
        # [0, 2] is not a hardware window -- the addresses belong to two
        # different authorized windows and must not be joined into a new one.
        invented={name:dict(spec,windows=((0,2),)) for name,spec in WRITE_CONTRACT.items()}
        self.assertIsNone(plan(self.db,invented,'write'))
        self.reset()
        # [0, 5] would happen to read 7/11 on this disk, but it is still not an
        # authorized window; authorization is the whole window, not the read.
        joined={name:dict(spec,windows=((0,5),)) for name,spec in WRITE_CONTRACT.items()}
        self.assertIsNone(plan(self.db,joined,'write'))
        self.reset()
        # Splitting a window into its single cells is likewise not allowed as a
        # way to synthesize a plan: the read check still has to pass on a whole
        # authorized window, and two one-cell windows writing different words
        # to slot 0 cannot both hold their words.
        split={name:dict(spec,windows=tuple((window[0],) for window in spec['windows']),
                         read=(7,),write=(CHANGES[name][0],),write_full=CHANGES[name])
               for name,spec in WRITE_CONTRACT.items()}
        self.assertIsNone(plan(self.db,split,'write'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM mount_planes').fetchone()[0],0)

    def test_a_recombined_window_is_never_used_even_when_it_would_read(self):
        # [0, 9] is not a hardware window: slot 9 is not even a real cell.
        invented={'A':{'windows':((0,9),),'read':(7,7),'write':(31,32)},
                  'B':{'windows':((0,4),),'read':(7,11),'write':(41,42)}}
        self.assertIsNone(plan(self.db,invented,'write'))

    def test_interface_limits_are_enforced(self):
        too_many={f'C{index}':{'windows':((0,1),),'read':(7,9)} for index in range(MAX_CLIENTS+1)}
        with self.assertRaises(ValueError): normalize_contract(too_many)
        many_candidates={'A':{'windows':((0,1),)*MAX_CANDIDATES+((2,3),),'read':(7,9)}}
        with self.assertRaises(ValueError): normalize_contract(many_candidates)
        wide={'A':{'windows':(tuple(range(MAX_WINDOW+1)),),'read':tuple(range(MAX_WINDOW+1))}}
        with self.assertRaises(ValueError): normalize_contract(wide)

    def test_six_clients_at_the_limit_are_supported(self):
        contract={}
        for index in range(MAX_CLIENTS):
            if index==0:
                contract['A']={'windows':((2,3),(0,1)),'read':(7,9),'write':(31,32)}
            else:
                contract[f'C{index}']={'windows':((1,5),),'read':(9,11)}
        found=plan(self.db,contract,'read')
        self.assertEqual(len(found),MAX_CLIENTS)
        self.assertEqual(found['A'],(2,3))
        self.assertEqual(found['C5'],(1,5))

    def test_signed_window_table_and_contract_spellings_agree(self):
        window_table={'w1':[0,1],'w2':[2,3],'w3':[0,4],'w4':[1,5]}
        by_name={'A':{'windows':['w1','w2'],'read':[7,9]},'B':{'windows':['w3','w4'],'read':[7,11]}}
        self.assertEqual(normalize_contract(window_table,by_name)[0],
                         normalize_contract(READ_CONTRACT)[0])
        records=[{'id':'w1','client':'A','slots':[0,1]},{'id':'w2','client':'A','slots':[2,3]},
                 {'id':'w3','client':'B','slots':[0,4]},{'id':'w4','client':'B','slots':[1,5]}]
        self.assertEqual(normalize_contract(records,by_name)[0],
                         normalize_contract(READ_CONTRACT)[0])

    def test_read_contract_cannot_write(self):
        result=play(self.db,READ_CONTRACT,mode='read',request='ro')
        self.assertEqual(result['status'],'mounted')
        self.assertEqual([write_view(self.db,name,CHANGES[name]) for name in result['plan']],
                         ['read-only','read-only'])
        self.assertEqual(cold(self.db)['cells'],list(ORIGINAL))

    def test_replacing_a_candidate_with_a_bad_read_fails_the_whole_contract(self):
        broken={name:dict(spec,windows=((0,1),)) if name=='A' else spec
                for name,spec in WRITE_CONTRACT.items()}
        broken['A']=dict(broken['A'],read=(7,90))
        self.assertIsNone(plan(self.db,broken,'write'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM mount_planes').fetchone()[0],0)

    def test_write_contract_rejects_a_window_that_cannot_hold_its_words(self):
        # A write value tuple longer than the window is not a legal contract.
        bad={'A':{'windows':((0,1),),'read':(7,9),'write':(31,32,33)}}
        with self.assertRaises(ValueError): normalize_contract(bad,mode='write')


class ColdOpenTest(unittest.TestCase):
    def test_failed_probe_leaves_no_trial_word_after_reopen(self):
        with TemporaryDirectory() as tmp:
            out=auto_scenario(Path(tmp),'cold-fail','write',
                              restricted(WRITE_CONTRACT,{'A':((0,1),),'B':((0,4),)}),
                              request='cold-fail')
        self.assertEqual(out['install']['status'],'no-compatible-plan')
        self.assertEqual(out['cells'],list(ORIGINAL))
        self.assertEqual(out['planes'],[])
        self.assertEqual(out['reads'],{'A':None,'B':None})

    def test_compiled_write_is_visible_after_cold_reopen(self):
        with TemporaryDirectory() as tmp:
            out=auto_scenario(Path(tmp),'cold-write','write',WRITE_CONTRACT,request='cold-write')
        self.assertEqual(out['install']['status'],'mounted')
        self.assertEqual(out['reads'],{'A':[31,32],'B':[41,42]})
        self.assertEqual(out['cells'],[41,9,31,32,42,11])
        self.assertTrue(all(row['can_write']==1 for row in out['planes']))


if __name__=='__main__':
    unittest.main()
