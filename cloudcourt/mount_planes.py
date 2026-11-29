"""Compile mount plans from signed window tables and client contracts.

The hardware exposes a small set of *whole* windows.  A window is an ordered
list of physical cells and may only ever be mounted as a whole: cells from two
different windows are never recombined into a new window.  A client contract
pairs candidate windows with the words the client expects to read through the
window and -- for an independent write contract -- with the words the client
will later write through its own logical cells.

Planning runs against the real cells in SQLite.  A complete plan is accepted
only after the same :func:`write_view` path used by the live service has really
written every client's words, in the contract order and in the reverse order,
and every client read back exactly its own words.  Each trial runs inside a
savepoint that is always rolled back, so a failed plan leaves zero mounts, the
original cells and no trial word for a later cold open.  The mount rows and the
request record are committed only after a complete plan has passed the probe.

Accepted contract spellings for :func:`normalize_contract`:

* ``{client: {'windows': [...], 'read': [...], 'write': [...]}}``
* ``{'mode': 'write', 'clients': {...}, 'order': [...]}``
* a list of ``{'client': name, ...}`` records
* a separate signed window table (``windows``) plus client contract entries;
  the table may be ``{client: [window, ...]}``, ``{window_name: [cell, ...]}``
  (referenced by name from the contract) or a list of window records.
"""
import json
import sqlite3
from itertools import product

from .store import many, one, tx

PLANES={'A':((0,1),(2,3)), 'B':((0,4),(1,5))}
INITIAL={'A':[7,9],'B':[7,11]}
CHANGES={'A':[31,32],'B':[41,42]}
ORIGINAL=(7,9,7,9,11,11)

MAX_CLIENTS=6
MAX_CANDIDATES=6
MAX_WINDOW=4

READ_CONTRACT={name:{'windows':PLANES[name],'read':tuple(INITIAL[name])} for name in PLANES}
WRITE_CONTRACT={name:{'windows':PLANES[name],'read':tuple(INITIAL[name]),
                      'write':tuple(CHANGES[name])} for name in PLANES}

SCHEMA="""
CREATE TABLE cells(slot INTEGER PRIMARY KEY, word INTEGER);
CREATE TABLE mount_planes(client TEXT PRIMARY KEY, slots TEXT, can_write INTEGER);
CREATE TABLE IF NOT EXISTS mount_requests(request TEXT PRIMARY KEY, payload TEXT, result TEXT);
"""

_READ_KEYS=('read','initial','target','targets','expect','expected')
_WRITE_KEYS=('write','changes','changes_to','writes','update','values_to_write')
_WINDOW_KEYS=('windows','planes','candidates','choices','allowed')
_RECORD_SLOT_KEYS=('slots','window','cells','addresses')
_ENVELOPE_KEYS={'mode','order','client_order','clients','contracts','windows','planes'}


def words(db,slots):
    out=[]
    for slot in slots:
        row=one(db,'SELECT word FROM cells WHERE slot=?',(slot,))
        out.append(None if row is None else row['word'])
    return out


def mounted(db,name):
    row=one(db,'SELECT * FROM mount_planes WHERE client=?',(name,))
    return words(db,json.loads(row['slots'])) if row else None


def write_view(db,name,values):
    """Write *values* through a client's logical cells, never anywhere else."""
    row=one(db,'SELECT * FROM mount_planes WHERE client=?',(name,))
    if not row or not row['can_write']:
        return 'read-only'
    slots=json.loads(row['slots'])
    if len(values)!=len(slots):
        return 'write-size-mismatch'
    db.executemany('UPDATE cells SET word=? WHERE slot=?',zip(values,slots))
    return 'written'


class Held(Exception):
    pass


class Window(tuple):
    """One whole hardware window, ordered by physical cell.

    Compares equal to any sequence with the same cells so callers may use the
    JSON list spelling or the tuple spelling interchangeably.
    """

    __slots__=()

    def __new__(cls,slots):
        return super().__new__(cls,slots)

    def __eq__(self,other):
        if isinstance(other,(list,tuple)):
            return tuple(self)==tuple(other)
        return NotImplemented

    def __ne__(self,other):
        result=self.__eq__(other)
        return result if result is NotImplemented else not result

    __hash__=tuple.__hash__

    def __repr__(self):
        return repr(list(self))


