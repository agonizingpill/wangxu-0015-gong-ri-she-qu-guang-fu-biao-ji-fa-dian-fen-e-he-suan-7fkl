"""Dispatch persisted generation reconstruction jobs."""
from core.errors import DomainError
from domain.gap_estimation import reconstruct, recompute


def run(conn, kind, payload):
    if kind == "reconstruct_solar_gap":
        return reconstruct(conn, payload["code"], payload["slot"])
    if kind == "recompute_solar_gap":
        return recompute(conn, payload["code"], payload["slot"])
    raise DomainError(422, "Unknown community solar worker task")
