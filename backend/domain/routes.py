"""Mount generation, physical meter evidence, and allocation APIs."""
from fastapi import APIRouter

from domain import (
    blackout_routes,
    branch_routes,
    interval_routes,
    period_routes,
    reconstruction_routes,
    settlement_routes,
    switch_routes,
)

router = APIRouter()
for module in (
    branch_routes,
    blackout_routes,
    period_routes,
    switch_routes,
    interval_routes,
    reconstruction_routes,
    settlement_routes,
):
    router.include_router(module.router)