class _NoPlan(Exception):
    def __init__(self,attempts,observed=None):
        super().__init__('no-compatible-plan')
        self.attempts=attempts
        self.observed=observed or {}


class _StopSearch(Exception):
    def __init__(self,value):
        super().__init__('stop-search')
        self.value=value


# ---------------------------------------------------------------- window input

def _flat_slots(value):
    if not isinstance(value,(list,tuple)) or not value:
        return None
    if not all(isinstance(item,int) and not isinstance(item,bool) for item in value):
        return None
    return tuple(value)


def _slots(value):
    out=_flat_slots(value)
    if out is None:
        raise ValueError('invalid_window')
    if len(out)>MAX_WINDOW:
        raise ValueError('window_too_wide')
    if len(set(out))!=len(out):
        raise ValueError('duplicate_slot')
    return out


def _record_slots(value,key=None):
    """Slots of one whole window record, or ``None`` if it is not a record."""
    if _flat_slots(value) is not None:
        return _slots(value)
    if isinstance(value,dict):
        for name in _RECORD_SLOT_KEYS:
            if name in value and _flat_slots(value[name]) is not None:
                if key is not None and value.get('client') not in (None,key):
                    return None
                return _slots(value[name])
    return None


def _window_table(value):
    if value is None:
        return None
    if isinstance(value,(list,tuple)):
        record=_record_slots(value)
        if record is not None and _flat_slots(value) is not None:
            # A bare ordered cell list is one complete window.
            return (record,)
        out=[]
        for item in value:
            slots=_record_slots(item)
            if slots is None:
                raise ValueError('invalid_window_table')
            out.append(slots)
        return tuple(out)
    slots=_record_slots(value)
    if slots is None:
        raise ValueError('invalid_window_table')
    return (slots,)


def _collect_windows(table,client_names=()):
    """Split a signed table into ``{client: windows}`` and ``{name: window}``."""
    by_client={}
    by_name={}
    if table is None:
        return by_client,by_name
    if isinstance(table,dict) and 'windows' in table and isinstance(table['windows'],(dict,list,tuple)):
        inner=_collect_windows(table['windows'],client_names)
        if inner[0] or inner[1]:
            return inner
    records=[]
    if isinstance(table,dict):
        for key,value in table.items():
            if key in _ENVELOPE_KEYS:
                continue
            if isinstance(value,dict) and 'windows' in value and not _record_slots(value):
                per_client=_window_table(value['windows'])
                if per_client is None:
                    raise ValueError('invalid_window_table')
                by_client[str(key)]=per_client
                continue
            slots=_record_slots(value)
            if slots is not None and str(key) in client_names:
                by_client[str(key)]=(slots,)
            elif slots is not None:
                by_name[str(key)]=slots
            elif isinstance(value,(list,tuple)):
                windows=_window_table(value)
                if windows is None:
                    raise ValueError('invalid_window_table')
                by_client[str(key)]=windows
            else:
                raise ValueError('invalid_window_table')
    elif isinstance(table,(list,tuple)):
        records=list(table)
    else:
        raise ValueError('invalid_window_table')
    # A list of records names each window and optionally its client.
    for index,record in enumerate(records):
        if not isinstance(record,dict):
            raise ValueError('invalid_window_table')
        slots=_record_slots(record)
        if slots is None:
            raise ValueError('invalid_window_table')
        name=record.get('id',record.get('name',record.get('window_id',f'window-{index}')))
        by_name[str(name)]=slots
        client=record.get('client',record.get('owner'))
        if client is not None:
            by_client.setdefault(str(client),[])
            by_client[str(client)].append(slots)
    for name,windows in list(by_client.items()):
        by_client[name]=tuple(windows)
    return by_client,by_name


# --------------------------------------------------------------- contract input

def _values(value):
    if value is None:
        return None
    if not isinstance(value,(list,tuple)):
        raise ValueError('invalid_values')
    return tuple(int(word) for word in value)


