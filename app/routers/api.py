"""Alleen-lezen API voor koppelingen met een API-sleutel (ACT-63). Zie docs/API.md."""
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app import rate_limit
from app.api_keys import find_api_key, touch
from app.database import get_db
from app.financial_status import build_status
from app.models import User
from app.routers.auth import _client_ip

router = APIRouter(prefix="/api/v1")

REQUESTS_PER_MINUTE = 30
FAILURES_PER_WINDOW = 10
FAILURE_WINDOW_SECONDS = 300


def _error(status_code: int, code: str, **headers: str) -> JSONResponse:
    return JSONResponse({"ok": False, "error": code}, status_code=status_code,
                        headers={"Cache-Control": "no-store", **headers})


def _bearer(request: Request) -> str:
    scheme, _, value = request.headers.get("authorization", "").partition(" ")
    return value.strip() if scheme.lower() == "bearer" else ""


@router.get("/status")
def financial_status(
    request: Request,
    person: str | None = Query(None, max_length=100),
    db: Session = Depends(get_db),
):
    """Liggen we op schema: vermogen tegenover het jaarplan en het budget van deze maand."""
    key = find_api_key(db, _bearer(request))
    user = db.query(User).filter(User.id == key.user_id).first() if key else None
    if key is None or user is None or not user.is_active:
        if rate_limit.hit("api_key_failure", _client_ip(request), FAILURES_PER_WINDOW, FAILURE_WINDOW_SECONDS):
            return _error(429, "rate_limited", **{"Retry-After": str(FAILURE_WINDOW_SECONDS)})
        return _error(401, "invalid_key", **{"WWW-Authenticate": "Bearer"})
    if rate_limit.hit("api_key", key.key_hash, REQUESTS_PER_MINUTE, 60):
        return _error(429, "rate_limited", **{"Retry-After": "60"})

    include_amounts = bool(key.include_amounts)
    touch(db, key)
    body = build_status(db, user.id, include_amounts=include_amounts, person=person)
    return JSONResponse({"ok": True, **body}, headers={"Cache-Control": "no-store"})
