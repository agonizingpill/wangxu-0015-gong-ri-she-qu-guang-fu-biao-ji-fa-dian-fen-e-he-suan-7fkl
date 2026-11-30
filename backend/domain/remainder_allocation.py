"""Allocate indivisible watt-hours with integer arithmetic and stable remainder ties."""
from domain.share_roll import FULL_SHARE


def distribute_wh(total_wh, shares):
    allocations = []
    remainders = []
    for row in shares:
        wh, residue = divmod(total_wh * row["basis_points"], FULL_SHARE)
        allocations.append({**row, "allocated_wh": wh})
        remainders.append(residue)
    remaining = total_wh - sum(row["allocated_wh"] for row in allocations)
    order = sorted(range(len(shares)), key=lambda i: (-remainders[i], shares[i]["member_code"]))
    for i in order[:remaining]:
        allocations[i]["allocated_wh"] += 1
    return allocations
