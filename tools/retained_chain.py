"""Run authentic ACK events and a full-carrier retention classifier."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import authority, replica
from cloudcourt.retention import CARRIERS, COST, evaluate, stocked
from cloudcourt.store import connect, tx

PARTS={'a12':(1,2,'ab'),'a36':(3,6,'cdef'),'b13':(1,3,'abc'),'b46':(4,6,'def'),
       'c12':(1,2,'ab'),'c34':(3,4,'cd'),'c56':(5,6,'ef')}
SWAP={'a':['b13','b46'],'b':['a12','c34','c56'],'c':['b13','b46']}
LOCK={'a':['b13','b46'],'b':['c12','c34','c56'],'c':['b13','b46']}


def prep(db, withhold=False):
    count=0
    def act(module, op, **details):
        nonlocal count
        count+=1
        return module.run(db,dict(event_id=f'step-{count}',op=op,**details))
    act(authority,'volume',id='volume-a',tenant='lab',uid='v-a',rpo=0)
    act(authority,'grant',id='first',lease='old',volume='volume-a',epoch=1,writer='scratch',at=1,expires=100)
    for name in CARRIERS:
        act(replica,'register',id=name,volume='volume-a',cluster=name)
    receipts={}
    for key,(first,last,digest) in PARTS.items():
        act(replica,'segment',id=key,replica=key[0],epoch=1,first=first,last=last,digest=digest)
        receipts[key]=act(replica,'ack',id='ack-'+key,segment=key,
                          receipt='' if withhold and key=='c34' else 'physical-reread',at=10)
    return receipts


def stamp(db,label,paths,isolated,budget):
    keep=sorted({key for chain in paths.values() for key in chain})
    result=evaluate(db,keep,paths,isolated=isolated,budget=budget)
    if result['status']=='stamped':
        with tx(db):
            db.execute('INSERT INTO trial VALUES (?,?,?,?)',(label,json.dumps(paths),isolated,budget))
    return {'keep':keep,**result}


def ordinary(db,budget):
    actual=stocked(db)
    tapes={carrier:[key for key in actual if key.startswith(carrier)] for carrier in CARRIERS}
    first,second=sorted(CARRIERS,key=lambda c:(sum(COST[key] for key in tapes[c]),c))[:2]
    paths={loss:tapes[second if loss==first else first] for loss in CARRIERS}
    return stamp(db,'ordinary',paths,False,budget)


def run(root):
    database=root/'confirmed.sqlite'
    with closing(connect(database)) as db:
        prep(db)
        db.execute('CREATE TABLE trial (label TEXT PRIMARY KEY, paths TEXT, isolated INTEGER, budget INTEGER)')
        out={'swapping':stamp(db,'swapping',SWAP,False,7),'isolated':stamp(db,'isolated',LOCK,True,8),
             'ordinary':ordinary(db,7)}
    with closing(connect(database)) as db:
        out['reopened']={label:evaluate(db,sorted({key for p in paths.values() for key in p}),paths,
                                      isolated=bool(iso),budget=limit)
                         for label,raw,iso,limit in db.execute('SELECT * FROM trial')
                         for paths in [json.loads(raw)]}
    with closing(connect(root/'withheld.sqlite')) as db:
        actual=prep(db,True)
        out['withheld_ack']={k:actual[k] for k in ('c34','c56')}
        out['changed']=evaluate(db,sorted({key for p in SWAP.values() for key in p}),SWAP,isolated=False,budget=7)
    return out


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)),sort_keys=True))
