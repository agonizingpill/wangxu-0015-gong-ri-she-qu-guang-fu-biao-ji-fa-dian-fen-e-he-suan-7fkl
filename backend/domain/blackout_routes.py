"""Register and inspect UTC windows whose shared reference-feeder readings are untrustworthy."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import reference_trust
from domain.branch_registry import Code

router = APIRouter(prefix="/reference-blackouts", tags=["Reference feeder disqualification"])


@router.get("")
def list_blackouts(reference_branch: Code | None = None, _user=Depends(allow())):
    with transaction() as conn:
        return {"blackouts": reference_trust.list_blackouts(conn, reference_branch)}


@router.post("", status_code=201)
def register(data: reference_trust.BlackoutRegistration, user=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        blackout = reference_trust.register_blackout(conn, data, user["username"])
        return blackout
