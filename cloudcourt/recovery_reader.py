"""Read complete confirmed extents on the recovery bench's two reader types."""
from .retention import COST, SEAL, stocked


def read(db, path, *, unavailable, limit, fixed):
    items = stocked(db)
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
