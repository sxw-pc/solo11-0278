"""Shared read-out dial on two fixed replica work tracks."""


def clock(tracks, prior, start, step):
    if len(tracks) != 2 or not tracks[0] or len(tracks[0]) != len(tracks[1]):
        raise ValueError('unequal-tracks')
    width = len(tracks[0])
    if not 0 <= start < width or step not in (-1, 1):
        raise ValueError('invalid-dial')
    inventory = {page for track in tracks for page, _ in track}
    if len(inventory) != 2 * width or not set(prior) <= inventory:
        raise ValueError('invalid-receipts')
    emitted = []
    for tick in range(width):
        column = (start + step * tick) % width
        for rail, track in enumerate(tracks):
            page, value = track[column]
            if page not in prior:
                emitted.append([page, value, tick, rail])
    return emitted
