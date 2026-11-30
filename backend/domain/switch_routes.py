"""Plan a serial changeover and independently sign both sides of its meter evidence."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import accounting_period, switch_evidence
from domain.branch_registry import Code

router = APIRouter(prefix="/periods/{code}/swaps", tags=["Physical meter swaps"])


@router.get("")
def list_swaps(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        accounting_period.fetch(conn, code)
        rows = conn.execute("SELECT * FROM meter_swaps WHERE period_code=%s ORDER BY slot", (code,))
        return {"swaps": rows.fetchall()}


@router.post("", status_code=201)
def plan(code: Code, data: switch_evidence.SwapPlan, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return switch_evidence.plan(conn, accounting_period.fetch(conn, code, change=True), data)


@router.post("/{slot}/witness")
def witness(code: Code, slot: int, data: switch_evidence.SwapReadings, user=Depends(allow("admin"))):
    with transaction() as conn:
        period = accounting_period.fetch(conn, code, change=True)
        return switch_evidence.witness(conn, period, slot, data, user["username"])
