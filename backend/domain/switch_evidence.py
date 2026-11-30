"""Capture the old meter's final counter and its replacement's first counter."""
from pydantic import BaseModel

from core.errors import DomainError
from domain import accounting_period
from domain.branch_registry import Code, Counter, Slot


class SwapPlan(BaseModel):
    slot: Slot
    new_meter: Code


class SwapReadings(BaseModel):
    old_meter: Code
    old_final_wh: Counter
    new_meter: Code
    new_opening_wh: Counter
    work_order: Code


def expected_meter(conn, period, slot):
    earlier = conn.execute(
        "SELECT new_meter FROM meter_swaps WHERE period_code=%s AND slot<%s ORDER BY slot DESC LIMIT 1",
        (period["code"], slot),
    ).fetchone()
    return earlier["new_meter"] if earlier else period["first_meter_serial"]


def plan(conn, period, data):
    accounting_period.require_slot(period, data.slot)
    occupied = conn.execute(
        "SELECT 1 FROM generation_intervals WHERE period_code=%s AND slot>=%s "
        "UNION ALL SELECT 1 FROM meter_swaps WHERE period_code=%s AND slot>=%s LIMIT 1",
        (period["code"], data.slot, period["code"], data.slot),
    ).fetchone()
    if occupied:
        raise DomainError(409, "Place a swap before reporting later measurements or another changeover")
    if data.new_meter == period["first_meter_serial"]:
        raise DomainError(409, "Cannot reuse a previous meter in the same period")
    old = expected_meter(conn, period, data.slot)
    return conn.execute(
        "INSERT INTO meter_swaps(period_code,slot,old_meter,new_meter) VALUES (%s,%s,%s,%s) RETURNING *",
        (period["code"], data.slot, old, data.new_meter),
    ).fetchone()


def at_slot(conn, code, slot):
    return conn.execute("SELECT * FROM meter_swaps WHERE period_code=%s AND slot=%s", (code, slot)).fetchone()


def witness(conn, period, slot, data, actor):
    accounting_period.require_slot(period, slot)
    swap = at_slot(conn, period["code"], slot)
    if swap is None:
        raise DomainError(404, "No meter replacement scheduled in this slot")
    if swap["verified_by"] is not None:
        raise DomainError(409, "The replacement already has signed counters")
    if (swap["old_meter"], swap["new_meter"]) != (data.old_meter, data.new_meter):
        raise DomainError(409, "Both signed meter serials must match the replacement plan")
    neighbors = conn.execute(
        "SELECT slot,opening_wh,closing_wh FROM generation_intervals WHERE period_code=%s "
        "AND slot IN (%s,%s) AND source<>'missing'",
        (period["code"], slot - 1, slot + 1),
    ).fetchall()
    for row in neighbors:
        if row["slot"] < slot and data.old_final_wh < row["closing_wh"]:
            raise DomainError(409, "Old-final counter is lower than the last observed closing counter")
        if row["slot"] > slot and data.new_opening_wh > row["opening_wh"]:
            raise DomainError(409, "New-opening counter is higher than the first later opening counter")
    return conn.execute(
        "UPDATE meter_swaps SET old_final_wh=%s,new_opening_wh=%s,work_order=%s,verified_by=%s "
        "WHERE period_code=%s AND slot=%s RETURNING *",
        (data.old_final_wh, data.new_opening_wh, data.work_order, actor, period["code"], slot),
    ).fetchone()


def unverified(conn, code):
    return [row["slot"] for row in conn.execute(
        "SELECT slot FROM meter_swaps WHERE period_code=%s AND verified_by IS NULL ORDER BY slot", (code,)
    )]
