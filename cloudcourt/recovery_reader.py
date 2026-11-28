"""Compile, issue and cold-open whole-confirmed-segment recovery orders."""
import json

from .retention import COST, SEAL, stocked
from .store import act, one

SCHEMA='''
CREATE TABLE IF NOT EXISTS recovery_orders(label TEXT PRIMARY KEY,volume TEXT,uid TEXT,epoch INTEGER,unavailable TEXT,seal TEXT,plan TEXT,ticks INTEGER,fixed INTEGER,trace TEXT);
'''


def read(db, path, *, unavailable, limit, fixed, volume='volume-a', epoch=1):
    items = stocked(db, volume, epoch)
    tick = 0
    text = ''
    position = 1
    last = None
    receipts = []
    for key in path:
        item = items.get(key)
        if not item or item['cluster'] in unavailable or item['first_seq'] != position:
            return {'status':'range-unavailable','next':position,'trace':receipts}
        carrier = item['cluster']
        if fixed and last is not None and last != carrier:
            return {'status':'locked-to-carrier','next':position,'trace':receipts}
        tick += COST[key]
        if tick > limit:
            return {'status':'reader-deadline','next':position,'finish_tick':tick,'trace':receipts}
        text += item['digest']
        receipts.append({'extent':key,'carrier':carrier,'tick':tick,'text':item['digest']})
        position = item['last_seq'] + 1
        last = carrier
    if position!=len(SEAL)+1 or text!=SEAL:
        return {'status':'bad-seal','next':position,'trace':receipts}
    return {'status':'sealed','text':text,'tick':tick,'trace':receipts}


def compile_path(items, *, unavailable, limit, fixed, seal=SEAL, cost=COST):
    best = None
    def walk(position, text, tick, carrier, path):
        nonlocal best
        if position == len(seal)+1:
            if text == seal and (best is None or (tick, path) < best):
                best = (tick, path)
            return
        for key in sorted(items):
            item = items[key]
            if item['cluster'] in unavailable or item['first_seq'] != position or item['last_seq'] > len(seal):
                continue
            if fixed and carrier is not None and item['cluster'] != carrier:
                continue
            price = cost.get(key)
            if price is None or tick+price > limit:
                continue
            walk(item['last_seq']+1, text+item['digest'], tick+price, item['cluster'], path+[key])
    walk(1, '', 0, None, [])
    return best[1] if best else None


def run(db, x): return act(db, 'recovery', x, handle)


def handle(db, x):
    op = x['op']
    if op == 'compile':
        v = one(db, 'SELECT * FROM volumes WHERE id=?', (x['volume'],))
        term = one(db, 'SELECT 1 FROM write_epochs WHERE volume=? AND epoch=?', (x['volume'], x['epoch'])) if v else None
        if not v or v['status'] != 'active' or not term or x.get('seal') != SEAL or x['limit'] <= 0:
            return {'status':'compile_denied'}
        unavailable = tuple(x['unavailable'])
        fixed = bool(x['fixed'])
        path = compile_path(stocked(db, x['volume'], x['epoch']),
                            unavailable=unavailable, limit=x['limit'], fixed=fixed)
        if path is None:
            return {'status':'no-order'}
        result = read(db, path, unavailable=unavailable, limit=x['limit'], fixed=fixed,
                      volume=x['volume'], epoch=x['epoch'])
        if result['status'] != 'sealed':
            return result
        db.execute('INSERT INTO recovery_orders VALUES (?,?,?,?,?,?,?,?,?,?)',
                   (x['label'], x['volume'], v['uid'], x['epoch'], json.dumps(sorted(unavailable)),
                    SEAL, json.dumps(path), x['limit'], int(fixed), json.dumps(result['trace'])))
        return {**result, 'path': path}
    if op == 'open':
        order = one(db, 'SELECT * FROM recovery_orders WHERE label=?', (x['label'],))
        if not order:
            return {'status':'unknown-order'}
        plan = json.loads(order['plan'])
        result = read(db, plan, unavailable=tuple(json.loads(order['unavailable'])),
                      limit=order['ticks'], fixed=bool(order['fixed']),
                      volume=order['volume'], epoch=order['epoch'])
        return {**result, 'path': plan}
    return {'status':'unknown_operation'}
