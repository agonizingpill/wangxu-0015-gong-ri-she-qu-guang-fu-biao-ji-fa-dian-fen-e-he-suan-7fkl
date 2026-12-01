"""End-to-end domain behavior for reference blackout rules, on an in-memory db."""
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "backend")))
os.environ.setdefault("DATABASE_URL", "postgresql://local/local")
os.environ.setdefault("REDIS_URL", "redis://local")
os.environ.setdefault("PROJECT_ID", "test")
os.environ.setdefault("JWT_SECRET", "x" * 40)

from core.errors import DomainError  # noqa: E402
from domain import (  # noqa: E402
    accounting_period,
    gap_estimation,
    interval_metering,
    period_settlement,
    reference_trust,
    robust_generation,
    share_roll,
    tasks,
)
from fakedb import FakeConn  # noqa: E402

UTC = timezone.utc
T0 = datetime(2025, 8, 1, 0, 0, tzinfo=UTC)
RATED = 12000


def hour(n):
    return T0 + timedelta(hours=n)


@pytest.fixture()
def conn():
    db = FakeConn()
    # reference feeder and two shared generation branches
    db.tables["power_branches"].append(
        {"code": "ROOF-REF", "label": "Reference feeder", "reference_branch": None,
         "rated_hour_wh": 30000})
    db.tables["power_branches"].append(
        {"code": "ROOF-EAST", "label": "East branch", "reference_branch": "ROOF-REF",
         "rated_hour_wh": RATED})
    db.tables["power_branches"].append(
        {"code": "ROOF-WEST", "label": "West branch", "reference_branch": "ROOF-REF",
         "rated_hour_wh": RATED})
    # 20 historical measured hours ending well before any scenario period:
    # clean linear relationship on both features
    db.tables["generation_periods"].append(
        {"code": "HIST", "branch_code": "ROOF-EAST", "first_meter_serial": "EM-100",
         "starts_at": T0 - timedelta(hours=48), "slots": 20, "status": "closed"})
    counter = 1000
    for i in range(20):
        irr = 420 + 10 * i
        ref = 160 + 5 * i
        gen = 2 * irr + ref
        db.tables["generation_intervals"].append({
            "period_code": "HIST", "slot": i, "irradiation_wm2": irr, "reference_wh": ref,
            "regime": "direct", "source": "normal", "first_meter": "EM-100", "last_meter": "EM-100",
            "opening_wh": counter, "closing_wh": counter + gen, "generated_wh": gen})
        counter += gen
    return db


def open_period(conn, code, start, slots=4, branch="ROOF-EAST"):
    return accounting_period.open_period(conn, accounting_period.PeriodOpen(
        code=code, branch_code=branch, first_meter_serial="EM-100", starts_at=start, slots=slots))


def reading(slot, irr, ref, meter="EM-100", opening=None, closing=None):
    return interval_metering.HourlyReading(
        slot=slot, irradiation_wm2=irr, reference_wh=ref, regime="direct",
        first_meter=meter, last_meter=meter, opening_wh=opening, closing_wh=closing)


def missing(conn, code, slot, irr, ref):
    period = accounting_period.fetch(conn, code)
    return interval_metering.record(conn, period, reading(slot, irr, ref))


def measured(conn, code, slot, irr, ref, opening, closing):
    period = accounting_period.fetch(conn, code)
    return interval_metering.record(
        conn, period, reading(slot, irr, ref, opening=opening, closing=closing))


def est_row(conn, code, slot):
    return next(e for e in conn.tables["gap_estimates"]
                if e["period_code"] == code and e["slot"] == slot)


