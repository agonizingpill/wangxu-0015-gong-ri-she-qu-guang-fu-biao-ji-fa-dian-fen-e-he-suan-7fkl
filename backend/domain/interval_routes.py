"""Report hourly readings and join direct observations to persisted estimates."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import accounting_period, interval_metering
from domain.branch_registry import Code

router = APIRouter(prefix="/periods/{code}/intervals", tags=["Hourly interval ledger"])


@router.get("")
def intervals(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        accounting_period.fetch(conn, code)
        rows = conn.execute(
            "SELECT i.*, e.generated_wh AS estimated_wh, e.status AS estimate_status, "
            "e.feature_set AS estimate_feature_set, e.suspended_reason "
            "FROM generation_intervals i "
            "LEFT JOIN gap_estimates e USING(period_code, slot) WHERE i.period_code=%s ORDER BY i.slot",
            (code,),
        ).fetchall()
    return {"intervals": rows}


@router.post("", status_code=201)
def record(code: Code, data: interval_metering.HourlyReading, _user=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        period = accounting_period.fetch(conn, code, change=True)
        return interval_metering.record(conn, period, data)
