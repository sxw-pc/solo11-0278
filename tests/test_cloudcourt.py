import json,tempfile,unittest
from pathlib import Path
import cloudcourt
from cloudcourt.store import connect,one,replay

ROOT=Path(__file__).resolve().parents[1]
class VolumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'state.sqlite';self.db=connect(str(self.path))
    def tearDown(self):self.db.close();self.tmp.cleanup()
    def act(self,sub,x):return cloudcourt.MODULES[sub].run(self.db,x)
    def fixture(self,sub,kind):
        return [self.act(sub,x) for x in json.loads((ROOT/'fixtures'/f'{sub}-{kind}.json').read_text(encoding='utf-8'))]
    def start(self):
        self.fixture('authority','normal');self.fixture('replica','normal');self.fixture('failover','normal')
    def test_module_inside_repository(self):self.assertEqual(Path(cloudcourt.__file__).resolve().parents[1],ROOT)
    def test_writer_fencing_blocks_double_writer(self):
        self.fixture('authority','normal')
        self.assertEqual(self.fixture('authority','failure')[0]['decision'],'write_grant_denied')
        self.assertEqual(one(self.db,"SELECT writer FROM volumes WHERE id='volume-a'")['writer'],'east')
    def test_contiguous_replication_and_ack(self):
        self.fixture('authority','normal');self.assertEqual(self.fixture('replica','normal')[-1]['watermark'],10)
        self.assertEqual(self.fixture('replica','failure')[0]['decision'],'segment_gap_or_overlap')
        self.assertEqual(one(self.db,"SELECT ack_watermark FROM replicas WHERE id='replica-west'")['ack_watermark'],10)
    def test_plan_requires_sufficient_watermark(self):
        self.fixture('authority','normal');self.fixture('replica','normal')
        self.act('failover',{'event_id':'f0','op':'incident','id':'incident-high','volume':'volume-a','source':'east','generation':1,'required_watermark':11})
        self.assertEqual(self.act('failover',{'event_id':'f0p','op':'plan','id':'plan-high','incident':'incident-high','replica':'replica-west','source_lease':'lease-1'})['decision'],'promotion_denied')
    def test_mount_and_fence_both_required_for_cutover(self):
        self.start();self.assertEqual(self.fixture('failover','failure')[0]['decision'],'cutover_denied')
        self.assertEqual(self.act('authority',{'event_id':'a3','op':'fence','lease':'lease-1','writer':'east','receipt':'hardware-fence-1'})['decision'],'writer_fenced')
        self.assertEqual(self.act('failover',{'event_id':'f4','op':'promote','plan':'plan-1','epoch_id':'epoch-2','lease_id':'lease-2','at':23,'expires':100})['decision'],'new_writer_active')
        self.assertEqual(one(self.db,"SELECT writer,current_epoch FROM volumes WHERE id='volume-a'")['writer'],'west')
    def test_missing_mount_remains_blocked_after_fence(self):
        self.fixture('authority','normal');self.fixture('replica','normal')
        self.act('failover',{'event_id':'f1','op':'incident','id':'incident-1','volume':'volume-a','source':'east','generation':1,'required_watermark':8})
        self.act('failover',{'event_id':'f2','op':'plan','id':'plan-1','incident':'incident-1','replica':'replica-west','source_lease':'lease-1'})
        self.act('authority',{'event_id':'a3','op':'fence','lease':'lease-1','writer':'east','receipt':'hardware-fence-1'})
        self.assertEqual(self.act('failover',{'event_id':'f4','op':'promote','plan':'plan-1','epoch_id':'epoch-2','lease_id':'lease-2','at':23,'expires':100})['decision'],'cutover_denied')
        self.assertEqual(self.act('authority',{'event_id':'bypass','op':'grant','id':'bypass-epoch','lease':'bypass-lease','volume':'volume-a','epoch':2,'writer':'west','at':24,'expires':100})['decision'],'write_grant_denied')
    def test_fork_quarantines_replica_and_blocks_promotion(self):
        self.start()
        self.assertEqual(self.act('replica',{'event_id':'fork','op':'segment','id':'segment-fork','replica':'replica-west','epoch':1,'first':1,'last':10,'digest':'different'})['decision'],'replica_fork_quarantined')
        self.assertEqual(self.act('failover',{'event_id':'f4','op':'promote','plan':'plan-1','epoch_id':'epoch-2','lease_id':'lease-2','at':23,'expires':100})['decision'],'cutover_denied')
    def test_old_epoch_ack_cannot_advance_after_cutover(self):
        self.start()
        self.assertEqual(self.act('replica',{'event_id':'r4','op':'segment','id':'segment-pending','replica':'replica-west','epoch':1,'first':11,'last':20,'digest':'digest-pending'})['decision'],'segment_received')
        self.act('authority',{'event_id':'a3','op':'fence','lease':'lease-1','writer':'east','receipt':'hardware-fence-1'})
        self.assertEqual(self.act('failover',{'event_id':'f4','op':'promote','plan':'plan-1','epoch_id':'epoch-2','lease_id':'lease-2','at':23,'expires':100})['decision'],'new_writer_active')
        self.assertEqual(self.act('replica',{'event_id':'late-ack','op':'ack','id':'late-ack','segment':'segment-pending','receipt':'old-epoch-receipt','at':24})['decision'],'ack_denied')
        self.assertEqual(one(self.db,"SELECT ack_watermark FROM replicas WHERE id='replica-west'")['ack_watermark'],10)
    def test_fenced_source_cannot_append_replica_log(self):
        self.fixture('authority','normal');self.fixture('replica','normal')
        self.act('authority',{'event_id':'a3','op':'fence','lease':'lease-1','writer':'east','receipt':'hardware-fence-1'})
        self.assertEqual(self.act('replica',{'event_id':'late-segment','op':'segment','id':'late-segment','replica':'replica-west','epoch':1,'first':11,'last':20,'digest':'late'})['decision'],'segment_denied')
    def test_duplicate_replica_cluster_cannot_claim_second_watermark(self):
        self.fixture('authority','normal');self.fixture('replica','normal')
        self.assertEqual(self.act('replica',{'event_id':'duplicate-replica','op':'register','id':'replica-west-2','volume':'volume-a','cluster':'west'})['decision'],'replica_denied')
    def test_event_replay_and_conflict(self):
        self.start();self.fixture('authority','failure');self.fixture('replica','failure');self.fixture('failover','failure')
        command=json.loads((ROOT/'fixtures'/'authority-normal.json').read_text(encoding='utf-8'))[0]
        self.assertEqual(self.act('authority',command)['decision'],'volume_registered')
        self.assertEqual(self.act('authority',dict(command,rpo=99))['decision'],'event_identity_conflict')
        result=replay(str(self.path));self.assertTrue(result['verified'],result['mismatch']);self.assertEqual(result['decisions'],14)

print('module_file',cloudcourt.__file__)
