"""Reconcile cumulative counter readings and a separate reference measurement for each hour."""
from enum import StrEnum

from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import accounting_period, branch_registry, switch_evidence


class LightRegime(StrEnum):
    diffuse = "diffuse"
    direct = "direct"


class HourlyReading(BaseModel):
    slot: branch_registry.Slot
    irradiation_wm2: int = Field(ge=0, le=2000, strict=True)
    reference_wh: int = Field(ge=0, le=100_000_000, strict=True)
    regime: LightRegime
    first_meter: branch_registry.Code
    last_meter: branch_registry.Code
    opening_wh: branch_registry.Counter | None = None
    closing_wh: branch_registry.Counter | None = None


def delta(conn, period, data):
    swap = switch_evidence.at_slot(conn, period["code"], data.slot)
    if (data.opening_wh is None) != (data.closing_wh is None):
        raise DomainError(422, "Supply both hour-boundary readings or omit both for a telemetry gap")
    if swap:
        if swap["verified_by"] is None or data.opening_wh is None:
            raise DomainError(409, "Swap hours need signed old-final/new-opening readings and measured boundaries")
        if (data.first_meter, data.last_meter) != (swap["old_meter"], swap["new_meter"]):
            raise DomainError(409, "The swap hour must start on the outgoing and finish on the incoming meter")
        outgoing = swap["old_final_wh"] - data.opening_wh
        incoming = data.closing_wh - swap["new_opening_wh"]
        if min(outgoing, incoming) < 0:
            raise DomainError(409, "A segment reverses its own meter counter at changeover")
        return "swap", outgoing + incoming

    active = switch_evidence.expected_meter(conn, period, data.slot)
    if (data.first_meter, data.last_meter) != (active, active):
        raise DomainError(409, "Reading does not match the installed meter for this hour")
    if data.opening_wh is None:
        return "missing", None
    difference = data.closing_wh - data.opening_wh
    if difference < 0:
        raise DomainError(409, "Meter counter reverses without a signed swap")
    return "normal", difference


def validate_continuity(conn, period_code, data):
    before, after = data.slot - 1, data.slot + 1
    rows = conn.execute(
        "SELECT slot,first_meter,last_meter,opening_wh,closing_wh FROM generation_intervals "
        "WHERE period_code=%s AND slot IN (%s,%s) AND source<>'missing'",
        (period_code, before, after),
    ).fetchall()
    for row in rows:
        if row["slot"] == before and (row["last_meter"], row["closing_wh"]) != (
            data.first_meter, data.opening_wh
        ):
            raise DomainError(409, "Opening counter disagrees with the previous measured hour")
        if row["slot"] == after and (data.last_meter, data.closing_wh) != (
            row["first_meter"], row["opening_wh"]
        ):
            raise DomainError(409, "Closing counter disagrees with the next measured hour")


def record(conn, period, data):
    accounting_period.require_slot(period, data.slot)
    branch = branch_registry.fetch(conn, period["branch_code"])
    reference = branch_registry.fetch(conn, branch["reference_branch"])
    if data.reference_wh > reference["rated_hour_wh"]:
        raise DomainError(409, "Reference energy exceeds the comparison feeder capacity")
    source, output = delta(conn, period, data)
    if output is not None:
        if output > branch["rated_hour_wh"]:
            raise DomainError(409, "Generated watt-hours exceed the branch capacity")
        validate_continuity(conn, period["code"], data)
    return conn.execute(
        "INSERT INTO generation_intervals(period_code,slot,irradiation_wm2,reference_wh,regime,source,"
        "first_meter,last_meter,opening_wh,closing_wh,generated_wh) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
        "RETURNING *",
        (period["code"], data.slot, data.irradiation_wm2, data.reference_wh, data.regime.value, source,
         data.first_meter, data.last_meter, data.opening_wh, data.closing_wh, output),
    ).fetchone()
