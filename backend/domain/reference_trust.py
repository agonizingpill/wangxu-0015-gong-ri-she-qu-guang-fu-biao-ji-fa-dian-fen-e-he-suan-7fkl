"""Register untrustworthy reference-feeder windows and quarantine affected estimates.

A blackout declares one UTC time window of a shared reference feeder unreliable.
Gap estimates keep the exact hours (target and training rows) their model used in
``gap_estimate_sources``. Registering a blackout suspends every still-open estimate
whose basis touches the window, and also estimates whose basis can no longer be
established. Suspended estimates may only be recomputed from irradiation alone.
"""
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel

from core.errors import DomainError
from domain import branch_registry, feature_history, robust_generation
from domain.branch_registry import Code, Label

REASON_BLACKOUT = "blackout_overlap"
REASON_UNVERIFIABLE = "unverifiable_basis"
FEATURE_TWO = "irradiation_reference"
FEATURE_IRRADIANCE = "irradiation_only"


class BlackoutRegistration(BaseModel):
    reference_branch: Code
    starts_at: datetime
    ends_at: datetime
    reason: Label | None = None


def _whole_utc_hour(value: datetime) -> datetime:
    if value.utcoffset() != timedelta(0) or (value.minute, value.second, value.microsecond) != (0, 0, 0):
        raise DomainError(422, "Reference blackout boundaries must be whole UTC hours")
    return value.astimezone(timezone.utc)


def list_blackouts(conn, reference_branch=None):
    if reference_branch is None:
        return conn.execute(
            "SELECT * FROM reference_blackouts ORDER BY starts_at DESC, id DESC"
        ).fetchall()
    return conn.execute(
        "SELECT * FROM reference_blackouts WHERE reference_branch=%s ORDER BY starts_at DESC, id DESC",
        (reference_branch,),
    ).fetchall()


def hours_blacked_out(conn, reference_branch, hours):
    """Return the subset of whole UTC hours covered by a registered blackout."""
    if not hours:
        return set()
    stamps = set(hours)
    rows = conn.execute(
        "SELECT starts_at, ends_at FROM reference_blackouts WHERE reference_branch=%s",
        (reference_branch,),
    ).fetchall()
    tainted = set()
    for hour in stamps:
        for row in rows:
            if row["starts_at"] <= hour < row["ends_at"]:
                tainted.add(hour)
                break
    return tainted


def register_blackout(conn, data, actor):
    branch = branch_registry.fetch(conn, data.reference_branch)
    shared = conn.execute(
        "SELECT 1 FROM power_branches WHERE reference_branch=%s LIMIT 1",
        (data.reference_branch,),
    ).fetchone()
    if shared is None:
        raise DomainError(409, "Only a branch used as a shared reference feeder can be disqualified")
    start = _whole_utc_hour(data.starts_at)
    end = _whole_utc_hour(data.ends_at)
    if end <= start:
        raise DomainError(422, "Blackout end must be later than its start")
    blackout = conn.execute(
        "INSERT INTO reference_blackouts(reference_branch,starts_at,ends_at,reason,registered_by) "
        "VALUES (%s,%s,%s,%s,%s) RETURNING *",
        (data.reference_branch, start, end, data.reason, actor),
    ).fetchone()
    _quarantine(conn, branch, start, end)
    return blackout


def _quarantine(conn, branch, start, end):
    """Suspend open-period estimates whose basis touches the new blackout window."""
    # The blackout is keyed by the shared reference branch; reach the generation
    # branches that rely on it through power_branches.reference_branch.
    candidates = conn.execute(
        "SELECT e.period_code, e.slot, e.feature_set, e.status "
        "FROM gap_estimates e "
        "JOIN generation_periods p ON p.code=e.period_code "
        "JOIN power_branches b ON b.code=p.branch_code "
        "WHERE b.reference_branch=%s AND p.status='collecting' AND e.status='active' "
        "AND e.feature_set=%s FOR UPDATE OF e",
        (branch["code"], FEATURE_TWO),
    ).fetchall()
    for estimate in candidates:
        basis = conn.execute(
            "SELECT observed_at FROM gap_estimate_sources WHERE period_code=%s AND slot=%s",
            (estimate["period_code"], estimate["slot"]),
        ).fetchall()
        if not basis:
            _suspend(conn, estimate, REASON_UNVERIFIABLE)
            continue
        overlaps = conn.execute(
            "SELECT 1 FROM gap_estimate_sources WHERE period_code=%s AND slot=%s "
            "AND observed_at>=%s AND observed_at<%s LIMIT 1",
            (estimate["period_code"], estimate["slot"], start, end),
        ).fetchone()
        if overlaps:
            _suspend(conn, estimate, REASON_BLACKOUT)


def _suspend(conn, estimate, reason):
    conn.execute(
        "UPDATE gap_estimates SET status='suspended', suspended_reason=%s "
        "WHERE period_code=%s AND slot=%s",
        (reason, estimate["period_code"], estimate["slot"]),
    )