def _first(spec,keys):
    for key in keys:
        if key in spec:
            return spec[key]
    return None


def _mode_of(value):
    if not isinstance(value,str):
        return None
    text=value.lower()
    if text in ('read','readonly','read-only','ro'):
        return 'read'
    if text in ('write','writable','independent-write','rw'):
        return 'write'
    if text in ('auto',''):
        return None
    raise ValueError('unknown_mode')


def _as_client_map(body):
    if body is None:
        return {name:None for name in PLANES}
    if isinstance(body,dict):
        return dict(body)
    if isinstance(body,(list,tuple)):
        raw={}
        for item in body:
            if isinstance(item,str):
                raw[item]=None
            elif isinstance(item,dict) and ('client' in item or 'name' in item or 'id' in item):
                name=item.get('client',item.get('name',item.get('id')))
                raw[str(name)]=item
            else:
                raise ValueError('invalid_contract')
        return raw
    raise ValueError('invalid_contract')


def _split_envelope(contract):
    """Return ``(top, raw_map, extra_windows)`` for a contract argument."""
    top={}
    extra_windows=None
    if not isinstance(contract,dict):
        return top,_as_client_map(contract),extra_windows
    if 'clients' in contract or 'contracts' in contract:
        top=dict(contract)
        body=contract.get('clients',contract.get('contracts'))
        return top,_as_client_map(body),contract.get('windows',contract.get('planes'))
    if any(key in contract for key in ('mode','order','client_order','windows','planes')):
        top=dict(contract)
        extra_windows=contract.get('windows',contract.get('planes'))
        body={key:value for key,value in contract.items()
              if key not in _ENVELOPE_KEYS}
        return top,_as_client_map(body),extra_windows
    # A signed table may be keyed by window id with the owning client inside;
    # only entries that are actual client contracts belong to the client map.
    if any(isinstance(value,dict) and ('windows' in value or _first(value,_READ_KEYS)
                                       or _first(value,_WRITE_KEYS))
           for value in contract.values()):
        raw={key:value for key,value in contract.items()
             if isinstance(value,dict)}
        table={key:value for key,value in contract.items()
               if key not in raw}
        if table:
            return top,raw,table
    return top,dict(contract),extra_windows


def _window_refs(value,by_name):
    """Resolve a candidate list that may name signed windows or spell slots."""
    if value is None:
        return None
    if not isinstance(value,(list,tuple)):
        raise ValueError('invalid_window_table')
    out=[]
    for item in value:
        if isinstance(item,str):
            if item not in by_name:
                raise ValueError('unknown_window')
            out.append(by_name[item])
        else:
            slots=_record_slots(item)
            if slots is None:
                raise ValueError('invalid_window_table')
            out.append(slots)
    return tuple(out)


def _authorized_windows(windows,by_client,by_name,raw):
    """The whole windows the signed table actually authorizes, or ``None``.

    With a separate table, a candidate that is not one of its whole windows is
    not mountable.  Without one, the archived hardware table still governs the
    archived clients (``A`` and ``B``); a client named only by the contract is
    assumed to bring its own signed table, so its candidates are whole windows.
    """
    if windows is not None:
        allowed=set(by_name.values())
        for table in by_client.values():
            allowed.update(table)
        return frozenset(allowed),frozenset()
    archived=frozenset(window for table in PLANES.values() for window in table)
    governed=frozenset(str(name) for name in raw if str(name) in PLANES)
    return archived,governed


def _bind_windows(raw,by_client,by_name,authorized):
    bound={}
    allowed,governed=authorized
    for client,spec in raw.items():
        client=str(client)
        if isinstance(spec,(list,tuple)) and _record_slots(spec) is not None:
            spec={'windows':[spec]}
        item=dict(spec) if isinstance(spec,dict) else {}
        refs=_first(item,_WINDOW_KEYS)
        if refs is not None:
            item['windows']=_window_refs(refs,by_name)
        elif client in by_client:
            item['windows']=tuple(by_client[client])
        elif by_name and not by_client:
            item['windows']=tuple(by_name.values())
        elif client in PLANES:
            # No window table supplied: the archived hardware table is the set
            # of whole authorized windows for the archived clients.
            item['windows']=tuple(PLANES[client])
        else:
            raise ValueError('missing_contract_fields')
        # A candidate is mountable only when it is exactly one whole authorized
        # window.  Addresses of two windows must never be joined into a new one.
        if len(item['windows'])>MAX_CANDIDATES:
            raise ValueError('too_many_candidates')
        if allowed is not None and client in governed:
            item['windows']=tuple(window for window in item['windows'] if window in allowed)
        bound[client]=item
    if not bound and by_client:
        # A window-only table for known clients uses the archived contract.
        for client,windows in by_client.items():
            keep=windows if client not in governed else \
                tuple(window for window in windows if window in allowed)
            bound[client]={'windows':keep}
    return bound


