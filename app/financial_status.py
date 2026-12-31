"""Liggen we financieel op schema? Samenvatting voor de status-API (ACT-63).

Twee vragen, met dezelfde cijfers als de pagina's:

1. **Vermogen tegenover het jaarplan** (Portfolio › Vermogensprognose): de stand aan het begin van
   deze maand en de verwachte stand in december, elk tegenover het plan dat op 1 januari is vastgelegd.
2. **Budget van deze maand** (Budgetten): uitgegeven plus nog verwachte vaste lasten tegenover het
   budget, en het tempo van de overige uitgaven tegenover hoe ver de maand is.

De drempels hieronder zijn een eigen keuze, geen norm. Zonder plan of zonder budget is het oordeel
"unknown"; de samenvatting zegt dan wat er ontbreekt.
"""
from __future__ import annotations

import calendar
import datetime
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app import clock
from app.models import Account, Budget, Category, Transaction
from app.recurring_service import sync_projected_transactions
from app.transaction_queries import inbox_count
from app.transfer_scope import not_internal_transfer
from app.wealth_forecast import build_wealth_forecast
from app.wealth_plan_service import get_wealth_plan_entries

ZERO = Decimal("0")
# Vermogen: verschil met het plan als aandeel van het plan.
WEALTH_AHEAD = Decimal("0.02")       # 2% of meer boven plan
WEALTH_ATTENTION = Decimal("-0.02")  # meer dan 2% onder plan
WEALTH_BEHIND = Decimal("-0.05")     # meer dan 5% onder plan
# Budget: zoveel mag het tempo van de overige uitgaven voorlopen op de maand.
PACE_MARGIN = Decimal("0.15")
# Zoveel dagen zonder nieuwe transactie: de cijfers lopen mogelijk achter.
STALE_AFTER_DAYS = 7

_ORDER = {"unknown": 0, "ahead": 1, "on_track": 1, "attention": 2, "behind": 3}
# Velden met een bedrag in euro; een sleutel zonder "bedragen meesturen" krijgt ze niet.
AMOUNT_FIELDS = {
    "plan", "actual", "difference", "budget", "spent", "expected", "remaining",
    "fixed", "variable_spent", "variable_budget",
}


def wealth_status(actual: Decimal, plan: Decimal | None) -> tuple[str, Decimal | None]:
    """Oordeel en verschil als aandeel van het plan."""
    if plan is None or plan <= 0:
        return "unknown", None
    share = (actual - plan) / plan
    if share >= WEALTH_AHEAD:
        return "ahead", share
    if share < WEALTH_BEHIND:
        return "behind", share
    if share < WEALTH_ATTENTION:
        return "attention", share
    return "on_track", share


def _wealth_point(actual: Decimal, plan: Decimal | None) -> dict:
    status, share = wealth_status(actual, plan)
    return {
        "status": status,
        "plan": plan,
        "actual": actual,
        "difference": None if plan is None else actual - plan,
        "difference_pct": None if share is None else share * 100,
    }


def build_wealth(db: Session, user_id: int, today: datetime.date) -> dict:
    """Stand nu (begin van deze maand) en verwacht in december, samen en per persoon."""
    forecast = build_wealth_forecast(db, user_id, today.year, today=today)
    entries = get_wealth_plan_entries(db, user_id, today.year)
    persons = forecast["persons"]

    def plan_for(person_id: int, month: int) -> Decimal | None:
        entry = entries.get((person_id, month))
        return Decimal(entry.total_amount) if entry else None

    def together_plan(month: int) -> Decimal | None:
        values = [Decimal(e.total_amount) for (_, m), e in entries.items() if m == month]
        return sum(values, ZERO) if values else None

    return {
        "year": today.year,
        "month": today.month,
        "has_plan": bool(entries),
        "together": {
            "now": _wealth_point(forecast["together"][today.month]["total"], together_plan(today.month)),
            "year_end": _wealth_point(forecast["together"][12]["total"], together_plan(12)),
        },
        "persons": [
            {
                "name": person.name,
                "now": _wealth_point(forecast["per_person"][person.id][today.month]["total"],
                                     plan_for(person.id, today.month)),
                "year_end": _wealth_point(forecast["per_person"][person.id][12]["total"], plan_for(person.id, 12)),
            }
            for person in persons
        ],
    }