def _reference_branch(conn, period):
    branch = branch_registry.fetch(conn, period["branch_code"])
    if branch["reference_branch"] is None:
        raise DomainError(409, "Branch has no shared reference feeder")
    return branch


def target_tainted(conn, period, target):
    """True if the gap's own hour sits inside a blackout of its reference feeder."""
    branch = _reference_branch(conn, period)
    hour = feature_history.observed_at(period, target["slot"])
    return bool(hours_blacked_out(conn, branch["reference_branch"], [hour]))


def basis_tainted(conn, period, target, rows):
    """True if the target hour or any eligible training hour falls in a blackout."""
    branch = _reference_branch(conn, period)
    hours = [feature_history.observed_at(period, target["slot"])]
    hours.extend(row["observed_at"] for row in rows)
    return bool(hours_blacked_out(conn, branch["reference_branch"], hours))


def reference_reconstruction_blocked(conn, period, target):
    """Whether a fresh two-feature fit would consume discredited reference readings."""
    return basis_tainted(conn, period, target, feature_history.samples(conn, period, target))


def _persist_sources(conn, code, slot, period, target, rows):
    conn.execute("DELETE FROM gap_estimate_sources WHERE period_code=%s AND slot=%s", (code, slot))
    conn.execute(
        "INSERT INTO gap_estimate_sources(period_code,slot,source_kind,observed_at,"
        "irradiation_wm2,reference_wh,generated_wh) VALUES (%s,%s,'target',%s,%s,%s,NULL)",
        (code, slot, feature_history.observed_at(period, target["slot"]),
         target["irradiation_wm2"], target["reference_wh"]),
    )
    for row in rows:
        conn.execute(
            "INSERT INTO gap_estimate_sources(period_code,slot,source_kind,observed_at,"
            "irradiation_wm2,reference_wh,generated_wh) VALUES (%s,%s,'training',%s,%s,%s,%s)",
            (code, slot, row["observed_at"],
             row["irradiation_wm2"], row["reference_wh"], row["generated_wh"]),
        )


def _insert_estimate(conn, code, slot, wh, rows, medae, feature_set):
    return conn.execute(
        "INSERT INTO gap_estimates(period_code,slot,generated_wh,training_samples,training_digest,"
        "training_medae_wh,status,feature_set,suspended_reason) "
        "VALUES (%s,%s,%s,%s,%s,%s,'active',%s,NULL) RETURNING *",
        (code, slot, wh, len(rows), feature_history.digest(rows), medae, feature_set),
    ).fetchone()


def reconstruct_from_reference(conn, period, target):
    """Two-feature reconstruction; refused while its target or training basis is discredited."""
    rows = feature_history.samples(conn, period, target)
    if basis_tainted(conn, period, target, rows):
        raise DomainError(
            409,
            "Reference feeder readings for this hour or its training history are disqualified; "
            "request an irradiation-only recompute",
        )
    branch = _reference_branch(conn, period)
    wh, error = robust_generation.fit_predict(rows, target, branch["rated_hour_wh"])
    saved = _insert_estimate(conn, period["code"], target["slot"], wh, rows, error, FEATURE_TWO)
    _persist_sources(conn, period["code"], target["slot"], period, target, rows)
    return saved


def recompute_with_irradiance(conn, period, target):
    """Recompute a suspended estimate (or a discredited gap) from irradiation alone."""
    code, slot = period["code"], target["slot"]
    existing = conn.execute(
        "SELECT * FROM gap_estimates WHERE period_code=%s AND slot=%s FOR UPDATE",
        (code, slot),
    ).fetchone()
    if existing is not None and existing["status"] == "active":
        raise DomainError(409, "An active estimate already exists for this hour")
    rows = feature_history.samples(conn, period, target)
    branch = branch_registry.fetch(conn, period["branch_code"])
    wh, error = robust_generation.fit_predict_irradiance(rows, target, branch["rated_hour_wh"])
    if existing is None:
        saved = _insert_estimate(conn, code, slot, wh, rows, error, FEATURE_IRRADIANCE)
    else:
        saved = conn.execute(
            "UPDATE gap_estimates SET generated_wh=%s,training_samples=%s,training_digest=%s,"
            "training_medae_wh=%s,status='active',feature_set=%s,suspended_reason=NULL "
            "WHERE period_code=%s AND slot=%s RETURNING *",
            (wh, len(rows), feature_history.digest(rows), error, FEATURE_IRRADIANCE, code, slot),
        ).fetchone()
    _persist_sources(conn, code, slot, period, target, rows)
    return saved


def estimate_with_sources(conn, code, slot):
    estimate = conn.execute("SELECT * FROM gap_estimates WHERE period_code=%s AND slot=%s", (code, slot)).fetchone()
    if estimate is None:
        return None
    sources = conn.execute(
        "SELECT source_kind,observed_at,irradiation_wm2,reference_wh,generated_wh "
        "FROM gap_estimate_sources WHERE period_code=%s AND slot=%s "
        "ORDER BY source_kind, observed_at",
        (code, slot),
    ).fetchall()
    return {"estimate": estimate, "training_sources": sources}