def test_full_lifecycle(conn):
    start = T0 + timedelta(days=2)
    open_period(conn, "EAST", start, slots=4)
    # measured hours around the gap at slot 2
    measured(conn, "EAST", 0, 500, 200, 5000, 6200)
    measured(conn, "EAST", 1, 520, 210, 6200, 7450)
    missing(conn, "EAST", 2, 540, 220)
    measured(conn, "EAST", 3, 560, 230, 7450, 8800)

    # 1. original two-feature reconstruction through the worker
    period = accounting_period.fetch(conn, "EAST", change=True)
    gap_estimation.schedule(conn, period, 2)
    job = conn.tables["jobs"][-1]
    assert job["kind"] == "reconstruct_solar_gap"
    result = tasks.run(conn, job["kind"], job["payload"])
    conn.tables["jobs"] = [{**j, "status": "succeeded", "result": result} for j in conn.tables["jobs"]]
    estimate = est_row(conn, "EAST", 2)
    assert estimate["status"] == "active"
    assert estimate["feature_set"] == "irradiation_reference"
    expected = 2 * 540 + 220
    assert estimate["generated_wh"] == pytest.approx(expected, abs=2)
    # training basis is persisted
    sources = conn.tables["gap_estimate_sources"]
    basis = [s for s in sources if s["period_code"] == "EAST" and s["slot"] == 2]
    assert {s["source_kind"] for s in basis} == {"target", "training"}
    # 20 historical hours plus the two earlier measured hours inside EAST itself
    assert len([s for s in basis if s["source_kind"] == "training"]) == 22

    # unrelated open period with its own estimate, placed entirely before the
    # blackout window so its basis never touches the discredited readings
    control_start = start - timedelta(days=1)
    open_period(conn, "CONTROL", control_start, slots=2)
    measured(conn, "CONTROL", 0, 500, 200, 100, 1300)
    missing(conn, "CONTROL", 1, 530, 215)
    period_c = accounting_period.fetch(conn, "CONTROL", change=True)
    gap_estimation.schedule(conn, period_c, 1)
    tasks.run(conn, "reconstruct_solar_gap", conn.tables["jobs"][-1]["payload"])
    assert est_row(conn, "CONTROL", 1)["status"] == "active"

    # 2. an already-queued reconstruction must not write the disqualified result back
    gap_estimation.schedule(conn, accounting_period.fetch(conn, "EAST", change=True), 2)
    queued = conn.tables["jobs"][-1]
    assert queued["kind"] == "reconstruct_solar_gap"

    # 3. register blackout covering the EAST target hour and part of its training history
    blackout_start = start + timedelta(hours=2) - timedelta(hours=5)  # overlaps HIST last rows
    reg = reference_trust.BlackoutRegistration(
        reference_branch="ROOF-REF", starts_at=blackout_start,
        ends_at=start + timedelta(hours=3), reason="calibration drift")
    saved = reference_trust.register_blackout(conn, reg, "operator")
    assert saved["registered_by"] == "operator"
    assert est_row(conn, "EAST", 2)["status"] == "suspended"
    assert est_row(conn, "EAST", 2)["suspended_reason"] == "blackout_overlap"
    # estimate not used by the blackout window keeps posting normally
    assert est_row(conn, "CONTROL", 1)["status"] == "active"

    # 4. the stale queued two-feature job is refused at execution time
    with pytest.raises(DomainError) as exc:
        tasks.run(conn, queued["kind"], queued["payload"])
    assert "blackout" in exc.value.detail
    assert est_row(conn, "EAST", 2)["status"] == "suspended"

    # 5. closing is held back while a slot has no trustworthy energy
    for member, bp in (("MEM-A", 3333), ("MEM-B", 3333), ("MEM-C", 3334)):
        share_roll.set_share(conn, "EAST", share_roll.ShareAgreement(
            member_code=member, agreement_ref=f"AGR-{member}", basis_points=bp))
    with pytest.raises(DomainError) as exc:
        period_settlement.close(conn, accounting_period.fetch(conn, "EAST", change=True), "admin")
    assert "suspended" in exc.value.detail

    # 6. failed recompute can be retried; then irradiation-only recompute restores the estimate
    period = accounting_period.fetch(conn, "EAST", change=True)
    gap_estimation.schedule_recompute(conn, period, 2)
    recompute_job = conn.tables["jobs"][-1]
    assert recompute_job["kind"] == "recompute_solar_gap"
    # simulate a transient failure: estimate remains suspended and retry is allowed
    before = dict(est_row(conn, "EAST", 2))
    # the schedule endpoint must route a suspended estimate to a recompute automatically
    gap_estimation.schedule(conn, accounting_period.fetch(conn, "EAST", change=True), 2)
    assert conn.tables["jobs"][-1]["kind"] == "recompute_solar_gap"
    tasks.run(conn, "recompute_solar_gap", recompute_job["payload"])
    after = est_row(conn, "EAST", 2)
    assert after["status"] == "active"
    assert after["feature_set"] == "irradiation_only"
    assert after["suspended_reason"] is None
    assert after["training_samples"] == 23
    # pure irradiation model: target 540 -> roughly 2*540 plus the single-feature intercept
    assert abs(after["generated_wh"] - (2 * 540 + 200)) <= 30

    # 7. now the period seals; suspended estimates never counted, sums reconcile
    sealed = period_settlement.close(
        conn, accounting_period.fetch(conn, "EAST", change=True), "admin")
    closure = sealed["closure"]
    measured_total = (6200 - 5000) + (7450 - 6200) + (8800 - 7450)
    assert closure["total_wh"] == measured_total + after["generated_wh"]
    assert sum(s["allocated_wh"] for s in sealed["allocations"]) == closure["total_wh"]
    assert accounting_period.fetch(conn, "EAST")["status"] == "closed"


