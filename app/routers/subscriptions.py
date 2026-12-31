"""Abonnementen: wat loopt er, wat kost het en hoe zeg je het op (ACT-62)."""
import re

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app import clock
from app.auth import require_login
from app.database import get_db
from app.forms import parse_iso_date
from app.models import SubscriptionMark
from app.subscriptions import (
    CHARGE_AFTER_CANCEL_DAYS, build_overview, cancellation_letter, cancellation_subject, load_subscriptions,
)
from app.template_config import templates

router = APIRouter()

_KEY = re.compile(r"^[0-9a-f]{64}$")


def _known_subscription(db: Session, user_id: int, key: str):
    """Het herkende abonnement bij een sleutel; 404 als die niet (meer) van deze gebruiker is."""
    if not _KEY.match(key or ""):
        raise HTTPException(status_code=404)
    for subscription in load_subscriptions(db, user_id):
        if subscription.key == key:
            return subscription
    raise HTTPException(status_code=404)


def _back(key: str, **params: str) -> RedirectResponse:
    query = "&".join(f"{name}={value}" for name, value in params.items())
    return RedirectResponse(f"/subscriptions?{query}#sub-{key[:12]}", status_code=303)


def _set_mark(db: Session, user_id: int, key: str, status: str, cancelled_on=None) -> None:
    mark = (
        db.query(SubscriptionMark)
        .filter(SubscriptionMark.user_id == user_id, SubscriptionMark.subscription_key == key)
        .first()
    )
    if mark is None:
        mark = SubscriptionMark(user_id=user_id, subscription_key=key)
        db.add(mark)
    mark.status = status
    mark.cancelled_on = cancelled_on
    db.commit()


@router.get("/subscriptions")
def subscriptions_page(request: Request, db: Session = Depends(get_db)):
    user = require_login(request, db)
    today = clock.today_nl()
    subscriptions = load_subscriptions(db, user.id, today)
    overview = build_overview(subscriptions, today)
    open_items = overview.active + overview.fixed_costs
    return templates.TemplateResponse(
        request,
        "subscriptions/index.html",
        {
            "request": request,
            "user": user,
            "today": today,
            "overview": overview,
            "letters": {s.key: cancellation_letter(s, today) for s in open_items},
            "subjects": {s.key: cancellation_subject(s) for s in open_items},
            "warn_after_days": CHARGE_AFTER_CANCEL_DAYS,
            "done": request.query_params.get("done", ""),
            "error": request.query_params.get("error", ""),
        },
    )


@router.post("/subscriptions/{key}/cancelled")
def mark_cancelled(key: str, request: Request, cancelled_on: str = Form(""), db: Session = Depends(get_db)):
    """Leg vast dat de gebruiker heeft opgezegd; de app zegt zelf niets op."""
    user = require_login(request, db)
    _known_subscription(db, user.id, key)
    today = clock.today_nl()
    day = parse_iso_date(cancelled_on, default=today if not cancelled_on.strip() else None)
    if day is None or day > today:
        return _back(key, error="date")
    _set_mark(db, user.id, key, "cancelled", day)
    return _back(key, done="cancelled")


@router.post("/subscriptions/{key}/ignore")
def mark_ignored(key: str, request: Request, db: Session = Depends(get_db)):
    """Geen abonnement: niet meer tonen en niet meetellen."""
    user = require_login(request, db)
    _known_subscription(db, user.id, key)
    _set_mark(db, user.id, key, "ignored")
    return _back(key, done="ignored")


@router.post("/subscriptions/{key}/restore")
def restore(key: str, request: Request, db: Session = Depends(get_db)):
    """Haal een markering (opgezegd of verborgen) weer weg."""
    user = require_login(request, db)
    mark = (
        db.query(SubscriptionMark)
        .filter(SubscriptionMark.user_id == user.id, SubscriptionMark.subscription_key == key)
        .first()
    )
    if mark is None:
        raise HTTPException(status_code=404)
    db.delete(mark)
    db.commit()
    return _back(key, done="restored")
