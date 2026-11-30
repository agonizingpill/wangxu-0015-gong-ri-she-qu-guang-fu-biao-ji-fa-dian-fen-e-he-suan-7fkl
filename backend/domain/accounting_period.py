"""Define a non-overlapping run of UTC hourly slots and guard its closing state."""
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, Field

from core.errors import DomainError
from domain import branch_registry


class PeriodOpen(BaseModel):
    code: branch_registry.Code
    branch_code: branch_registry.Code
    first_meter_serial: branch_registry.Code
    starts_at: datetime
    slots: int = Field(ge=1, le=744, strict=True)


def open_period(conn, data):
    branch = branch_registry.fetch(conn, data.branch_code, lock=True)
    if branch["reference_branch"] is None:
        raise DomainError(409, "Only generation branches with a separate reference branch open share periods")
    if data.starts_at.utcoffset() != timedelta(0) or any(
        (data.starts_at.minute, data.starts_at.second, data.starts_at.microsecond)
    ):
        raise DomainError(422, "Start an accounting period at a whole UTC hour")
    start = data.starts_at.astimezone(timezone.utc)
    end = start + timedelta(hours=data.slots)
    overlap = conn.execute(
        "SELECT 1 FROM generation_periods WHERE branch_code=%s AND starts_at<%s "
        "AND starts_at + slots * interval '1 hour'>%s LIMIT 1",
        (data.branch_code, end, start),
    ).fetchone()
    if overlap:
        raise DomainError(409, "An accounting period for this branch already covers the requested hours")
    return conn.execute(
        "INSERT INTO generation_periods(code, branch_code, first_meter_serial, starts_at, slots) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (data.code, data.branch_code, data.first_meter_serial, start, data.slots),
    ).fetchone()


def fetch(conn, code, *, change=False):
    lock = "FOR UPDATE" if change else "FOR SHARE"
    row = conn.execute(f"SELECT * FROM generation_periods WHERE code=%s {lock}", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Generation period does not exist")
    if change and row["status"] != "collecting":
        raise DomainError(409, "Allocation period is closed")
    return row


def require_slot(period, slot):
    if not 0 <= slot < period["slots"]:
        raise DomainError(422, "Slot falls outside the generation period")
