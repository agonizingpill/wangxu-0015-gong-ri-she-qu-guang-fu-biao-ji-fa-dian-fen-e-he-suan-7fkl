"""Branch registry endpoints."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import branch_registry

router = APIRouter(prefix="/branches", tags=["Generation and reference branches"])


@router.get("")
def list_branches(_user=Depends(allow())):
    with transaction() as conn:
        return {"branches": conn.execute("SELECT * FROM power_branches ORDER BY code").fetchall()}


@router.post("", status_code=201)
def register(data: branch_registry.BranchRegister, _user=Depends(allow("admin"))):
    with transaction() as conn:
        return branch_registry.register(conn, data)