def _resolve_args(windows,contract,mode):
    """Accept ``compile(db, contract, mode)`` as well as the keyword form."""
    if isinstance(contract,str) and mode is None and _mode_of(contract):
        return None,windows,contract
    return windows,contract,mode


def normalize_contract(windows=None,contract=None,mode=None):
    """Return ``(entries, mode)`` in the caller's client and window order.

    ``entries`` is a list of ``(client, {'windows', 'read', 'write'})``.
    """
    windows,contract,mode=_resolve_args(windows,contract,mode)
    top={}
    if contract is None:
        contract=windows
        windows=None
    elif isinstance(contract,dict) and 'mode' not in contract and 'clients' not in contract \
            and 'contracts' not in contract and any(key in contract for key in _WINDOW_KEYS):
        # Both tables supplied; keep them separate.
        pass
    top,raw,extra=_split_envelope(contract)
    if windows is None:
        windows=extra
    by_client,by_name=_collect_windows(windows,tuple(str(name) for name in raw))
    authorized=_authorized_windows(windows,by_client,by_name,raw)
    bound=_bind_windows(raw,by_client,by_name,authorized)

    default_mode=_mode_of(mode if mode is not None else top.get('mode'))

    entries=[]
    any_write=False
    for name,spec in bound.items():
        spec_read=_first(spec,_READ_KEYS)
        spec_write=_first(spec,_WRITE_KEYS)
        spec_mode=_mode_of(spec.get('mode'))
        if spec_read is None and 'values' in spec and spec_mode!='write':
            spec_read=spec['values']
        if spec_write is None and 'values' in spec and (spec_mode=='write' or
                                                        (spec_mode is None and default_mode=='write')):
            spec_write=spec['values']
        if 'can_write' in spec and spec_write is None and _is_true(spec['can_write']):
            spec_mode='write'
        if spec_read is None:
            spec_read=INITIAL.get(name)
        if spec_write is None and (spec_mode=='write' or
                                   (spec_mode is None and default_mode=='write')):
            spec_write=CHANGES.get(name)
        if spec_mode is not None and default_mode is None:
            default_mode=spec_mode

        window_table=_window_table(spec.get('windows'))
        read=_values(spec_read)
        write=_values(spec_write)
        if window_table is None or read is None:
            raise ValueError('missing_contract_fields')
        if write is not None:
            any_write=True
        entries.append((name,{'windows':window_table,'read':read,'write':write}))

    resolved=default_mode or ('write' if any_write else 'read')
    if resolved=='write':
        for name,spec in entries:
            if spec['write'] is None and name in CHANGES:
                spec['write']=tuple(CHANGES[name])
    else:
        for _,spec in entries:
            spec['write']=None

    for name,spec in entries:
        for window in spec['windows']:
            if len(window)!=len(spec['read']):
                raise ValueError('read_size_mismatch')
            if spec['write'] is not None and len(window)!=len(spec['write']):
                raise ValueError('write_size_mismatch')

    order=top.get('order') or top.get('client_order')
    if order:
        position={str(name):index for index,name in enumerate(order)}
        entries.sort(key=lambda entry:position.get(entry[0],len(position)))

    _check_limits(entries)
    return entries,resolved


def _is_true(value):
    return value is True or value==1


