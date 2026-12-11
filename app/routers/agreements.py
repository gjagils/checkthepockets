"""Afspraken en inkomstenprognose per persoon (ACT-62)."""
import re
from decimal import Decimal

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app import clock
from app.agreements_service import (
    build_months, build_overview, load_items, load_periods, load_persons, month_value,
    parse_month, summarize, valid_period,
)
from app.auth import require_login
from app.database import get_db
from app.forms import parse_amount, parse_int
from app.models import AgreementAmount, AgreementItem, IncomeExtra, Person, PersonPeriod
from app.nl_format import MONTHS_NL_FULL, MONTHS_NL_SHORT
from app.ownership import get_owned_or_404
from app.template_config import templates

router = APIRouter(prefix="/afspraken")

MAX_AMOUNT = Decimal("9999999999.99")  # Numeric(12, 2)
_THOUSANDS_RE = re.compile(r"^-?\d{1,3}(\.\d{3})+$")
ERRORS = {
    "month": "Kies een geldige maand.",
    "amount": "Vul een geldig bedrag in (niet negatief, bijvoorbeeld 1.250,00).",
    "extra_amount": "Vul een geldig bedrag in; een negatief bedrag mag (bijvoorbeeld -1.500).",
    "percent": "Het deeltijdpercentage ligt tussen 0 en 100.",
    "name": "Vul een naam in.",
    "duplicate": "Er bestaat al een post met deze naam.",
    "item_in_use": "Deze post heeft bedragen in een periode. Zet hem op inactief in plaats van verwijderen.",
    "person": "Voeg eerst een persoon toe.",
}


def _back(error: str | None = None, path: str = "/afspraken") -> RedirectResponse:
    sep = "&" if "?" in path else "?"
    return RedirectResponse(f"{path}{sep}error={error}" if error else path, status_code=303)


def _money(raw, *, allow_negative: bool = False):
    """Leeg -> None; ongeldig -> False; anders een Decimal op twee decimalen."""
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    if _THOUSANDS_RE.match(text.lstrip("€ ")):
        text = text.replace(".", "")   # "2.000" is tweeduizend, niet twee
    value = parse_amount(text)
    if value is None or abs(value) > MAX_AMOUNT or (value < 0 and not allow_negative):
        return False
    return value.quantize(Decimal("0.01"))


@router.get("")
def agreements_page(request: Request, year: str = Query(""), db: Session = Depends(get_db)):
    user = require_login(request, db)
    today = clock.today_nl()
    shown_year = parse_int(year, today.year)
    if not 1900 <= shown_year <= 2200:
        shown_year = today.year
    overview = build_overview(db, user.id)
    return templates.TemplateResponse(
        request,
        "agreements/index.html",
        {
            "request": request, "user": user, "overview": overview,
            "months": build_months(db, user.id, shown_year), "year": shown_year,
            "this_month": month_value(today),
            "month_names": MONTHS_NL_FULL, "month_short": MONTHS_NL_SHORT,
            "error": ERRORS.get(request.query_params.get("error", "")),
        },
    )


@router.get("/periode")
def period_form(
    request: Request, person_id: str = Query(""), start: str = Query(""),
    db: Session = Depends(get_db),
):
    """Periode toevoegen of bewerken; een nieuwe periode is voorgevuld met de dan geldende waarden."""
    user = require_login(request, db)
    person = get_owned_or_404(db, Person, parse_int(person_id), user.id) if person_id else None
    persons = load_persons(db, user.id)
    if not persons:
        return _back("person")
    person = person or persons[0]
    start_date = parse_month(start) or clock.today_nl().replace(day=1)
    items = load_items(db, user.id)
    current = valid_period(load_periods(db, user.id).get(person.id, []), start_date)
    summary = summarize(current, items) if current else None
    amounts = summary["amounts"] if summary else {}
    return templates.TemplateResponse(
        request,
        "agreements/period.html",
        {
            "request": request, "user": user, "persons": persons, "person": person,
            "start": month_value(start_date), "summary": summary,
            "existing": current if current and current.start_date == start_date else None,
            "items": [i for i in items if i.is_active or amounts.get(i.id)],
            "amounts": amounts,
            "error": ERRORS.get(request.query_params.get("error", "")),
        },
    )


