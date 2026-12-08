"""Read-only deployment inventory; code mutations run in the offline CLI."""

from fastapi import APIRouter

from deeptutor.modules.catalog import module_statuses

router = APIRouter()


@router.get("")
def list_modules():
    # Every authenticated page waits on this inventory. Native renderer
    # imports belong to explicit readiness checks and execution, not navigation.
    return {"modules": module_statuses(probe_manim=False)}