def test_unverifiable_basis_is_suspended(conn):
    start = T0 + timedelta(days=5)
    open_period(conn, "EAST2", start, slots=2)
    measured(conn, "EAST2", 0, 500, 200, 100, 1300)
    missing(conn, "EAST2", 1, 540, 220)
    gap_estimation.schedule(conn, accounting_period.fetch(conn, "EAST2", change=True), 1)
    tasks.run(conn, "reconstruct_solar_gap", {"code": "EAST2", "slot": 1})
    estimate = est_row(conn, "EAST2", 1)
    assert estimate["status"] == "active"
    # lose the provenance: basis can no longer be established
    conn.tables["gap_estimate_sources"] = [
        s for s in conn.tables["gap_estimate_sources"]
        if not (s["period_code"] == "EAST2" and s["slot"] == 1)]
    reg = reference_trust.BlackoutRegistration(
        reference_branch="ROOF-REF", starts_at=start, ends_at=start + timedelta(hours=2),
        reason="lost telemetry")
    reference_trust.register_blackout(conn, reg, "admin")
    assert estimate["status"] == "suspended"
    assert estimate["suspended_reason"] == "unverifiable_basis"
    # irradiation recompute is still possible and rebuilds the basis:
    # one target row plus 20 historical and one same-period measured training row
    gap_estimation.recompute(conn, "EAST2", 1)
    assert est_row(conn, "EAST2", 1)["status"] == "active"
    rebuilt = [s for s in conn.tables["gap_estimate_sources"]
               if s["period_code"] == "EAST2" and s["slot"] == 1]
    assert len(rebuilt) == 22
    assert sum(s["source_kind"] == "target" for s in rebuilt) == 1


def test_closed_period_is_untouched(conn):
    start = T0 + timedelta(days=9)
    open_period(conn, "EAST3", start, slots=2)
    measured(conn, "EAST3", 0, 500, 200, 100, 1300)
    missing(conn, "EAST3", 1, 540, 220)
    tasks.run(conn, "reconstruct_solar_gap", {"code": "EAST3", "slot": 1})
    for member, bp in (("MEM-A", 5000), ("MEM-B", 5000)):
        share_roll.set_share(conn, "EAST3", share_roll.ShareAgreement(
            member_code=member, agreement_ref=f"AGR3-{member}", basis_points=bp))
    period_settlement.close(conn, accounting_period.fetch(conn, "EAST3", change=True), "admin")
    wh_before = est_row(conn, "EAST3", 1)["generated_wh"]
    reg = reference_trust.BlackoutRegistration(
        reference_branch="ROOF-REF", starts_at=start, ends_at=start + timedelta(hours=2),
        reason="late finding")
    reference_trust.register_blackout(conn, reg, "admin")
    estimate = est_row(conn, "EAST3", 1)
    assert estimate["status"] == "active"
    assert estimate["generated_wh"] == wh_before


def test_reference_only_branch_cannot_be_blacked_out(conn):
    reg = reference_trust.BlackoutRegistration(
        reference_branch="ROOF-EAST", starts_at=T0, ends_at=T0 + timedelta(hours=1))
    with pytest.raises(DomainError):
        reference_trust.register_blackout(conn, reg, "admin")


