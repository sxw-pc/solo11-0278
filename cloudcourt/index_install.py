"""Write and validate a caller's manual physical relocation map."""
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


def install(path, records, placement, span, reserved, *, relative_only, entries):
    path = Path(path)
    data = encode(records, placement, span, reserved, relative_only=relative_only)
    with TemporaryDirectory(dir=path.parent) as directory:
        trial = Path(directory) / 'trial.img'
        trial.write_bytes(data)
        for entry, expected in entries.items():
            trace = cold_walk(trial, placement[entry], relative_only=relative_only)
            if [value for _, value in trace] != expected:
                raise ValueError('wrong-index-values')
        trial.replace(path)


def current(records, span, reserved):
    return dict(zip(sorted(records), (slot for slot in range(span) if slot not in reserved)))
