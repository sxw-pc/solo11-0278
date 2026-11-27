"""Run confirmed extents on a cold-open volume recovery reader."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt.recovery_reader import read
from cloudcourt.retention import stocked
from cloudcourt.store import connect, tx
from tools.retained_chain import prep


FAST=('a12','c34','c56')
LOCKED=('c12','c34','c56')
UNAVAILABLE=('b',)


def stamp(db, label, path, limit, fixed):
    result=read(db,path,unavailable=UNAVAILABLE,limit=limit,fixed=fixed)
    if result['status']=='sealed':
        with tx(db):
            db.execute('INSERT INTO orders VALUES (?,?,?,?)',(label,json.dumps(path),limit,fixed))
    return result


def one_carrier(db):
    items=stocked(db)
    candidates={}
    for carrier in ('a','c'):
        path=tuple(k for k,item in items.items() if item['cluster']==carrier)
        result=stamp(db,'ordinary',path,3,False)
        candidates[carrier]=result
        if result['status']=='sealed':
            break
    return {'status':'stamped' if any(x['status']=='sealed' for x in candidates.values()) else 'no-order',
            'read':candidates}


def run(root):
    data=root/'unit.sqlite'
    with closing(connect(data)) as db:
        prep(db)
        db.execute('CREATE TABLE orders (label TEXT PRIMARY KEY, plan TEXT, ticks INTEGER, fixed INTEGER)')
        out={'fast':stamp(db,'fast',FAST,3,False),'locked':stamp(db,'locked',LOCKED,4,True),
             'ordinary':one_carrier(db),'wrong_reader':read(db,FAST,unavailable=UNAVAILABLE,limit=4,fixed=True)}
    with closing(connect(data)) as db:
        out['cold']={label:read(db,json.loads(plan),unavailable=UNAVAILABLE,limit=ticks,fixed=fixed)
                     for label,plan,ticks,fixed in db.execute('SELECT * FROM orders ORDER BY label')}
    with closing(connect(root/'withhold.sqlite')) as db:
        receipts=prep(db,True)
        out['withheld']={key:receipts[key] for key in ('c34','c56')}
        out['changed']=read(db,FAST,unavailable=UNAVAILABLE,limit=3,fixed=False)
    return out


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(run(Path(tmp)),sort_keys=True))