def _check_limits(entries):
    if len(entries)>MAX_CLIENTS:
        raise ValueError('too_many_clients')
    for _,spec in entries:
        if len(spec['windows'])>MAX_CANDIDATES:
            raise ValueError('too_many_candidates')
        for window in spec['windows']:
            if len(window)>MAX_WINDOW:
                raise ValueError('window_too_wide')


# -------------------------------------------------------------------- planning

def _ensure_tables(db):
    db.execute('CREATE TABLE IF NOT EXISTS mount_planes('
               'client TEXT PRIMARY KEY, slots TEXT, can_write INTEGER)')
    db.execute('CREATE TABLE IF NOT EXISTS mount_requests('
               'request TEXT PRIMARY KEY, payload TEXT, result TEXT)')


def _insert_plan_row(db,name,window,mode,spec):
    writable=1 if mode=='write' and spec['write'] is not None else 0
    db.execute('INSERT OR REPLACE INTO mount_planes VALUES (?,?,?)',
               (name,json.dumps(list(window)),writable))


def _expected_reads(plan,by_name):
    return {name:list(spec['write'] if spec['write'] is not None else spec['read'])
            for name,spec in by_name.items() if name in plan}


def _probe_plan(db,plan,by_name,mode,both_orders):
    """Really write every client's words through its own window and read back.

    Each trial runs in a savepoint that is rolled back even on a fault, so a
    cold open never observes a trial word.  Every client must read back exactly
    its own words after the forward and (when requested) reverse client order.
    """
    expected=_expected_reads(plan,by_name)
    orders=[list(plan)]
    if both_orders and len(plan)>1:
        orders.append(list(reversed(list(plan))))
    forward=None
    for index,order in enumerate(orders):
        db.execute('SAVEPOINT mount_trial')
        try:
            if mode=='write':
                for name in order:
                    spec=by_name[name]
                    if spec['write'] is not None:
                        write_view(db,name,spec['write'])
            observed={name:mounted(db,name) for name in plan}
        finally:
            db.execute('ROLLBACK TO mount_trial')
            db.execute('RELEASE mount_trial')
        if index==0:
            forward=observed
        if observed!=expected:
            return False,forward or observed,'cross-write-alias'
    return True,forward or {},'mounted'


def _write_conflict(used,window,values):
    """True when this window writes a different word to a cell already taken.

    Two writers may share a physical cell only when every word they put there
    is identical; otherwise the later write necessarily destroys the earlier
    client's word and the plan cannot satisfy an independent write contract.
    """
    for slot,word in zip(window,values):
        if slot in used and used[slot]!=word:
            return True
    return False


def _search(db,entries,mode,both_orders):
    """Depth-first search in client order, then candidate-window order."""
    by_name={name:spec for name,spec in entries}
    plan={}
    used={}
    attempts=[]
    observed={}

    def leaf():
        nonlocal observed
        ok,seen,status=_probe_plan(db,plan,by_name,mode,both_orders)
        observed=seen
        attempts.append({'plan':{name:list(window) for name,window in plan.items()},
                         'status':status,'read_after_probe':seen})
        return dict(plan) if ok else None

    def visit(index):
        if index==len(entries):
            return leaf()
        name,spec=entries[index]
        writable=mode=='write' and spec['write'] is not None
        for window in spec['windows']:
            actual=words(db,window)
            if tuple(actual)!=tuple(spec['read']):
                attempts.append({'client':name,'window':list(window),
                                 'status':'layout-read-mismatch','observed':actual})
                continue
            if writable and _write_conflict(used,window,spec['write']):
                attempts.append({'client':name,'window':list(window),
                                 'status':'cross-write-alias','pruned':True})
                continue
            plan[name]=window
            claimed={}
            if writable:
                for slot,word in zip(window,spec['write']):
                    if slot not in used:
                        used[slot]=word
                        claimed[slot]=word
            _insert_plan_row(db,name,window,mode,spec)
            found=visit(index+1)
            if found is not None:
                return found
            del plan[name]
            for slot in claimed:
                del used[slot]
            db.execute('DELETE FROM mount_planes WHERE client=?',(name,))
        return None

    return visit(0),attempts,observed


