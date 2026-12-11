"""Afspraken en inkomstenprognose per persoon (ACT-62).

Een periode (`PersonPeriod`) geldt vanaf haar ingangsmaand tot de volgende periode van dezelfde
persoon. Het overzicht en de maandprognose gebruiken dezelfde "geldig in maand M"-opzoeking.
"""
import datetime
import re
from decimal import Decimal

from sqlalchemy.orm import Session, selectinload

from app.models import AgreementItem, IncomeExtra, Person, PersonPeriod

ZERO = Decimal("0")
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def parse_month(raw) -> datetime.date | None:
    """'2026-07' (``<input type="month">``) -> 1 juli 2026; iets anders -> None."""
    match = _MONTH_RE.match(str(raw or "").strip())
    if not match:
        return None
    year, month = int(match.group(1)), int(match.group(2))
    if not (1900 <= year <= 2200 and 1 <= month <= 12):
        return None
    return datetime.date(year, month, 1)


def month_value(day: datetime.date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def load_persons(db: Session, user_id: int) -> list[Person]:
    return (
        db.query(Person).filter(Person.user_id == user_id)
        .order_by(Person.sort_order, Person.name).all()
    )


def load_items(db: Session, user_id: int) -> list[AgreementItem]:
    """Gezamenlijke posten eerst, dan privé; daarbinnen op volgorde en naam."""
    items = db.query(AgreementItem).filter(AgreementItem.user_id == user_id).all()
    return sorted(items, key=lambda i: (bool(i.is_private), i.sort_order or 0, i.name.lower(), i.id))


def load_periods(db: Session, user_id: int) -> dict[int, list[PersonPeriod]]:
    """{person_id: periodes oplopend op ingangsmaand}."""
    periods = (
        db.query(PersonPeriod).options(selectinload(PersonPeriod.amounts))
        .filter(PersonPeriod.user_id == user_id)
        .order_by(PersonPeriod.start_date).all()
    )
    by_person: dict[int, list[PersonPeriod]] = {}
    for period in periods:
        by_person.setdefault(period.person_id, []).append(period)
    return by_person


def valid_period(periods: list[PersonPeriod], day: datetime.date) -> PersonPeriod | None:
    """De laatste periode die op of vóór `day` ingaat (`periods` oplopend gesorteerd)."""
    found = None
    for period in periods:
        if period.start_date > day:
            break
        found = period
    return found


def summarize(period: PersonPeriod, items: list[AgreementItem]) -> dict:
    """Totalen van één periode. Zonder netto inkomen blijven percentage en restant leeg (None)."""
    private_ids = {item.id for item in items if item.is_private}
    known_ids = {item.id for item in items}
    amounts = {a.item_id: a.amount or ZERO for a in period.amounts if a.item_id in known_ids}
    total = sum((v for k, v in amounts.items() if k not in private_ids), ZERO)
    private_total = sum((v for k, v in amounts.items() if k in private_ids), ZERO)
    excluded = period.excluded_amount or ZERO
    net = period.net_amount
    base = None if net is None else net - excluded
    return {
        "period": period,
        "net": net,
        "gross": period.gross_amount,
        "parttime": period.parttime_pct,
        "excluded": excluded,
        "amounts": amounts,
        "total": total,
        "private_total": private_total,
        "base": base,
        "pct": (total / base * 100) if base is not None and base > 0 else None,
        "rest": None if base is None else base - total,
        "free": None if base is None else base - total - private_total,
    }


def items_in_use(periods_by_person: dict[int, list[PersonPeriod]]) -> set[int]:
    return {
        a.item_id
        for periods in periods_by_person.values() for period in periods for a in period.amounts
        if a.amount
    }


def build_overview(db: Session, user_id: int) -> dict:
    """Het afsprakenoverzicht: per ingangsmaand (van wie dan ook) één kolom per persoon."""
    persons = load_persons(db, user_id)
    items = load_items(db, user_id)
    by_person = load_periods(db, user_id)
    used = items_in_use(by_person)
    shown = [item for item in items if item.is_active or item.id in used]
    starts = sorted({p.start_date for periods in by_person.values() for p in periods})
    columns = []
    for start in starts:
        cells = []
        for person in persons:
            period = valid_period(by_person.get(person.id, []), start)
            cells.append({
                "person": person,
                "summary": summarize(period, items) if period else None,
                "own": bool(period and period.start_date == start),
            })
        columns.append({"start": start, "month": month_value(start), "cells": cells})
    return {
        "persons": persons,
        "all_items": items,
        "shared_items": [i for i in shown if not i.is_private],
        "private_items": [i for i in shown if i.is_private],
        "used_item_ids": used,
        "columns": columns,
        "has_gross": any(
            p.gross_amount is not None for periods in by_person.values() for p in periods
        ),
        "has_excluded": any(
            p.excluded_amount for periods in by_person.values() for p in periods
        ),
    }


def build_months(db: Session, user_id: int, year: int) -> list[dict]:
    """Per persoon twaalf maanden: netto, eenmalig, bijdragen, privé posten en wat overblijft."""
    persons = load_persons(db, user_id)
    items = load_items(db, user_id)
    by_person = load_periods(db, user_id)
    extras = (
        db.query(IncomeExtra)
        .filter(IncomeExtra.user_id == user_id, IncomeExtra.year == year)
        .order_by(IncomeExtra.month, IncomeExtra.id).all()
    )
    result = []
    for person in persons:
        periods = by_person.get(person.id, [])
        person_extras = [e for e in extras if e.person_id == person.id]
        if not periods and not person_extras:
            continue
        rows = []
        totals = {"net": ZERO, "extra": ZERO, "total": ZERO, "private": ZERO, "rest": ZERO}
        complete = True
        for month in range(1, 13):
            period = valid_period(periods, datetime.date(year, month, 1))
            summary = summarize(period, items) if period else None
            month_extras = [e for e in person_extras if e.month == month]
            extra_total = sum((e.amount for e in month_extras), ZERO)
            base = summary["base"] if summary else None
            total = summary["total"] if summary else ZERO
            private_total = summary["private_total"] if summary else ZERO
            rest = None if base is None else base + extra_total - total - private_total
            rows.append({
                "month": month,
                "net": base,
                "extras": month_extras,
                "extra_total": extra_total,
                "total": total,
                "private": private_total,
                "rest": rest,
                "starts_here": bool(period and period.start_date == datetime.date(year, month, 1)),
            })
            if rest is None:
                complete = False   # maand zonder inkomen telt in geen enkele kolom mee
            else:
                totals["net"] += base
                totals["extra"] += extra_total
                totals["total"] += total
                totals["private"] += private_total
                totals["rest"] += rest
        result.append({"person": person, "rows": rows, "totals": totals, "complete": complete})
    return result
