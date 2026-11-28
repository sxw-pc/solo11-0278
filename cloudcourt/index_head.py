"""Read small local maintenance indexes that ship with a volume image."""
from pathlib import Path
from struct import Struct

RECORD = Struct('B b B')
EMPTY, STOP, RELATIVE, ABSOLUTE, RESERVED = range(5)


def cold_walk(path, entry, *, relative_only):
    raw = Path(path).read_bytes()
    if len(raw) % RECORD.size:
        raise ValueError('partial-record')
    values = []
    visited = set()
    slot = entry
    while 0 <= slot < len(raw) // RECORD.size and slot not in visited:
        visited.add(slot)
        mode, operand, value = RECORD.unpack_from(raw, slot * RECORD.size)
        if mode == RELATIVE:
            if not -1 <= operand <= 1 or operand == 0:
                raise ValueError('short-link-outside-range')
            next_slot = slot + operand
        elif mode == ABSOLUTE and not relative_only:
            next_slot = operand
        elif mode == STOP:
            return values + [[slot, value]]
        else:
            raise ValueError('unreadable-record')
        values.append([slot, value])
        slot = next_slot
    raise ValueError('invalid-link-path')