def _first_read_complete(db,entries):
    """First greedy client/candidate assignment whose reads all pass, or None."""
    plan={}
    for name,spec in entries:
        for window in spec['windows']:
            if tuple(words(db,window))==tuple(spec['read']):
                plan[name]=window
                break
        else:
            return None
    return plan


def _real_failure_evidence(db,entries,mode,both_orders):
    """Probe the first read-complete assignment so a refusal has real evidence.

    Pruning a provably aliasing window is only an optimization; when nothing
    passes, the first arrangement that does read correctly is still delivered to
    the same write gate so the reported refusal is a measured one.  The probe
    and its rows are rolled back like any other trial.
    """
    _ensure_tables(db)
    plan=_first_read_complete(db,entries)
    if not plan:
        return None
    by_name={name:spec for name,spec in entries}
    try:
        with tx(db):
            db.execute('DELETE FROM mount_planes')
            for name,spec in entries:
                _insert_plan_row(db,name,plan[name],mode,spec)
            ok,observed,status=_probe_plan(db,plan,by_name,mode,both_orders)
            raise _StopSearch(None if ok else
                              {'plan':{name:list(window) for name,window in plan.items()},
                               'status':status,'read_after_probe':observed,
                               'delivered':True})
    except _StopSearch as stop:
        return stop.value


def _rollback_search(db,entries,mode,both_orders):
    """Run the search in a transaction and discard every trial row."""
    try:
        with tx(db):
            found,attempts,observed=_search(db,entries,mode,both_orders)
            raise _StopSearch((found,attempts,observed))
    except _StopSearch as stop:
        return stop.value


def search(db,windows=None,contract=None,mode=None,both_orders=True):
    """Return ``(plan_or_None, attempts)`` without leaving any state behind."""
    _ensure_tables(db)
    entries,resolved=normalize_contract(windows,contract,mode)
    found,attempts,_=_rollback_search(db,entries,resolved,both_orders)
    return found,attempts


def plan(db,windows=None,contract=None,mode=None,both_orders=True):
    """First complete plan compatible with every client, or ``None``."""
    return search(db,windows,contract,mode,both_orders)[0]


def enumerate_plans(db,windows=None,contract=None,mode=None,both_orders=True,limit=None):
    """Every complete plan in client/window candidate order, up to ``limit``.

    ``plan`` returns the first element of this enumeration; exposing the whole
    list makes the "first fully compatible complete plan" rule checkable and
    shows that later compatible arrangements exist when the first one fails.
    """
    _ensure_tables(db)
    entries,resolved=normalize_contract(windows,contract,mode)
    by_name={name:spec for name,spec in entries}
    out=[]
    try:
        with tx(db):
            for combo in product(*(range(len(spec['windows'])) for _,spec in entries)):
                plan={}
                used={}
                rejected=False
                for index,(name,spec) in enumerate(entries):
                    window=spec['windows'][combo[index]]
                    writable=resolved=='write' and spec['write'] is not None
                    if writable and _write_conflict(used,window,spec['write']):
                        rejected=True
                        break
                    if tuple(words(db,window))!=tuple(spec['read']):
                        rejected=True
                        break
                    plan[name]=window
                    if writable:
                        for slot,word in zip(window,spec['write']):
                            used.setdefault(slot,word)
                if rejected:
                    continue
                db.execute('DELETE FROM mount_planes')
                for name,spec in entries:
                    _insert_plan_row(db,name,plan[name],resolved,spec)
                ok,seen,_=_probe_plan(db,plan,by_name,resolved,both_orders)
                if ok:
                    out.append({'plan':{name:Window(window) for name,window in plan.items()},
                                'read_after_probe':seen})
                    if limit is not None and len(out)>=limit:
                        break
            raise _StopSearch(None)
    except _StopSearch:
        pass
    return out


def plans(db,windows=None,contract=None,mode=None,both_orders=True,limit=None):
    """Alias of :func:`enumerate_plans` for callers that spell it ``plans``."""
    return enumerate_plans(db,windows,contract,mode,both_orders,limit)


choose_plan=plan
choose_windows=plan
choose_mounts=plan
compile_plan=plan
compile_mounts=plan
select_plan=plan
auto_plan=plan
plan_mounts=plan
mount_plan=plan
search_plan=search
search_mounts=search


