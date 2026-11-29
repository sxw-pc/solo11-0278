"""Provision an actual native replica and exercise isolated mount trials.

The legacy entries (``read``, ``write``, ``ordinary``, ``keep_a``,
``unconfirmed``) drive hand-written plans through :func:`install`.  The
``compiled_*`` entries drive the automatic compiler
(:func:`cloudcourt.mount_planes.install_contract`) from the signed window table
and the client contracts, with no hand-picked windows.
"""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from cloudcourt import authority, replica
from cloudcourt.mount_planes import (
    CHANGES, INITIAL, ORIGINAL, PLANES, READ_CONTRACT, SCHEMA, WRITE_CONTRACT,
    choose_current, cold, install, install_contract, write_view)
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


def restricted(contract, windows):
    """Same contract, but only the listed whole candidate windows per client."""
    return {name:dict(spec,windows=tuple(windows.get(name,spec['windows'])))
            for name,spec in contract.items()}


def auto_scenario(root,label,mode,contract=None,live=None,confirm=True,
                  request=None,both_orders=True,order=None):
    """Compile mounts from the signed table and contract, then really write."""
    path=root/f'{label}.sqlite'
    live=live if live is not None else mode=='write'
    with closing(connect(path)) as db:
        provision(db,confirm)
        status=install_contract(db,contract=contract,mode=mode,request=request,
                                both_orders=both_orders,order=order)
        writes=[]
        if status['status']=='mounted' and live:
            chosen=status['plan']
            writes=[write_view(db,name,CHANGES[name]) for name in chosen if name in CHANGES]
    with closing(connect(path)) as db:
        return {'install':status,'writes':writes,**cold(db)}


def reopen_scenario(root,label='reopen'):
    """Same request ID reopened later must keep its original identity."""
    path=root/f'{label}.sqlite'
    with closing(connect(path)) as db:
        provision(db,True)
        first=install_contract(db,contract=WRITE_CONTRACT,mode='write',
                               request='same-request',both_orders=True)
        writes=[]
        if first['status']=='mounted':
            writes=[write_view(db,name,CHANGES[name]) for name in first['plan']]
        repeat=install_contract(db,contract=WRITE_CONTRACT,mode='write',
                                request='same-request',both_orders=True)
        conflict=install_contract(db,contract=READ_CONTRACT,mode='read',
                                  request='same-request',both_orders=True)
        fresh=install_contract(db,contract=WRITE_CONTRACT,mode='write',
                               request='fresh-after-write',both_orders=True)
    with closing(connect(path)) as db:
        snapshot=cold(db)
        cold_repeat=install_contract(db,contract=WRITE_CONTRACT,mode='write',
                                     request='same-request',both_orders=True)
        cold_state={'planes':snapshot['planes'],'cells':snapshot['cells'],
                    'reads':snapshot['reads']}
    return {'install':first,'writes':writes,'repeat':repeat,'conflict':conflict,
            'fresh_after_write':fresh,'cold_repeat':cold_repeat,'cold':cold_state}


def limits(root):
    """The documented interface limits really refuse oversized input."""
    path=root/'limits.sqlite'
    out={}
    with closing(connect(path)) as db:
        provision(db,True)
        for name,contract in {
            'too_many_clients':{f'C{index}':{'windows':[(0,1)],'read':[7,9]}
                                for index in range(7)},
            'too_many_candidates':{'A':{'windows':[(0,1),(2,3)]*4,'read':[7,9]}},
            'window_too_wide':{'A':{'windows':[(0,1,2,3,4)],'read':[7,9,7,9,11]}},
        }.items():
            try:
                install_contract(db,contract=contract,request=name)
                out[name]='accepted'
            except ValueError as error:
                out[name]=str(error)
    return out


def probe(root):
    isolated=lambda db:{'A':(2,3),'B':(0,4)}
    ordinary_windows={'A':((0,1),),'B':((0,4),)}
    keep_a_windows={'A':((0,1),),'B':((1,5),)}
    return {'read':scenario(root,'read',False,choose_current),
            'write':scenario(root,'write',True,isolated),
            'ordinary':scenario(root,'ordinary',True,choose_current),
            'keep_a':scenario(root,'keep-a',True,lambda db:{'A':(0,1),'B':(1,5)}),
            'unconfirmed':scenario(root,'unconfirmed',True,isolated,False),
            'compiled_read':auto_scenario(root,'compiled-read','read',READ_CONTRACT),
            'compiled_write':auto_scenario(root,'compiled-write','write',WRITE_CONTRACT),
            'compiled_ordinary':auto_scenario(
                root,'compiled-ordinary','write',
                restricted(WRITE_CONTRACT,ordinary_windows),request='compiled-ordinary'),
            'compiled_keep_a':auto_scenario(
                root,'compiled-keep-a','write',
                restricted(WRITE_CONTRACT,keep_a_windows),request='compiled-keep-a'),
            'unsolvable':auto_scenario(
                root,'unsolvable','write',
                restricted(WRITE_CONTRACT,ordinary_windows),request='unsolvable'),
            'reverse_write':auto_scenario(
                root,'reverse-write','write',WRITE_CONTRACT,
                request='reverse-write',order=['B','A']),
            'unconfirmed_compiled':auto_scenario(
                root,'unconfirmed-compiled','write',WRITE_CONTRACT,
                request='unconfirmed-compiled',confirm=False),
            'reopen':reopen_scenario(root),
            'limits':limits(root)}


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        print(json.dumps(probe(Path(tmp)),sort_keys=True))
