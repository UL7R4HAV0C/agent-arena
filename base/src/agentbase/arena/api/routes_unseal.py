"""GET /unseal/{set_name}: the stored unseal report (written by the `unseal` command); 404 until one exists.

The route never reads the key file.
"""

from fastapi import APIRouter

from agentbase.arena.api.deps import ArenaRoute, api_error
from agentbase.arena.errors import ArenaError
from agentbase.arena.forge import unseal as unseal_mod

router = APIRouter(prefix="/unseal", route_class=ArenaRoute)


@router.get("/{set_name}", response_model=unseal_mod.UnsealReport)
async def get_unseal(set_name: str) -> unseal_mod.UnsealReport:
    try:
        report = await unseal_mod.stored_report(set_name)
    except ArenaError as exc:
        raise api_error(500, "UNSEAL_REPORT_INVALID", str(exc)) from exc
    if report is None:
        raise api_error(404, "UNSEAL_NOT_FOUND", f"no unseal report for set {set_name!r}")
    return report
