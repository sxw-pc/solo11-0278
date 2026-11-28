"""Simulate reading whole confirmed log items after carrier loss."""
from .store import many


CARRIERS=('a','b','c')
SEAL='abcdef'
COST={'a12':1,'a36':4,'b13':2,'b46':2,'c12':2,'c34':1,'c56':1}


def stocked(db, volume='volume-a', epoch=1):
    items = many(db,"""SELECT g.id, r.cluster, g.first_seq, g.last_seq, g.digest
                        FROM log_ranges g JOIN replicas r ON r.id=g.replica
                        JOIN volumes v ON v.id=r.volume JOIN ack_receipts k ON k.log_range=g.id
                        WHERE v.id=? AND g.epoch=? AND r.status='active' AND g.status='acked'
                        AND k.status='accepted' AND g.last_seq<=r.ack_watermark ORDER BY g.id""",(volume,epoch))
    return {item['id']:item for item in items}


def emit(items, path, loss, isolated):
    position=1
    text=''
    carrier=None
    for key in path:
        item=items.get(key)
        if not item or item['cluster']==loss or item['first_seq']!=position:
            return {'status':'need-range','next':position,'partial':text}
        if isolated and carrier is not None and carrier!=item['cluster']:
            return {'status':'reader-locked','next':position,'partial':text}
        carrier=item['cluster']
        text += item['digest']
        position = item['last_seq']+1
    if position!=len(SEAL)+1 or text!=SEAL:
        return {'status':'seal-mismatch','next':position,'partial':text}
    return {'status':'read','path':path,'words':text}


def evaluate(db, keep, paths, *, isolated, budget):
    items=stocked(db)
    cost=sum(COST[key] for key in keep)
    if cost>budget:
        return {'status':'over-quota','cost':cost,'budget':budget}
    source={key:items[key] for key in keep if key in items}
    traces={loss:emit(source,paths[loss],loss,isolated) for loss in CARRIERS}
    return {'status':'stamped' if all(r['status']=='read' for r in traces.values()) else 'not-restorable',
            'cost':cost,'traces':traces}
