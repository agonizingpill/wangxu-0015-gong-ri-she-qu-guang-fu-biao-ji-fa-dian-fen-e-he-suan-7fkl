"""Reconstruct a recorded telemetry gap reproducibly through the worker."""
from core.errors import DomainError
from core.jobs import enqueue
from domain import accounting_period, branch_registry, feature_history, robust_generation


def target_interval(conn, period, slot):
    accounting_period.require_slot(period, slot)
    row = conn.execute(
        "SELECT * FROM generation_intervals WHERE period_code=%s AND slot=%s",
        (period["code"], slot),
    ).fetchone()
    if row is None or row["source"] != "missing":
        raise DomainError(409, "Record a genuine telemetry gap before requesting reconstruction")
    return row


def schedule(conn, period, slot):
    target_interval(conn, period, slot)
    return enqueue(conn, "reconstruct_solar_gap", {"code": period["code"], "slot": slot})


def reconstruct(conn, code, slot):
    period = accounting_period.fetch(conn, code, change=True)
    target = target_interval(conn, period, slot)
    old = conn.execute(
        "SELECT * FROM gap_estimates WHERE period_code=%s AND slot=%s", (code, slot)
    ).fetchone()
    if old:
        return old
    rows = feature_history.samples(conn, period, target)
    branch = branch_registry.fetch(conn, period["branch_code"])
    wh, error = robust_generation.fit_predict(rows, target, branch["rated_hour_wh"])
    return conn.execute(
        "INSERT INTO gap_estimates(period_code,slot,generated_wh,training_samples,training_digest,training_medae_wh) "
        "VALUES (%s,%s,%s,%s,%s,%s) RETURNING *",
        (code, slot, wh, len(rows), feature_history.digest(rows), error),
    ).fetchone()