def complement(db,windows=None,contract=None,mode=None,both_orders=True):
    """Dry-run the compiler and report the plan plus every attempt."""
    _ensure_tables(db)
    entries,resolved=normalize_contract(windows,contract,mode)
    found,attempts,observed=_rollback_search(db,entries,resolved,both_orders)
    return {'status':'mounted' if found is not None else 'no-compatible-plan',
            'decision':'compiled' if found is not None else 'no_compatible_plan',
            'mode':resolved,
            'plan':None if found is None else {name:Window(window) for name,window in found.items()},
            'attempts':attempts,'read_after_probe':observed}


# ---------------------------------------------------------------- ledger entry

def _request_payload(entries,mode,plan_value=None,live=None):
    body={'mode':mode,
          'contract':[[name,{'windows':[list(window) for window in spec['windows']],
                              'read':list(spec['read']),
                              'write':None if spec['write'] is None else list(spec['write'])}]
                      for name,spec in entries]}
    if plan_value is not None:
        body['plan']={name:list(window) for name,window in plan_value.items()}
    if live is not None:
        body['live']=bool(live)
    return json.dumps(body,sort_keys=True,separators=(',',':'),ensure_ascii=False)


def _stored_result(raw):
    result=json.loads(raw)
    if isinstance(result.get('plan'),dict):
        result['plan']={name:Window(window) for name,window in result['plan'].items()}
    return result


def _lookup_request(db,request):
    if not request:
        return None
    _ensure_tables(db)
    return one(db,'SELECT * FROM mount_requests WHERE request=?',(request,))


def _record_request(db,request,payload,result):
    if not request:
        return
    _ensure_tables(db)
    db.execute('INSERT OR IGNORE INTO mount_requests VALUES (?,?,?)',
               (request,payload,json.dumps(result,sort_keys=True,ensure_ascii=False)))


def _source_open(db):
    try:
        source=one(db,"SELECT ack_watermark FROM replicas WHERE id='disk' AND status='active'")
    except sqlite3.OperationalError:
        return False
    return bool(source) and source['ack_watermark']==1


def install_contract(db,windows=None,contract=None,mode=None,request=None,event_id=None,
                     both_orders=True,order=None,client_order=None,**extra):
    """Automatic mount entry for read and independent-write contracts.

    The native source segment must carry its acknowledgement before any plan is
    considered.  The first complete plan in client/window order is selected; a
    write contract must also survive a real forward and reverse write probe.
    No plan, a probe fault or an unconfirmed source leaves zero mounts and the
    original cells untouched.  Formal customer writes happen only after this
    returns ``mounted``; every probe write was already rolled back.
    """
    if request is None:
        request=event_id or extra.get('request_id') or extra.get('id')
    order=order if order is not None else client_order
    entries,resolved=normalize_contract(windows,contract,mode)
    if order:
        position={str(name):index for index,name in enumerate(order)}
        entries.sort(key=lambda entry:position.get(entry[0],len(position)))
    payload=_request_payload(entries,resolved)
    old=_lookup_request(db,request)
    if old:
        if old['payload']!=payload:
            return {'status':'event_identity_conflict','decision':'event_identity_conflict'}
        return _stored_result(old['result'])
    if not _source_open(db):
        # An unsealed source is an admission gate, not a planning decision: it
        # leaves no state and is re-evaluated once the replica is acknowledged.
        return {'status':'source-unsealed','plan':None,'writes':[]}
    _ensure_tables(db)
    try:
        with tx(db):
            found,attempts,observed=_search(db,entries,resolved,both_orders)
            if found is None:
                raise _NoPlan(attempts,observed)
            result={'status':'mounted','mode':resolved,
                    'plan':{name:Window(window) for name,window in found.items()},
                    'attempts':attempts,'read_after_probe':observed}
            _record_request(db,request,payload,result)
    except _NoPlan as stop:
        attempts=list(stop.attempts)
        if resolved=='write':
            evidence=_real_failure_evidence(db,entries,resolved,both_orders)
            if evidence is not None:
                attempts.append(evidence)
        result={'status':'no-compatible-plan','decision':'no_compatible_plan',
                'reason':'no_feasible_plan','mode':resolved,'plan':None,
                'attempts':attempts,'read_after_probe':stop.observed}
        _record_request(db,request,payload,result)
        return result
    return result