def test_two_feature_reconstruction_refused_during_blackout(conn):
    start = T0 + timedelta(days=12)
    open_period(conn, "EAST4", start, slots=2)
    measured(conn, "EAST4", 0, 500, 200, 100, 1300)
    missing(conn, "EAST4", 1, 540, 220)
    reference_trust.register_blackout(conn, reference_trust.BlackoutRegistration(
        reference_branch="ROOF-REF", starts_at=start + timedelta(hours=1),
        ends_at=start + timedelta(hours=2)), "operator")
    # direct two-feature attempt is refused; smart scheduling picks recompute instead
    with pytest.raises(DomainError):
        gap_estimation.reconstruct(conn, "EAST4", 1)
    job = gap_estimation.schedule(
        conn, accounting_period.fetch(conn, "EAST4", change=True), 1)
    assert job["kind"] == "recompute_solar_gap"
    tasks.run(conn, job["kind"], {"code": "EAST4", "slot": 1})
    assert est_row(conn, "EAST4", 1)["feature_set"] == "irradiation_only"


def test_training_history_taint_routes_to_irradiance_recompute(conn):
    # Blackout covers only early HIST training hours; the target gap is later and clean.
    hist_start = T0 - timedelta(hours=48)
    start = T0 + timedelta(days=15)
    open_period(conn, "EAST5", start, slots=2)
    measured(conn, "EAST5", 0, 500, 200, 100, 1300)
    missing(conn, "EAST5", 1, 530, 215)
    reference_trust.register_blackout(conn, reference_trust.BlackoutRegistration(
        reference_branch="ROOF-REF", starts_at=hist_start,
        ends_at=hist_start + timedelta(hours=4), reason="reference drift"), "operator")

    # the target hour itself is not blacked out...
    target = next(iv for iv in conn.tables["generation_intervals"]
                  if iv["period_code"] == "EAST5" and iv["slot"] == 1)
    period = accounting_period.fetch(conn, "EAST5")
    assert reference_trust.target_tainted(conn, period, target) is False
    # ...but the two-feature fit would consume tainted training rows, so it is refused
    with pytest.raises(DomainError) as exc:
        gap_estimation.reconstruct(conn, "EAST5", 1)
    assert "training history" in exc.value.detail
    # smart scheduling routes straight to an irradiation-only recompute, which succeeds
    job = gap_estimation.schedule(
        conn, accounting_period.fetch(conn, "EAST5", change=True), 1)
    assert job["kind"] == "recompute_solar_gap"
    tasks.run(conn, job["kind"], {"code": "EAST5", "slot": 1})
    estimate = est_row(conn, "EAST5", 1)
    assert estimate["status"] == "active"
    assert estimate["feature_set"] == "irradiation_only"


def test_failed_recompute_keeps_estimate_suspended_and_retryable(conn, monkeypatch):
    start = T0 + timedelta(days=18)
    open_period(conn, "EAST6", start, slots=2)
    measured(conn, "EAST6", 0, 500, 200, 100, 1300)
    missing(conn, "EAST6", 1, 530, 215)
    tasks.run(conn, "reconstruct_solar_gap", {"code": "EAST6", "slot": 1})
    reference_trust.register_blackout(conn, reference_trust.BlackoutRegistration(
        reference_branch="ROOF-REF", starts_at=start,
        ends_at=start + timedelta(hours=2), reason="drift"), "operator")
    assert est_row(conn, "EAST6", 1)["status"] == "suspended"

    # first recompute attempt fails transiently; the suspended row must survive untouched
    def boom(rows, target, rated):
        raise DomainError(409, "Training history does not support a stable fit")
    monkeypatch.setattr(robust_generation, "fit_predict_irradiance", boom)
    with pytest.raises(DomainError):
        gap_estimation.recompute(conn, "EAST6", 1)
    suspended = est_row(conn, "EAST6", 1)
    assert suspended["status"] == "suspended"
    assert suspended["feature_set"] == "irradiation_reference"

    # a retry with the fit working again restores the estimate via irradiation only
    monkeypatch.undo()
    gap_estimation.recompute(conn, "EAST6", 1)
    restored = est_row(conn, "EAST6", 1)
    assert restored["status"] == "active"
    assert restored["feature_set"] == "irradiation_only"
    assert restored["suspended_reason"] is None
