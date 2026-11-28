"""Local mount view, with probes on the actual stored cells."""
import json
from .store import many, one, tx

PLANES={'A':((0,1),(2,3)), 'B':((0,4),(1,5))}
INITIAL={'A':[7,9],'B':[7,11]}
CHANGES={'A':[31,32],'B':[41,42]}
ORIGINAL=(7,9,7,9,11,11)
SCHEMA="""
CREATE TABLE cells(slot INTEGER PRIMARY KEY, word INTEGER);
CREATE TABLE mount_planes(client TEXT PRIMARY KEY, slots TEXT, can_write INTEGER);
"""


def words(db,slots):
    return [one(db,'SELECT word FROM cells WHERE slot=?',(slot,))['word'] for slot in slots]


def mounted(db,name):
    row=one(db,'SELECT * FROM mount_planes WHERE client=?',(name,))
    return words(db,json.loads(row['slots'])) if row else None


def write_view(db,name,values):
    row=one(db,'SELECT * FROM mount_planes WHERE client=?',(name,))
    if not row or not row['can_write']:
        return 'read-only'
    db.executemany('UPDATE cells SET word=? WHERE slot=?',zip(values,json.loads(row['slots'])))
    return 'written'


class Held(Exception):
    pass


def install(db,plan,live):
    source=one(db,"SELECT ack_watermark FROM replicas WHERE id='disk' AND status='active'")
    if not source or source['ack_watermark']!=1:
        return {'status':'source-unsealed'}
    try:
        with tx(db):
            for name,plane in plan.items():
                if tuple(plane) not in PLANES[name] or words(db,plane)!=INITIAL[name]:
                    raise Held('layout-read-mismatch')
                db.execute('INSERT INTO mount_planes VALUES (?,?,?)',(name,json.dumps(plane),live))
            if live:
                db.execute('SAVEPOINT prove_mount')
                for name,values in CHANGES.items():
                    write_view(db,name,values)
                observed={name:mounted(db,name) for name in plan}
                db.execute('ROLLBACK TO prove_mount')
                db.execute('RELEASE prove_mount')
                if observed!=CHANGES:
                    raise Held('cross-write-alias')
            else:
                observed={name:mounted(db,name) for name in plan}
    except Held as held:
        return {'status':str(held),'read_after_probe':locals().get('observed',{})}
    return {'status':'mounted','read_after_probe':observed}


def choose_current(db):
    return {name:next(plane for plane in choices if words(db,plane)==INITIAL[name]) for name,choices in PLANES.items()}


def cold(db):
    return {'planes':many(db,'SELECT * FROM mount_planes ORDER BY client'),
            'cells':[r['word'] for r in many(db,'SELECT word FROM cells ORDER BY slot')],
            'reads':{name:mounted(db,name) for name in PLANES}}
