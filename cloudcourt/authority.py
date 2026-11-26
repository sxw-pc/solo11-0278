from .store import act,one

SCHEMA='''
CREATE TABLE IF NOT EXISTS volumes(id TEXT PRIMARY KEY,tenant TEXT,uid TEXT,rpo INTEGER,current_epoch INTEGER,writer TEXT,status TEXT);
CREATE TABLE IF NOT EXISTS write_epochs(id TEXT PRIMARY KEY,volume TEXT,epoch INTEGER,writer TEXT,start INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS writer_leases(id TEXT PRIMARY KEY,epoch_id TEXT,writer TEXT,expires INTEGER,status TEXT,fence_receipt TEXT);
'''
def run(db,x):return act(db,'authority',x,handle)
def handle(db,x):
    op=x['op']
    if op=='volume':
        if x['rpo']<0:return {'decision':'volume_denied'}
        db.execute('INSERT INTO volumes VALUES(?,?,?,?,?,?,?)',(x['id'],x['tenant'],x['uid'],x['rpo'],0,None,'active'))
        return {'decision':'volume_registered'}
    if op=='grant':
        v=one(db,'SELECT * FROM volumes WHERE id=?',(x['volume'],))
        if not v or v['status']!='active' or x['epoch']!=v['current_epoch']+1 or x['expires']<=x['at'] or v['current_epoch'] and not one(db,"SELECT 1 FROM writer_leases l JOIN write_epochs e ON e.id=l.epoch_id WHERE e.volume=? AND e.epoch=? AND l.status='fenced'",(x['volume'],v['current_epoch'])):
            return {'decision':'write_grant_denied'}
        db.execute('INSERT INTO write_epochs VALUES(?,?,?,?,?,?)',(x['id'],x['volume'],x['epoch'],x['writer'],x['at'],'active'))
        db.execute('INSERT INTO writer_leases VALUES(?,?,?,?,?,?)',(x['lease'],x['id'],x['writer'],x['expires'],'active',None))
        db.execute('UPDATE volumes SET current_epoch=?,writer=? WHERE id=?',(x['epoch'],x['writer'],x['volume']))
        return {'decision':'writer_granted','epoch':x['epoch']}
    if op=='renew':
        l=one(db,'SELECT * FROM writer_leases WHERE id=?',(x['lease'],));e=one(db,'SELECT * FROM write_epochs WHERE id=?',(l['epoch_id'],)) if l else None
        v=one(db,'SELECT * FROM volumes WHERE id=?',(e['volume'],)) if e else None
        if not l or l['status']!='active' or not v or v['current_epoch']!=e['epoch'] or v['writer']!=l['writer'] or x['expires']<=l['expires'] or x['at']>=l['expires']:
            return {'decision':'renew_denied'}
        db.execute('UPDATE writer_leases SET expires=? WHERE id=?',(x['expires'],x['lease']))
        return {'decision':'writer_renewed'}
    if op=='fence':
        l=one(db,'SELECT * FROM writer_leases WHERE id=?',(x['lease'],));e=one(db,'SELECT * FROM write_epochs WHERE id=?',(l['epoch_id'],)) if l else None
        if not l or l['status']!='active' or not e or not x.get('receipt') or x['writer']!=l['writer']:
            return {'decision':'fence_denied'}
        db.execute("UPDATE writer_leases SET status='fenced',fence_receipt=? WHERE id=?",(x['receipt'],x['lease']))
        db.execute("UPDATE write_epochs SET status='fenced' WHERE id=?",(e['id'],))
        return {'decision':'writer_fenced'}
    return {'decision':'unknown_operation'}
