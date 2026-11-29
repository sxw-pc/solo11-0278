"""Write and validate a physical relocation map, or solve one automatically."""
from pathlib import Path
from tempfile import TemporaryDirectory

from .index_head import ABSOLUTE, EMPTY, RECORD, RELATIVE, RESERVED, STOP, cold_walk


def encode(records, placement, span, reserved, *, relative_only):
    if set(records) != set(placement) or len(set(placement.values())) != len(records):
        raise ValueError('incomplete-or-overlapping-map')
    if any(slot in reserved or not 0 <= slot < span for slot in placement.values()):
        raise ValueError('slot-unavailable')
    image = [RECORD.pack(RESERVED, 0, 197) if slot in reserved else RECORD.pack(EMPTY, 0, 0)
             for slot in range(span)]
    for key, (value, target) in records.items():
        slot = placement[key]
        if target is None:
            mode, operand = STOP, 0
        elif relative_only:
            mode, operand = RELATIVE, placement[target] - slot
        else:
            mode, operand = ABSOLUTE, placement[target]
        image[slot] = RECORD.pack(mode, operand, value)
    return b''.join(image)


def solve(records, span, reserved, *, relative_only, pinned=None):
    """Place every record on a real slot the selected head can actually follow.

    Records are tried in name order on ascending free slots, so the result is
    deterministic.  A short-link head forces every non-terminating branch
    target into a physically adjacent slot; ``pinned`` entries keep the
    physical slot their contract signed.  Returns the placement map, or None
    when the page cannot hold the branch chain under those limits.
    """
    pinned = dict(pinned or {})
    if set(pinned) - set(records):
        raise ValueError('unknown-pinned-record')
    if len(set(pinned.values())) != len(pinned):
        return None
    if any(slot in reserved or not 0 <= slot < span for slot in pinned.values()):
        return None
    names = sorted(records)
    placement = {}
    used = set()

    def fits(name, slot):
        if not relative_only:
            return True
        _, target = records[name]
        if target is not None and target in placement and abs(placement[target] - slot) != 1:
            return False
        return all(other_target != name or other not in placement
                   or abs(slot - placement[other]) == 1
                   for other, (_, other_target) in records.items())

    def place(index):
        if index == len(names):
            return True
        name = names[index]
        if name in pinned:
            candidates = (pinned[name],)
        else:
            candidates = (slot for slot in range(span)
                          if slot not in reserved and slot not in used)
        for slot in candidates:
            if slot in used or slot in reserved or not 0 <= slot < span:
                continue
            if not fits(name, slot):
                continue
            placement[name] = slot
            used.add(slot)
            if place(index + 1):
                return True
            used.discard(slot)
            del placement[name]
        return False

    return placement if place(0) else None


def install(path, records, placement, span, reserved, *, relative_only, entries, pinned=None):
    path = Path(path)
    if set(entries) - set(records):
        raise ValueError('unknown-entry')
    if placement is None:
        placement = solve(records, span, reserved, relative_only=relative_only, pinned=pinned)
        if placement is None:
            raise ValueError('no-placement')
    data = encode(records, placement, span, reserved, relative_only=relative_only)
    with TemporaryDirectory(dir=path.parent) as directory:
        trial = Path(directory) / 'trial.img'
        trial.write_bytes(data)
        for entry, expected in entries.items():
            trace = cold_walk(trial, placement[entry], relative_only=relative_only)
            if [value for _, value in trace] != expected:
                raise ValueError('wrong-index-values')
        trial.replace(path)
    return placement


def current(records, span, reserved):
    return dict(zip(sorted(records), (slot for slot in range(span) if slot not in reserved)))
