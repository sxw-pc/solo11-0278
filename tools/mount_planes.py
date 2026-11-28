"""Provision an actual native replica and exercise isolated mount trials."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import authority, replica
from cloudcourt.mount_planes import CHANGES, ORIGINAL, SCHEMA, choose_current, cold, install, write_view
from cloudcourt.store import connect


def provision(db,confirm):
    db.executescript(SCHEMA)
    db.executemany('INSERT INTO cells VALUES (?,?)',enumerate(ORIGINAL))
    authority.run(db,dict(event_id='v',op='volume',id='v',uid='id-v',tenant='lab',rpo=0))
    authority.run(db,dict(event_id='g',op='grant',id='e',volume='v',lease='l',epoch=1,writer='source',at=0,expires=100))
    replica.run(db,dict(event_id='r',op='register',id='disk',volume='v',cluster='target'))
    replica.run(db,dict(event_id='s',op='segment',id='s',replica='disk',epoch=1,first=1,last=1,digest='cold'))
    if confirm:
        replica.run(db,dict(event_id='a',op='ack',id='receipt',segment='s',at=1,receipt='cold-read'))


def scenario(root,label,live,choose,confirm=True):
    path=root/f'{label}.sqlite'
    with closing(connect(path)) as db:
        provision(db,confirm)
        plan=choose(db)
        status=install(db,plan,live)
        writes=[]
        if status['status']=='mounted':
            writes=[write_view(db,name,values) for name,values in CHANGES.items()]
    with closing(connect(path)) as db:
        return {'install':status,'writes':writes,**cold(db)}


def probe(root):
    isolated=lambda db:{'A':(2,3),'B':(0,4)}
    return {'read':scenario(root,'read',False,choose_current),
            'write':scenario(root,'write',True,isolated),
            'ordinary':scenario(root,'ordinary',True,choose_current),
            'keep_a':scenario(root,'keep-a',True,lambda db:{'A':(0,1),'B':(1,5)}),
            'unconfirmed':scenario(root,'unconfirmed',True,isolated,False)}


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(probe(Path(tmp)),sort_keys=True))
