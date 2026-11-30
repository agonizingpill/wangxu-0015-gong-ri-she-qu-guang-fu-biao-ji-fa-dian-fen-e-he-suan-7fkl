"""Identify a shared generation branch and its independently metered reference feeder."""
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints

from core.errors import DomainError

Code = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{2,35}$")]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=100)]
Counter = Annotated[int, Field(ge=0, le=10**13, strict=True)]
Slot = Annotated[int, Field(ge=0, le=743, strict=True)]


class BranchRegister(BaseModel):
    code: Code
    label: Label
    reference_branch: Code | None = None
    rated_hour_wh: int = Field(ge=1, le=100_000_000, strict=True)


def fetch(conn, code, *, lock=False):
    suffix = " FOR UPDATE" if lock else ""
    row = conn.execute("SELECT * FROM power_branches WHERE code=%s" + suffix, (code,)).fetchone()
    if row is None:
        raise DomainError(404, "Generation branch does not exist")
    return row


def register(conn, data):
    if data.reference_branch is not None:
        reference = fetch(conn, data.reference_branch)
        if reference["reference_branch"] is not None:
            raise DomainError(409, "Reference generation requires an independently metered comparison branch")
    return conn.execute(
        "INSERT INTO power_branches(code,label,reference_branch,rated_hour_wh) VALUES (%s,%s,%s,%s) RETURNING *",
        (data.code, data.label, data.reference_branch, data.rated_hour_wh),
    ).fetchone()
