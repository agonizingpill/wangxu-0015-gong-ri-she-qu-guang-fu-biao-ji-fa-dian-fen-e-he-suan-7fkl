"""Record the basis-point entitlements agreed by community participants."""
from pydantic import BaseModel, Field

from core.errors import DomainError
from domain.branch_registry import Code

FULL_SHARE = 10_000


class ShareAgreement(BaseModel):
    member_code: Code
    agreement_ref: Code
    basis_points: int = Field(ge=1, le=FULL_SHARE, strict=True)


def list_shares(conn, code):
    return conn.execute(
        "SELECT member_code,agreement_ref,basis_points FROM generation_shares WHERE period_code=%s ORDER BY member_code",
        (code,),
    ).fetchall()


def set_share(conn, code, data):
    existing = list_shares(conn, code)
    after = data.basis_points + sum(x["basis_points"] for x in existing if x["member_code"] != data.member_code)
    if after > FULL_SHARE:
        raise DomainError(409, "Agreements would allocate more than 10000 basis points")
    return conn.execute(
        "INSERT INTO generation_shares(period_code,member_code,agreement_ref,basis_points) VALUES (%s,%s,%s,%s) "
        "ON CONFLICT (period_code,member_code) DO UPDATE "
        "SET agreement_ref=EXCLUDED.agreement_ref,basis_points=EXCLUDED.basis_points RETURNING *",
        (code, data.member_code, data.agreement_ref, data.basis_points),
    ).fetchone()
