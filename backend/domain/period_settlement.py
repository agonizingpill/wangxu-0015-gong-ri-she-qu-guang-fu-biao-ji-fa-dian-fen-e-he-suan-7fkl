"""Close complete kWh records and issue immutable energy allocations in one transaction."""
from core.errors import DomainError
from domain import branch_registry, meter_bridge, remainder_allocation, share_roll, switch_evidence


def close(conn, period, username):
    code = period["code"]
    if switch_evidence.unverified(conn, code):
        raise DomainError(409, "Period still requires signed dual meter swap readings")
    intervals = conn.execute(
        "SELECT i.slot,i.source,i.first_meter,i.last_meter,i.opening_wh,i.closing_wh,"
        "i.generated_wh AS measured_wh,e.generated_wh AS estimated_wh,"
        "COALESCE(e.status,'active') AS estimate_status "
        "FROM generation_intervals i LEFT JOIN gap_estimates e USING(period_code,slot) "
        "WHERE i.period_code=%s",
        (code,),
    ).fetchall()
    branch = branch_registry.fetch(conn, period["branch_code"])
    bridges = meter_bridge.identify(intervals, branch["rated_hour_wh"])
    bridged_slots = {slot for bridge in bridges for slot in range(bridge["first_slot"], bridge["last_slot"] + 1)}
    suspended = sorted(i["slot"] for i in intervals if i["estimate_status"] == "suspended")
    if suspended:
        raise DomainError(409, f"Estimates are suspended pending irradiation recompute for slots {suspended[:20]}")
    ready = bridged_slots | {
        i["slot"] for i in intervals if i["measured_wh"] is not None or i["estimated_wh"] is not None
    }
    incomplete = sorted(set(range(period["slots"])) - ready)
    if incomplete:
        raise DomainError(409, f"Generation is unresolved for slots {incomplete[:20]}")
    shares = share_roll.list_shares(conn, code)
    if sum(row["basis_points"] for row in shares) != share_roll.FULL_SHARE:
        raise DomainError(409, "Signed share agreements must sum to exactly 10000 basis points")
    estimated = sum(i["estimated_wh"] or 0 for i in intervals if i["slot"] not in bridged_slots)
    bridged = sum(i["generated_wh"] for i in bridges)
    total = estimated + bridged + sum(i["measured_wh"] or 0 for i in intervals)
    conn.execute(
        "INSERT INTO allocation_closures(period_code,total_wh,estimated_wh,bridged_wh,sealed_by) "
        "VALUES (%s,%s,%s,%s,%s)",
        (code, total, estimated, bridged, username),
    )
    for bridge in bridges:
        conn.execute(
            "INSERT INTO allocation_meter_bridges(period_code,first_slot,last_slot,meter_serial,generated_wh) "
            "VALUES (%(code)s,%(first_slot)s,%(last_slot)s,%(meter_serial)s,%(generated_wh)s)",
            {"code": code, **bridge},
        )
    for row in remainder_allocation.distribute_wh(total, shares):
        conn.execute(
            "INSERT INTO allocation_slips(period_code,member_code,basis_points,allocated_wh) VALUES (%s,%s,%s,%s)",
            (code, row["member_code"], row["basis_points"], row["allocated_wh"]),
        )
    conn.execute("UPDATE generation_periods SET status='closed' WHERE code=%s", (code,))
    return read(conn, code)


def read(conn, code):
    closure = conn.execute("SELECT * FROM allocation_closures WHERE period_code=%s", (code,)).fetchone()
    if closure is None:
        raise DomainError(404, "Generation allocations have not been sealed")
    slips = conn.execute(
        "SELECT * FROM allocation_slips WHERE period_code=%s ORDER BY member_code", (code,)
    ).fetchall()
    bridges = conn.execute(
        "SELECT first_slot,last_slot,meter_serial,generated_wh FROM allocation_meter_bridges "
        "WHERE period_code=%s ORDER BY first_slot", (code,)
    ).fetchall()
    return {"closure": closure, "allocations": slips, "meter_bridges": bridges}
