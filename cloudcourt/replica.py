from .store import act,one,many

SCHEMA='''
CREATE TABLE IF NOT EXISTS replicas(id TEXT PRIMARY KEY,volume TEXT,cluster TEXT,watermark INTEGER,ack_watermark INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS log_ranges(id TEXT PRIMARY KEY,replica TEXT,epoch INTEGER,first_seq INTEGER,last_seq INTEGER,digest TEXT,status TEXT);
CREATE TABLE IF NOT EXISTS ack_receipts(id TEXT PRIMARY KEY,log_range TEXT,replica TEXT,at INTEGER,status TEXT);
'''
def run(db,x):return act(db,'replica',x,handle)
def handle(db,x):
    op=x['op']
    if op=='register':
        v=one(db,'SELECT * FROM volumes WHERE id=?',(x['volume'],))
        duplicate=one(db,'SELECT 1 FROM replicas WHERE volume=? AND cluster=?',(x['volume'],x['cluster']))
        if not v or v['status']!='active' or duplicate:return {'decision':'replica_denied'}
        db.execute('INSERT INTO replicas VALUES(?,?,?,?,?,?)',(x['id'],x['volume'],x['cluster'],0,0,'active'))
        return {'decision':'replica_registered'}
    if op=='segment':
        r=one(db,'SELECT * FROM replicas WHERE id=?',(x['replica'],));v=one(db,'SELECT * FROM volumes WHERE id=?',(r['volume'],)) if r else None
        active=one(db,"SELECT 1 FROM writer_leases l JOIN write_epochs e ON e.id=l.epoch_id WHERE e.volume=? AND e.epoch=? AND l.status='active'",(r['volume'],x['epoch'])) if r else None
        if not r or r['status']!='active' or not v or not active or x['epoch']!=v['current_epoch'] or x['first']<=0 or x['last']<x['first']:
            return {'decision':'segment_denied'}
        if x['first']!=r['watermark']+1:
            conflict=one(db,'SELECT * FROM log_ranges WHERE replica=? AND first_seq=?',(x['replica'],x['first']))
            if conflict and conflict['digest']!=x['digest']:
                db.execute("UPDATE replicas SET status='quarantined' WHERE id=?",(r['id'],))
                db.execute('INSERT INTO log_ranges VALUES(?,?,?,?,?,?,?)',(x['id'],r['id'],x['epoch'],x['first'],x['last'],x['digest'],'fork'))
                return {'decision':'replica_fork_quarantined'}
            return {'decision':'segment_gap_or_overlap'}
        db.execute('INSERT INTO log_ranges VALUES(?,?,?,?,?,?,?)',(x['id'],r['id'],x['epoch'],x['first'],x['last'],x['digest'],'received'))
        db.execute('UPDATE replicas SET watermark=? WHERE id=?',(x['last'],r['id']))
        return {'decision':'segment_received','watermark':x['last']}
    if op=='ack':
        segment=one(db,'SELECT * FROM log_ranges WHERE id=?',(x['segment'],));r=one(db,'SELECT * FROM replicas WHERE id=?',(segment['replica'],)) if segment else None
        v=one(db,'SELECT * FROM volumes WHERE id=?',(r['volume'],)) if r else None
        if not segment or not r or not v or segment['status']!='received' or r['status']!='active' or segment['epoch']!=v['current_epoch'] or segment['first_seq']!=r['ack_watermark']+1 or not x.get('receipt'):
            return {'decision':'ack_denied'}
        db.execute('INSERT INTO ack_receipts VALUES(?,?,?,?,?)',(x['id'],segment['id'],r['id'],x['at'],'accepted'))
        db.execute("UPDATE log_ranges SET status='acked' WHERE id=?",(segment['id'],))
        db.execute('UPDATE replicas SET ack_watermark=? WHERE id=?',(segment['last_seq'],r['id']))
        return {'decision':'replica_acknowledged','watermark':segment['last_seq']}
    return {'decision':'unknown_operation'}