def month_budget_totals(db: Session, user_id: int, year: int, month: int) -> dict:
    """Totalen van de budgetpagina voor alle rekeningen: budget, uitgegeven (met verwacht) en het vaste deel.

    Zelfde telling als `budgets.budget_overview`: alleen uitgavencategorieën die in het budget meetellen;
    heeft een hoofdcategorie subcategorieën, dan tellen alleen die. "Uitgegeven" bevat de verwachte
    (nog niet afgeschreven) terugkerende posten, zoals op de pagina.
    """
    categories = db.query(Category).filter(Category.user_id == user_id).all()
    children: dict[int, list[Category]] = {}
    for category in categories:
        if category.parent_id is not None:
            children.setdefault(category.parent_id, []).append(category)
    counted: set[int] = set()
    for parent in categories:
        if parent.parent_id is not None or parent.is_income or parent.exclude_from_budget:
            continue
        kids = [c for c in children.get(parent.id, []) if not c.is_income]
        if kids:
            counted.update(c.id for c in kids)
        else:
            counted.add(parent.id)

    budgets = db.query(Budget).filter(Budget.user_id == user_id, Budget.year == year, Budget.month == month).all()
    budget = sum((Decimal(b.amount) for b in budgets if b.category_id in counted), ZERO)

    is_recurring = Transaction.recurring_id.isnot(None)
    rows = (
        db.query(Transaction.category_id, Transaction.is_projected, is_recurring, func.sum(Transaction.amount))
        .join(Account, Account.id == Transaction.account_id)
        .join(Category, Category.id == Transaction.category_id)
        .filter(
            Account.user_id == user_id,
            func.extract("year", Transaction.date) == year,
            func.extract("month", Transaction.date) == month,
            Transaction.amount < 0,
            Transaction.is_excluded == 0,
            not_internal_transfer(None),
            Category.exclude_from_budget == 0,
        )
        .group_by(Transaction.category_id, Transaction.is_projected, is_recurring)
        .all()
    )
    spent = expected = fixed = ZERO
    for category_id, is_projected, linked, total in rows:
        if category_id not in counted:
            continue
        amount = abs(Decimal(str(total)))
        spent += amount
        if is_projected:
            expected += amount
        if is_projected or linked:
            fixed += amount
    return {"budget": budget, "spent": spent, "expected": expected, "fixed": fixed}


def budget_status(budget: Decimal, spent: Decimal, variable_spent: Decimal, variable_budget: Decimal,
                  month_progress: Decimal) -> str:
    if budget <= 0:
        return "unknown"
    if spent > budget:
        return "behind"
    if variable_spent <= 0:
        return "on_track"
    if variable_budget <= 0 or variable_spent / variable_budget > month_progress + PACE_MARGIN:
        return "attention"
    return "on_track"


def build_budget(db: Session, user_id: int, today: datetime.date) -> dict:
    # Zelfde afgeleide toestand als de budgetpagina: verwachte posten van deze maand bijwerken.
    sync_projected_transactions(user_id, today.year, today.month, db)
    totals = month_budget_totals(db, user_id, today.year, today.month)
    budget, spent, fixed = totals["budget"], totals["spent"], totals["fixed"]
    variable_spent = spent - fixed
    variable_budget = budget - fixed
    days = calendar.monthrange(today.year, today.month)[1]
    progress = Decimal(today.day) / Decimal(days)
    return {
        "year": today.year,
        "month": today.month,
        "status": budget_status(budget, spent, variable_spent, variable_budget, progress),
        "budget": budget,
        "spent": spent,
        "expected": totals["expected"],
        "remaining": budget - spent,
        "fixed": fixed,
        "variable_spent": variable_spent,
        "variable_budget": variable_budget,
        "used_pct": spent / budget * 100 if budget > 0 else None,
        "variable_used_pct": variable_spent / variable_budget * 100 if variable_budget > 0 else None,
        "month_progress_pct": progress * 100,
    }


def build_data_quality(db: Session, user_id: int, today: datetime.date) -> dict:
    last = (
        db.query(func.max(Transaction.date))
        .join(Account)
        .filter(Account.user_id == user_id, Transaction.is_projected == 0, Transaction.date <= today)
        .scalar()
    )
    days = (today - last).days if last else None
    return {
        "last_transaction_date": last,
        "days_since_last_transaction": days,
        "stale": days is None or days > STALE_AFTER_DAYS,
        "uncategorized": inbox_count(db, user_id),
    }


