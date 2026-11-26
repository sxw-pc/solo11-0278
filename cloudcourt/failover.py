from .store import act,one

SCHEMA='''
CREATE TABLE IF NOT EXISTS incident_cases(id TEXT PRIMARY KEY,volume TEXT,source TEXT,generation INTEGER,required_watermark INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS promotion_plans(id TEXT PRIMARY KEY,incident TEXT,replica TEXT,source_lease TEXT,required_watermark INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS cutover_receipts(id TEXT PRIMARY KEY,plan TEXT,kind TEXT,cluster TEXT,at INTEGER,status TEXT);
'''
def run(db,x):return act(db,'failover',x,handle)
def handle(db,x):
    op=x['op']
    if op=='incident':
        v=one(db,'SELECT * FROM volumes WHERE id=?',(x['volume'],))
        if not v or v['current_epoch']!=x['generation'] or v['writer']!=x['source'] or x['required_watermark']<0:
            return {'decision':'incident_denied'}
        db.execute('INSERT INTO incident_cases VALUES(?,?,?,?,?,?)',(x['id'],x['volume'],x['source'],x['generation'],x['required_watermark'],'open'))
        return {'decision':'incident_opened'}
    if op=='plan':
        inc=one(db,'SELECT * FROM incident_cases WHERE id=?',(x['incident'],));r=one(db,'SELECT * FROM replicas WHERE id=?',(x['replica'],))
        lease=one(db,'SELECT * FROM writer_leases WHERE id=?',(x['source_lease'],));epoch=one(db,'SELECT * FROM write_epochs WHERE id=?',(lease['epoch_id'],)) if lease else None
        if not inc or inc['status']!='open' or not r or r['volume']!=inc['volume'] or r['cluster']==inc['source'] or r['status']!='active' or r['ack_watermark']<inc['required_watermark'] or not epoch or epoch['volume']!=inc['volume'] or epoch['epoch']!=inc['generation'] or lease['writer']!=inc['source']:
            return {'decision':'promotion_denied'}
        db.execute('INSERT INTO promotion_plans VALUES(?,?,?,?,?,?)',(x['id'],inc['id'],r['id'],lease['id'],inc['required_watermark'],'planned'))
        return {'decision':'promotion_planned','watermark':r['ack_watermark']}
    if op=='receipt':
        p=one(db,'SELECT * FROM promotion_plans WHERE id=?',(x['plan'],))
        r=one(db,'SELECT * FROM replicas WHERE id=?',(p['replica'],)) if p else None
        if not p or p['status']!='planned' or not r or x['kind']!='target_mounted' or x['cluster']!=r['cluster']:
            return {'decision':'receipt_denied'}
        db.execute('INSERT INTO cutover_receipts VALUES(?,?,?,?,?,?)',(x['id'],p['id'],x['kind'],x['cluster'],x['at'],'accepted'))
        return {'decision':'mount_confirmed'}
    if op=='promote':
        p=one(db,'SELECT * FROM promotion_plans WHERE id=?',(x['plan'],));inc=one(db,'SELECT * FROM incident_cases WHERE id=?',(p['incident'],)) if p else None
        r=one(db,'SELECT * FROM replicas WHERE id=?',(p['replica'],)) if p else None
        lease=one(db,'SELECT * FROM writer_leases WHERE id=?',(p['source_lease'],)) if p else None
        mount=one(db,"SELECT 1 FROM cutover_receipts WHERE plan=? AND kind='target_mounted' AND status='accepted'",(x['plan'],))
        v=one(db,'SELECT * FROM volumes WHERE id=?',(inc['volume'],)) if inc else None
        if not p or p['status']!='planned' or not inc or not r or r['status']!='active' or r['ack_watermark']<p['required_watermark'] or not lease or lease['status']!='fenced' or not mount or not v or v['current_epoch']!=inc['generation'] or x['expires']<=x['at']:
            return {'decision':'cutover_denied'}
        new_epoch=v['current_epoch']+1
        db.execute('INSERT INTO write_epochs VALUES(?,?,?,?,?,?)',(x['epoch_id'],v['id'],new_epoch,r['cluster'],x['at'],'active'))
        db.execute('INSERT INTO writer_leases VALUES(?,?,?,?,?,?)',(x['lease_id'],x['epoch_id'],r['cluster'],x['expires'],'active',None))
        db.execute('UPDATE volumes SET current_epoch=?,writer=? WHERE id=?',(new_epoch,r['cluster'],v['id']))
        db.execute("UPDATE promotion_plans SET status='promoted' WHERE id=?",(p['id'],))
        db.execute("UPDATE incident_cases SET status='closed' WHERE id=?",(inc['id'],))
        return {'decision':'new_writer_active','epoch':new_epoch,'watermark':r['ack_watermark']}
    return {'decision':'unknown_operation'}
