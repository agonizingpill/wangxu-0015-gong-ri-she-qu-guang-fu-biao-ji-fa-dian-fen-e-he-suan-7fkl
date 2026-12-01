"""Reconstruct a recorded telemetry gap reproducibly through the worker."""
from core.errors import DomainError
from core.jobs import enqueue
from domain import accounting_period, reference_trust


def target_interval(conn, period, slot):
    accounting_period.require_slot(period, slot)
    row = conn.execute(
        "SELECT * FROM generation_intervals WHERE period_code=%s AND slot=%s",
        (period["code"], slot),
    ).fetchone()
    if row is None or row["source"] != "missing":
        raise DomainError(409, "Record a genuine telemetry gap before requesting reconstruction")
    return row


def _existing(conn, code, slot):
    return conn.execute(
        "SELECT * FROM gap_estimates WHERE period_code=%s AND slot=%s", (code, slot)
    ).fetchone()


def schedule(conn, period, slot):
    """Queue reconstruction for an unresolved gap, or irradiation recompute for a suspended one."""
    target = target_interval(conn, period, slot)
    existing = _existing(conn, period["code"], slot)
    if existing is not None and existing["status"] == "active":
        return enqueue(conn, "reconstruct_solar_gap", {"code": period["code"], "slot": slot})
    if existing is not None or reference_trust.reference_reconstruction_blocked(conn, period, target):
        return enqueue(conn, "recompute_solar_gap", {"code": period["code"], "slot": slot})
    return enqueue(conn, "reconstruct_solar_gap", {"code": period["code"], "slot": slot})


def schedule_recompute(conn, period, slot):
    """Explicitly queue an irradiation-only recompute; works while a gap is still unresolved."""
    target_interval(conn, period, slot)
    return enqueue(conn, "recompute_solar_gap", {"code": period["code"], "slot": slot})


def reconstruct(conn, code, slot):
    period = accounting_period.fetch(conn, code, change=True)
    target = target_interval(conn, period, slot)
    old = conn.execute(
        "SELECT * FROM gap_estimates WHERE period_code=%s AND slot=%s", (code, slot)
    ).fetchone()
    if old is not None:
        if old["status"] == "suspended":
            raise DomainError(
                409,
                "The stored estimate was suspended by a reference-feeder blackout; "
                "run an irradiation-only recompute instead",
            )
        return old
    return reference_trust.reconstruct_from_reference(conn, period, target)


def recompute(conn, code, slot):
    period = accounting_period.fetch(conn, code, change=True)
    target = target_interval(conn, period, slot)
    return reference_trust.recompute_with_irradiance(conn, period, target)