@router.post("/periode")
async def save_period(request: Request, db: Session = Depends(get_db)):
    user = require_login(request, db)
    form = await request.form()
    person = get_owned_or_404(db, Person, parse_int(form.get("person_id")), user.id)
    start_date = parse_month(form.get("start"))
    form_path = f"/afspraken/periode?person_id={person.id}"
    if start_date is None:
        return _back("month", form_path)
    form_path += f"&start={month_value(start_date)}"

    net = _money(form.get("net_amount"))
    gross = _money(form.get("gross_amount"))
    excluded = _money(form.get("excluded_amount"))
    if net is False or gross is False or excluded is False:
        return _back("amount", form_path)
    parttime = _money(form.get("parttime_pct"))
    if parttime is False or (parttime is not None and parttime > 100):
        return _back("percent", form_path)

    items = load_items(db, user.id)
    new_amounts = {}
    for item in items:
        value = _money(form.get(f"amount_{item.id}"))
        if value is False:
            return _back("amount", form_path)
        new_amounts[item.id] = value or Decimal("0")

    period = (
        db.query(PersonPeriod)
        .filter(PersonPeriod.person_id == person.id, PersonPeriod.start_date == start_date).first()
    )
    if period is None:
        period = PersonPeriod(user_id=user.id, person_id=person.id, start_date=start_date)
        db.add(period)
    period.net_amount = net
    period.gross_amount = gross
    period.parttime_pct = parttime
    period.excluded_amount = excluded or Decimal("0")

    existing = {a.item_id: a for a in period.amounts}
    for item_id, value in new_amounts.items():
        row = existing.get(item_id)
        if value:
            if row is None:
                period.amounts.append(AgreementAmount(item_id=item_id, amount=value))
            else:
                row.amount = value
        elif row is not None:
            period.amounts.remove(row)
    db.commit()
    return _back()


@router.post("/periode/{period_id}/delete")
def delete_period(period_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_login(request, db)
    db.delete(get_owned_or_404(db, PersonPeriod, period_id, user.id))
    db.commit()
    return _back()


# ── Posten ────────────────────────────────────────────────────────────────

def _name_taken(db: Session, user_id: int, name: str, except_id: int | None = None) -> bool:
    return any(
        item.name.lower() == name.lower() and item.id != except_id
        for item in db.query(AgreementItem).filter(AgreementItem.user_id == user_id)
    )


@router.post("/posten")
def create_item(
    request: Request, name: str = Form(""), is_private: str = Form(""),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)
    clean = name.strip()[:100]
    if not clean:
        return _back("name")
    if _name_taken(db, user.id, clean):
        return _back("duplicate")
    count = db.query(AgreementItem).filter(AgreementItem.user_id == user.id).count()
    db.add(AgreementItem(user_id=user.id, name=clean, is_private=bool(is_private), sort_order=count))
    db.commit()
    return _back()


@router.post("/posten/{item_id}/edit")
def edit_item(
    item_id: int, request: Request, name: str = Form(""), is_private: str = Form(""),
    is_active: str = Form(""), sort_order: str = Form(""), db: Session = Depends(get_db),
):
    user = require_login(request, db)
    item = get_owned_or_404(db, AgreementItem, item_id, user.id)
    clean = name.strip()[:100]
    if not clean:
        return _back("name")
    if _name_taken(db, user.id, clean, except_id=item.id):
        return _back("duplicate")
    item.name = clean
    item.is_private = bool(is_private)
    item.is_active = bool(is_active)
    order = parse_int(sort_order, item.sort_order)
    item.sort_order = order if order is not None and -10000 <= order <= 10000 else item.sort_order
    db.commit()
    return _back()


@router.post("/posten/{item_id}/delete")
def delete_item(item_id: int, request: Request, db: Session = Depends(get_db)):
    """Een post met bedragen blijft bestaan: verwijderen zou de historie stilletjes wissen."""
    user = require_login(request, db)
    item = get_owned_or_404(db, AgreementItem, item_id, user.id)
    if db.query(AgreementAmount).filter(AgreementAmount.item_id == item.id).first() is not None:
        return _back("item_in_use")
    db.delete(item)
    db.commit()
    return _back()


# ── Eenmalige bedragen ────────────────────────────────────────────────────

@router.post("/eenmalig")
def create_extra(
    request: Request, person_id: str = Form(""), month: str = Form(""), name: str = Form(""),
    amount: str = Form(""), db: Session = Depends(get_db),
):
    user = require_login(request, db)
    person = get_owned_or_404(db, Person, parse_int(person_id), user.id)
    when = parse_month(month)
    if when is None:
        return _back("month")
    back = f"/afspraken?year={when.year}"
    clean = name.strip()[:100]
    if not clean:
        return _back("name", back)
    value = _money(amount, allow_negative=True)
    if not value:  # leeg, ongeldig of nul
        return _back("extra_amount", back)
    db.add(IncomeExtra(
        user_id=user.id, person_id=person.id, year=when.year, month=when.month, name=clean, amount=value,
    ))
    db.commit()
    return _back(path=back)


@router.post("/eenmalig/{extra_id}/delete")
def delete_extra(extra_id: int, request: Request, db: Session = Depends(get_db)):
    user = require_login(request, db)
    extra = get_owned_or_404(db, IncomeExtra, extra_id, user.id)
    year = extra.year
    db.delete(extra)
    db.commit()
    return _back(path=f"/afspraken?year={year}")
