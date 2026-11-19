"""Mock lender services (port 8001): LMS, OTP, trace and admin. settlement, approvals, payment link, escalations."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import routes, routes_actions
from .state import get_store

app = FastAPI(title="mock-lender")


@app.exception_handler(routes.MockLenderError)
async def _mocklender_error(_: Request, exc: routes.MockLenderError) -> JSONResponse:
    return routes.error_response(exc)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "accounts": len(get_store().accounts)}


app.include_router(routes.router)
app.include_router(routes_actions.router)
