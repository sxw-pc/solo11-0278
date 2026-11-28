"""Install a handsigned dial program only after native ordered receipt checks."""
import json
from pathlib import Path

from .receipt_rotor import clock


def reopen(path, tracks, prior):
    program = json.loads(path.read_text(encoding='utf-8'))
    return clock(tracks, prior, program['start'], program['step'])


def publish(path, program, tracks, prior, before):
    pending = Path(str(path) + '.pending')
    try:
        pending.write_text(json.dumps(program), encoding='utf-8')
        tape = reopen(pending, tracks, prior)
        positions = {row[0]: index for index, row in enumerate(tape)}
        if any(left not in positions or right not in positions or
               positions[left] >= positions[right] for left, right in before):
            raise ValueError('receiver-order-denied')
        pending.replace(path)
        return tape
    finally:
        pending.unlink(missing_ok=True)
