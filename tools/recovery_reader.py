"""Compile, issue and cold-open whole-confirmed-segment recovery orders."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import recovery_reader
from cloudcourt.recovery_reader import read
from cloudcourt.retention import SEAL, stocked
from cloudcourt.store import connect, one, replay, tx
from tools.retained_chain import prep

VOLUME='volume-a'
EPOCH=1
UNAVAILABLE=('b',)


def compile_order(db, label, limit, fixed):
    return recovery_reader.run(db,dict(event_id=f'compile-{label}',op='compile',label=label,
                                       volume=VOLUME,epoch=EPOCH,unavailable=list(UNAVAILABLE),
                                       seal=SEAL,limit=limit,fixed=fixed))


def one_carrier(db):
    items=stocked(db)
    uid=one(db,'SELECT uid FROM volumes WHERE id=?',(VOLUME,))['uid']
    candidates={}
    for carrier in ('a','c'):
        path=tuple(k for k,item in items.items() if item['cluster']==carrier)
        result=read(db,path,unavailable=UNAVAILABLE,limit=3,fixed=False)
        candidates[carrier]=result
        if result['status']=='sealed':
            with tx(db):
                db.execute('INSERT INTO recovery_orders VALUES (?,?,?,?,?,?,?,?,?,?)',
                           ('ordinary',VOLUME,uid,EPOCH,json.dumps(list(UNAVAILABLE)),SEAL,
                            json.dumps(path),3,0,json.dumps(result['trace'])))
            break
    return {'status':'stamped' if any(x['status']=='sealed' for x in candidates.values()) else 'no-order',
            'read':candidates}


def run(root):
    data=root/'unit.sqlite'
    with closing(connect(data)) as db:
        prep(db)
        out={'fast':compile_order(db,'fast',3,False),
             'locked':compile_order(db,'locked',4,True),
             'ordinary':one_carrier(db)}
        plan=json.loads(one(db,"SELECT plan FROM recovery_orders WHERE label='fast'")['plan'])
        out['wrong_reader']=read(db,plan,unavailable=UNAVAILABLE,limit=4,fixed=True)
    with closing(connect(data)) as db:
        out['cold']={row['label']:recovery_reader.run(db,dict(event_id=f"open-{row['label']}",op='open',label=row['label']))
                     for row in db.execute('SELECT label FROM recovery_orders ORDER BY label')}
    out['replay']=replay(data)
    with closing(connect(root/'withhold.sqlite')) as db:
        receipts=prep(db,True)
        out['withheld']={key:receipts[key] for key in ('c34','c56')}
        out['changed']=read(db,plan,unavailable=UNAVAILABLE,limit=3,fixed=False)
        out['reissue']=compile_order(db,'fast',3,False)
        out['withheld_issued']=one(db,'SELECT COUNT(*) AS n FROM recovery_orders')['n']
    return out


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)),sort_keys=True))
