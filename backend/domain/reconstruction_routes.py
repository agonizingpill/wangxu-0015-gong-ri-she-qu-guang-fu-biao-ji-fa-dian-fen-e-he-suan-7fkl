"""Schedule and inspect robust reconstruction of a previously recorded gap."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from core.errors import DomainError
from domain import accounting_period, gap_estimation
from domain.branch_registry import Code

router = APIRouter(prefix="/periods/{code}/intervals/{slot}/estimate", tags=["Telemetry gap reconstruction"])


@router.post("", status_code=202)
def schedule(code: Code, slot: int, _user=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        period = accounting_period.fetch(conn, code, change=True)
        return gap_estimation.schedule(conn, period, slot)


@router.get("")
def inspect(code: Code, slot: int, _user=Depends(allow())):
    with transaction() as conn:
        period = accounting_period.fetch(conn, code)
        accounting_period.require_slot(period, slot)
        row = conn.execute(
            "SELECT * FROM gap_estimates WHERE period_code=%s AND slot=%s", (code, slot)
        ).fetchone()
    if row is None:
        raise DomainError(404, "No estimate exists for this hour")
    return row