def _worst(*statuses: str) -> str:
    worst = max(statuses, key=lambda s: _ORDER[s])
    return "on_track" if worst == "ahead" else worst


def _euro(amount: Decimal) -> str:
    whole = f"{abs(amount):,.0f}".replace(",", ".")
    return f"€ {whole}"


def _pct(value: Decimal) -> str:
    return f"{abs(value):.1f}".replace(".", ",") + "%"


def _wealth_sentence(label: str, point: dict, amounts: bool, when: str) -> str | None:
    if point["status"] == "unknown":
        return None
    difference, pct = point["difference"], point["difference_pct"]
    if abs(pct) < Decimal("0.05"):
        return f"{label} ligt {when} op plan."
    size = f"{_euro(difference)} ({_pct(pct)})" if amounts else _pct(pct)
    return f"{label} ligt {when} {size} {'boven' if difference > 0 else 'onder'} plan."


def build_summary(wealth: dict, budget: dict, data: dict, amounts: bool) -> list[str]:
    """Korte Nederlandse zinnen, klaar om te tonen."""
    lines: list[str] = []
    if not wealth["has_plan"]:
        lines.append(f"Er is geen vermogensplan voor {wealth['year']} vastgelegd.")
    else:
        for sentence in (
            _wealth_sentence("Het vermogen", wealth["together"]["now"], amounts, "nu"),
            _wealth_sentence("De verwachting voor december", wealth["together"]["year_end"], amounts, ""),
        ):
            if sentence:
                lines.append(sentence.replace("  ", " "))

    if budget["status"] == "unknown":
        lines.append("Er is geen budget voor deze maand.")
    else:
        used, progress = budget["used_pct"], budget["month_progress_pct"]
        if budget["status"] == "behind":
            over = f"{_euro(-budget['remaining'])} " if amounts else ""
            lines.append(f"Het budget van deze maand is {over}overschreden ({used:.0f}% gebruikt).".replace("  ", " "))
        else:
            left = f"; er is nog {_euro(budget['remaining'])} over" if amounts else ""
            lines.append(f"Van het budget is {used:.0f}% gebruikt op {progress:.0f}% van de maand{left}.")
        if budget["status"] == "attention":
            lines.append("De dagelijkse uitgaven lopen voor op de maand.")

    if data["last_transaction_date"] is None:
        lines.append("Er zijn nog geen transacties.")
    elif data["stale"]:
        lines.append(f"Let op: de laatste transactie is van {data['days_since_last_transaction']} dagen geleden.")
    return lines


def _plain(value, amounts: bool):
    """Maak de boom JSON-klaar: Decimal naar float (2 decimalen), datums naar ISO, bedragen eventueel weg."""
    if isinstance(value, dict):
        return {
            key: _plain(item, amounts)
            for key, item in value.items()
            if amounts or key not in AMOUNT_FIELDS or isinstance(item, (dict, list))
        }
    if isinstance(value, list):
        return [_plain(item, amounts) for item in value]
    if isinstance(value, Decimal):
        return float(round(value, 2))
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return value


def _same_person(name: str, wanted: str) -> bool:
    def squash(text: str) -> str:
        return "".join(ch for ch in text.lower() if ch.isalnum())
    return squash(name) == squash(wanted)


def build_status(db: Session, user_id: int, *, include_amounts: bool, person: str | None = None,
                 today: datetime.date | None = None) -> dict:
    """Het antwoord van `GET /api/v1/status`."""
    today = today or clock.today_nl()
    wealth = build_wealth(db, user_id, today)
    budget = build_budget(db, user_id, today)
    data = build_data_quality(db, user_id, today)
    if person:
        wealth["persons"] = [row for row in wealth["persons"] if _same_person(row["name"], person)]
    overall = _worst(wealth["together"]["now"]["status"], wealth["together"]["year_end"]["status"], budget["status"])
    return _plain({
        "as_of": today,
        "generated_at": clock.now_utc().replace(microsecond=0).isoformat() + "Z",
        "overall": overall,
        "summary": build_summary(wealth, budget, data, include_amounts),
        "wealth": wealth,
        "budget": budget,
        "data": data,
        "amounts_included": include_amounts,
    }, include_amounts)
