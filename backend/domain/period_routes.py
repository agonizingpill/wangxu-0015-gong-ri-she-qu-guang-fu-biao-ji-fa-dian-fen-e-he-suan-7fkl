"""Open and inspect accounting windows for metered energy."""
from fastapi import APIRouter, Depends, Query

from core.access import allow
from core.db import transaction
from domain import accounting_period
from domain.branch_registry import Code

router = APIRouter(prefix="/periods", tags=["Allocation periods"])


@router.get("")
def list_periods(limit: int = Query(100, ge=1, le=200), _user=Depends(allow())):
    with transaction() as conn:
        rows = conn.execute("SELECT * FROM generation_periods ORDER BY starts_at DESC, code LIMIT %s", (limit,))
        return {"periods": rows.fetchall()}


@router.post("", status_code=201)
def open_period(data: accounting_period.PeriodOpen, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return accounting_period.open_period(conn, data)


@router.get("/{code}")
def inspect_period(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        return accounting_period.fetch(conn, code)