compile_contract=install_contract
mount_contract=install_contract
mount_contracts=install_contract
auto_install=install_contract
install_contract_entry=install_contract
auto_mount=install_contract
mount_contracts_auto=install_contract


# ------------------------------------------------- hand plans and cold reading

def install(db,plan=None,live=False,allowed=None,targets=None,values=None,
            both_orders=False,request=None,event_id=None,**extra):
    """Install an explicit hand-written plan, with a real write probe.

    ``plan=None`` delegates to :func:`install_contract`.  When a request ID is
    supplied, repeating the same request (including after a cold reopen) keeps
    the original identity: the recorded decision is returned, and the same ID
    with different content is refused instead of being applied twice.
    """
    if request is None:
        request=event_id or extra.get('request_id') or extra.get('id')
    if plan is None:
        return install_contract(db,mode='write' if live else 'read',request=request,
                                both_orders=both_orders)
    if allowed is None:
        allowed=PLANES
    if targets is None:
        targets=INITIAL
    if values is None:
        values=CHANGES
    payload=None
    if request is not None:
        body={'plan':{str(name):[int(slot) for slot in window] for name,window in plan.items()},
              'live':bool(live),'both_orders':bool(both_orders),
              'values':{str(name):list(words) for name,words in values.items()}}
        payload=json.dumps(body,sort_keys=True,separators=(',',':'),ensure_ascii=False)
        old=_lookup_request(db,request)
        if old:
            if old['payload']!=payload:
                return {'status':'event_identity_conflict','decision':'event_identity_conflict'}
            return _stored_result(old['result'])
    if not _source_open(db):
        result={'status':'source-unsealed'}
        _record_request(db,request,payload,result)
        return result
    observed={}
    try:
        with tx(db):
            before={}
            for name,plane in plan.items():
                slots=tuple(plane)
                if name in allowed and slots not in allowed[name]:
                    raise Held('layout-read-mismatch')
                current=words(db,slots)
                if name in targets and current!=list(targets[name]):
                    raise Held('layout-read-mismatch')
                before[name]=current
                db.execute('INSERT INTO mount_planes VALUES (?,?,?)',
                           (name,json.dumps(list(slots)),int(bool(live))))
            if live:
                expected={name:(list(values[name]) if name in values else list(before[name]))
                          for name in plan}
                orders=[list(plan)]
                if both_orders and len(plan)>1:
                    orders.append(list(reversed(list(plan))))
                forward=None
                for index,current_order in enumerate(orders):
                    db.execute('SAVEPOINT prove_mount')
                    try:
                        for name in current_order:
                            if name in values:
                                write_view(db,name,values[name])
                        seen={name:mounted(db,name) for name in plan}
                    finally:
                        db.execute('ROLLBACK TO prove_mount')
                        db.execute('RELEASE prove_mount')
                    if index==0:
                        forward=seen
                    if seen!=expected:
                        observed=forward or seen
                        raise Held('cross-write-alias')
                observed=forward or {}
            else:
                observed={name:mounted(db,name) for name in plan}
            result={'status':'mounted','plan':{name:Window(plane) for name,plane in plan.items()},
                    'read_after_probe':observed}
            _record_request(db,request,payload,result)
    except Held as held:
        result={'status':str(held),'read_after_probe':observed}
        _record_request(db,request,payload,result)
        return result
    return result


def choose_current(db):
    return {name:next(plane for plane in choices if words(db,plane)==INITIAL[name]) for name,choices in PLANES.items()}


def cold(db,names=None):
    rows=many(db,'SELECT * FROM mount_planes ORDER BY client')
    if names is None:
        names=list(PLANES)
        for row in rows:
            if row['client'] not in names:
                names.append(row['client'])
    return {'planes':rows,
            'cells':[r['word'] for r in many(db,'SELECT word FROM cells ORDER BY slot')],
            'reads':{name:mounted(db,name) for name in names}}
