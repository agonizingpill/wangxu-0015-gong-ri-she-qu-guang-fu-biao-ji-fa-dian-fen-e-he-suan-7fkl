"""Maintain signed entitlement shares, then publish a fixed energy allocation."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import accounting_period, period_settlement, share_roll
from domain.branch_registry import Code

router = APIRouter(prefix="/periods/{code}", tags=["Participant shares and closing"])


@router.get("/shares")
def list_shares(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        accounting_period.fetch(conn, code)
        shares = share_roll.list_shares(conn, code)
        return {"shares": shares, "total_basis_points": sum(row["basis_points"] for row in shares)}


@router.post("/shares")
def maintain_share(code: Code, data: share_roll.ShareAgreement, _user=Depends(allow("admin"))):
    with transaction() as conn:
        accounting_period.fetch(conn, code, change=True)
        return share_roll.set_share(conn, code, data)


@router.post("/close", status_code=201)
def close_period(code: Code, user=Depends(allow("admin"))):
    with transaction() as conn:
        return period_settlement.close(conn, accounting_period.fetch(conn, code, change=True), user["username"])


@router.get("/allocations")
def allocations(code: Code, _user=Depends(allow())):
    with transaction() as conn:
        accounting_period.fetch(conn, code)
        return period_settlement.read(conn, code)
