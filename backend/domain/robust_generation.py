"""Fit bounded Huber regressions for gaps in branch generation telemetry."""
from decimal import Decimal, ROUND_HALF_UP
import warnings

import numpy as np
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import HuberRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from core.errors import DomainError

MIN_SAMPLES = 8
TWO_FEATURE_COLUMNS = ("irradiation_wm2", "reference_wh")
IRRADIANCE_ONLY_COLUMNS = ("irradiation_wm2",)


def _fit(rows, target, rated_hour_wh, columns):
    if len(rows) < MIN_SAMPLES:
        raise DomainError(409, "Gap reconstruction needs eight earlier same-regime measured hours")
    predictors = np.array([[row[k] for k in columns] for row in rows], dtype=float)
    outcomes = np.array([row["generated_wh"] for row in rows], dtype=float)
    point = np.array([[target[k] for k in columns]], dtype=float)
    if min(len(set(predictors[:, i])) for i in range(len(columns))) < 3:
        raise DomainError(409, "Historical irradiance and reference feeder readings need varied samples")
    if np.any(point < predictors.min(axis=0)) or np.any(point > predictors.max(axis=0)):
        raise DomainError(409, "Gap features are outside the historical illumination envelope")
    model = make_pipeline(StandardScaler(), HuberRegressor(epsilon=1.35, max_iter=600))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", ConvergenceWarning)
            model.fit(predictors, outcomes)
    except (ValueError, ConvergenceWarning) as exc:
        raise DomainError(409, "Training history does not support a stable fit") from exc
    estimate = float(model.predict(point)[0])
    bounded = min(rated_hour_wh, max(0, estimate))
    energy = int(Decimal(str(bounded)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    error = float(np.median(np.abs(model.predict(predictors) - outcomes)))
    return energy, round(error, 4)


def fit_predict(rows, target, rated_hour_wh):
    """Original two-feature fit using irradiation plus the reference feeder."""
    return _fit(rows, target, rated_hour_wh, TWO_FEATURE_COLUMNS)


def fit_predict_irradiance(rows, target, rated_hour_wh):
    """Recompute a disqualified estimate using irradiation alone, never the reference."""
    return _fit(rows, target, rated_hour_wh, IRRADIANCE_ONLY_COLUMNS)
