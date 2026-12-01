"""Derive the exact sum of missing hours when surrounding meter counters survived."""
from itertools import groupby

from core.errors import DomainError


def identify(intervals, capacity_wh):
    by_slot = {row["slot"]: row for row in intervals}
    missing = sorted(row["slot"] for row in intervals if row["source"] == "missing")
    results = []
    for _, contiguous in groupby(enumerate(missing), key=lambda pair: pair[1] - pair[0]):
        slots = [slot for _, slot in contiguous]
        first, last = slots[0], slots[-1]
        left, right = by_slot.get(first - 1), by_slot.get(last + 1)
        if left is None or right is None:
            continue
        if left["closing_wh"] is None or right["opening_wh"] is None:
            continue
        meter = by_slot[first]["first_meter"]
        if left["last_meter"] != meter or right["first_meter"] != meter:
            continue
        delta = right["opening_wh"] - left["closing_wh"]
        if not 0 <= delta <= capacity_wh * len(slots):
            raise DomainError(409, "Cumulative meter counter bridge contradicts the physical generation capacity")
        # A zero counter delta carries no measured energy for the gap; such an hour must
        # keep its model estimate instead of being sealed as a meter bridge.
        if delta == 0:
            continue
        results.append({"first_slot": first, "last_slot": last, "meter_serial": meter, "generated_wh": delta})
    return results
