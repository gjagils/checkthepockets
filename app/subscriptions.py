"""Abonnementen herkennen uit transacties en het opzeggen voorbereiden (ACT-62).

Geen AI en geen externe dienst: de herkenning draait op de eigen transacties. Een reeks betalingen aan
dezelfde tegenpartij telt als abonnement wanneer het ritme vast is (week, vier weken, maand, twee
maanden, kwartaal, half jaar of jaar) en het bedrag nauwelijks wisselt. Lukt dat niet voor alle
betalingen aan een tegenpartij samen (twee abonnementen bij één partij, of een abonnement naast losse
aankopen), dan proberen we het per exact bedrag. Bij een winkel waar je vaak komt vragen we dan een
betaling extra, zodat twee toevallig gelijke kassabonnen geen abonnement worden.

`counterparty` en `description` zijn versleuteld, dus groeperen gebeurt in Python (zoals in
`category_suggest`). De app kan zelf niets opzeggen: de pagina wijst de weg en legt vast wat de
gebruiker heeft gedaan.
"""
from __future__ import annotations

import calendar
import datetime
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from statistics import median

from sqlalchemy.orm import Session, joinedload

from app import clock
from app.ai_suggest import parse_description
from app.category_suggest import merchant_hash, merchant_name
from app.models import Account, SubscriptionMark, Transaction
from app.subscription_providers import (
    FIXED_COST_KINDS, KIND_LABELS, Provider, find_provider, kind_from_category, kind_from_name,
)

# Hoe ver we terugkijken: ruim twee jaar, zodat een jaarabonnement twee keer voorkomt.
LOOKBACK_DAYS = 800
# Een afschrijving zoveel dagen na de opzegdatum is reden om te waarschuwen (opzegtermijn van een maand plus marge).
CHARGE_AFTER_CANCEL_DAYS = 35
# Gestopte reeksen zonder markering tonen we zo lang nog onder "Gestopt".
ENDED_VISIBLE_DAYS = 120
AMOUNT_STEP = Decimal("0.20")      # twee opeenvolgende betalingen mogen zoveel verschillen
# Meer losse betalingen dan dit bij dezelfde tegenpartij: per bedrag is dan een betaling extra nodig.
NOISY_COUNTERPARTY = 12
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Cadence:
    code: str
    label: str            # "per maand"
    days: int             # typische afstand tussen twee betalingen
    months: int           # voor de volgende datum; 0 = reken in dagen
    median_low: float     # de mediaan van de tussenpozen moet hierbinnen vallen
    median_high: float
    fit_low: int          # een losse tussenpoos telt als "op ritme" binnen deze grenzen
    fit_high: int
    per_year: int
    min_payments: int


CADENCES: tuple[Cadence, ...] = (
    Cadence("weekly", "per week", 7, 0, 6, 8, 5, 9, 52, 4),
    Cadence("four_weekly", "per 4 weken", 28, 0, 26, 28.4, 24, 32, 13, 4),
    Cadence("monthly", "per maand", 30, 1, 28.5, 34.5, 24, 38, 12, 3),
    Cadence("bimonthly", "per 2 maanden", 61, 2, 55, 67, 52, 70, 6, 3),
    Cadence("quarterly", "per kwartaal", 91, 3, 84, 98, 78, 104, 4, 3),
    Cadence("half_yearly", "per half jaar", 182, 6, 170, 196, 160, 205, 2, 2),
    Cadence("yearly", "per jaar", 365, 12, 350, 380, 335, 395, 1, 2),
)


@dataclass
class Payment:
    date: datetime.date
    amount: Decimal                 # positief: wat er is afgeschreven
    account_id: int | None = None
    category_text: str = ""         # "Hoofdcategorie Subcategorie" van de gebruiker, voor de soort


@dataclass
class Subscription:
    key: str
    name: str
    cadence: Cadence
    payments: list[Payment]
    kind: str = "other"
    provider: Provider | None = None
    active: bool = True
    next_expected: datetime.date | None = None
    previous_amount: Decimal | None = None      # prijs voor de laatste wijziging
    price_changed_on: datetime.date | None = None
    mark: SubscriptionMark | None = None
    charged_after_cancel: datetime.date | None = None
    account_names: list[str] = field(default_factory=list)
    account_iban: str | None = None

    @property
    def amount(self) -> Decimal:
        return self.payments[-1].amount

    @property
    def yearly_cost(self) -> Decimal:
        return (self.amount * self.cadence.per_year).quantize(CENT)

    @property
    def monthly_cost(self) -> Decimal:
        return (self.amount * self.cadence.per_year / 12).quantize(CENT)

    @property
    def first_date(self) -> datetime.date:
        return self.payments[0].date

    @property
    def last_date(self) -> datetime.date:
        return self.payments[-1].date

    @property
    def count(self) -> int:
        return len(self.payments)

    @property
    def kind_label(self) -> str:
        return KIND_LABELS.get(self.kind, KIND_LABELS["other"])

    @property
    def is_fixed_cost(self) -> bool:
        return self.kind in FIXED_COST_KINDS

    @property
    def price_change(self) -> Decimal | None:
        return None if self.previous_amount is None else self.amount - self.previous_amount

    @property
    def status(self) -> str:
        """"cancelled", "ignored", "active" of "ended" (bepaalt in welke lijst het abonnement staat)."""
        if self.mark is not None:
            return self.mark.status
        return "active" if self.active else "ended"


# ---------------------------------------------------------------------------
# Herkenning (zonder database)
# ---------------------------------------------------------------------------

def _stable_amounts(payments: list[Payment]) -> bool:
    """Bedragen wisselen nauwelijks: een prijsverhoging mag, boodschappen niet."""
    pairs = list(zip(payments, payments[1:]))
    steady = sum(1 for a, b in pairs if abs(b.amount - a.amount) <= a.amount * AMOUNT_STEP)
    return steady / len(pairs) >= 0.7


def series_cadence(payments: list[Payment], *, strict: bool = False, extra_payments: int = 0) -> Cadence | None:
    """Het ritme van een reeks betalingen (oplopend op datum), of None als er geen vast ritme is.

    `strict` (per bedrag, na een mislukte poging voor de hele tegenpartij) eist dat vrijwel elke
    tussenpoos klopt; `extra_payments` vraagt meer betalingen dan het ritme normaal nodig heeft.
    """
    if len(payments) < 2:
        return None
    intervals = [(b.date - a.date).days for a, b in zip(payments, payments[1:])]
    mid = median(intervals)
    cadence = next((c for c in CADENCES if c.median_low <= mid <= c.median_high), None)
    if cadence is None or len(payments) < cadence.min_payments + extra_payments:
        return None
    on_beat = sum(1 for days in intervals if cadence.fit_low <= days <= cadence.fit_high)
    if on_beat / len(intervals) < (0.8 if strict else 0.75):
        return None
    return cadence if _stable_amounts(payments) else None


def _same_amount_groups(payments: list[Payment]) -> list[list[Payment]]:
    groups: dict[Decimal, list[Payment]] = {}
    for payment in payments:
        groups.setdefault(payment.amount, []).append(payment)
    return [sorted(group, key=lambda p: p.date) for group in groups.values()]


def find_series(payments: list[Payment]) -> list[tuple[Cadence, list[Payment]]]:
    """Alle abonnementsreeksen binnen de betalingen aan één tegenpartij."""
    ordered = sorted(payments, key=lambda p: p.date)
    cadence = series_cadence(ordered)
    if cadence:
        return [(cadence, ordered)]
    found = []
    for group in _same_amount_groups(ordered):
        noisy = len(ordered) - len(group) > NOISY_COUNTERPARTY
        cadence = series_cadence(group, strict=True, extra_payments=1 if noisy else 0)
        if cadence:
            found.append((cadence, group))
    return found


def add_months(day: datetime.date, months: int) -> datetime.date:
    index = day.year * 12 + (day.month - 1) + months
    year, month = index // 12, index % 12 + 1
    return datetime.date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def next_payment_date(cadence: Cadence, last: datetime.date) -> datetime.date:
    return add_months(last, cadence.months) if cadence.months else last + datetime.timedelta(days=cadence.days)


def is_active(cadence: Cadence, last: datetime.date, today: datetime.date) -> bool:
    """Loopt nog zolang de volgende betaling niet duidelijk is uitgebleven."""
    grace = min(45, max(10, cadence.days // 2))
    return (today - last).days <= cadence.days + grace


def _price_change(payments: list[Payment]) -> tuple[Decimal | None, datetime.date | None]:
    """De vorige prijs en de datum van de eerste betaling tegen de huidige prijs."""
    current = payments[-1].amount
    changed_on = payments[-1].date
    for payment in reversed(payments[:-1]):
        if abs(payment.amount - current) > max(CENT, current * Decimal("0.01")):
            return payment.amount, changed_on
        changed_on = payment.date
    return None, None


def _kind(name: str, provider: Provider | None, payments: list[Payment]) -> str:
    if provider:
        return provider.kind
    by_name = kind_from_name(name)
    if by_name:
        return by_name
    texts = Counter(p.category_text for p in payments if p.category_text)
    return (kind_from_category(texts.most_common(1)[0][0]) if texts else None) or "other"


def detect_subscriptions(
    payments_by_name: dict[str, list[Payment]], display_names: dict[str, str], today: datetime.date,
) -> list[Subscription]:
    """Abonnementen uit betalingen per genormaliseerde tegenpartij; duurste per jaar eerst."""
    result: list[Subscription] = []
    for name, payments in payments_by_name.items():
        provider = find_provider(name)
        seen: set[str] = set()
        series = sorted(find_series(payments), key=lambda item: (-len(item[1]), -item[1][-1].amount))
        for cadence, rows in series:
            # Stabiele sleutel per tegenpartij en ritme; een tweede reeks met hetzelfde ritme krijgt het bedrag erbij.
            base = f"subscription|{name}|{cadence.code}"
            key_source = base if base not in seen else f"{base}|{rows[-1].amount.quantize(Decimal('1'))}"
            seen.add(base)
            previous, changed_on = _price_change(rows)
            result.append(Subscription(
                key=merchant_hash(key_source),
                name=provider.name if provider and not provider.use_own_name else display_names.get(name, name),
                cadence=cadence,
                payments=rows,
                kind=_kind(name, provider, rows),
                provider=provider,
                active=is_active(cadence, rows[-1].date, today),
                next_expected=next_payment_date(cadence, rows[-1].date),
                previous_amount=previous,
                price_changed_on=changed_on,
            ))
    result.sort(key=lambda s: (-s.yearly_cost, s.name.lower()))
    return result


# ---------------------------------------------------------------------------
# Laden uit de database
# ---------------------------------------------------------------------------

def _display_name(tx: Transaction) -> str:
    return (tx.counterparty or "").strip() or (parse_description(tx.description or "")["merchant"] or "").strip()


def _category_text(tx: Transaction) -> str:
    category = tx.category
    if category is None:
        return ""
    parent = category.parent.name if category.parent else ""
    return f"{parent} {category.name}".strip()


def load_subscriptions(db: Session, user_id: int, today: datetime.date | None = None) -> list[Subscription]:
    """Herkende abonnementen van een gebruiker, met markeringen (opgezegd, verborgen) en rekeningnaam."""
    today = today or clock.today_nl()
    split_parent_ids = (
        db.query(Transaction.parent_id).filter(Transaction.parent_id.isnot(None)).distinct().scalar_subquery()
    )
    transactions = (
        db.query(Transaction)
        .join(Account)
        .options(joinedload(Transaction.category))
        .filter(
            Account.user_id == user_id,
            Transaction.date >= today - datetime.timedelta(days=LOOKBACK_DAYS),
            Transaction.date <= today,
            Transaction.amount < 0,
            Transaction.is_excluded == 0,
            Transaction.is_projected == 0,
            Transaction.transfer_id.is_(None),          # overboekingen tussen eigen rekeningen
            Transaction.id.notin_(split_parent_ids),    # de delen tellen, niet de gesplitste creditcardafschrijving
        )
        .all()
    )

    payments_by_name: dict[str, list[Payment]] = {}
    raw_names: dict[str, Counter] = {}
    for tx in transactions:
        category = tx.category
        if category is not None and (category.exclude_from_totals or category.exclude_from_budget):
            continue  # sparen, beleggen en overboekingen zijn geen abonnement
        name = merchant_name(tx)
        if not name:
            continue
        payments_by_name.setdefault(name, []).append(
            Payment(tx.date, abs(Decimal(tx.amount)), tx.account_id, _category_text(tx))
        )
        raw_names.setdefault(name, Counter())[_display_name(tx)] += 1
    display_names = {name: counts.most_common(1)[0][0] or name for name, counts in raw_names.items()}

    subscriptions = detect_subscriptions(payments_by_name, display_names, today)
    if not subscriptions:
        return []

    accounts = {a.id: a for a in db.query(Account).filter(Account.user_id == user_id).all()}
    marks = {
        mark.subscription_key: mark
        for mark in db.query(SubscriptionMark).filter(SubscriptionMark.user_id == user_id).all()
    }
    for sub in subscriptions:
        used = Counter(p.account_id for p in sub.payments[-6:] if p.account_id in accounts)
        sub.account_names = [accounts[account_id].name for account_id, _ in used.most_common()]
        last_account = accounts.get(sub.payments[-1].account_id)
        sub.account_iban = last_account.iban if last_account else None
        sub.mark = marks.get(sub.key)
        if sub.mark and sub.mark.status == "cancelled" and sub.mark.cancelled_on:
            limit = sub.mark.cancelled_on + datetime.timedelta(days=CHARGE_AFTER_CANCEL_DAYS)
            late = [p.date for p in sub.payments if p.date > limit]
            sub.charged_after_cancel = max(late) if late else None
    return subscriptions


# ---------------------------------------------------------------------------
# Overzicht en opzegbericht
# ---------------------------------------------------------------------------

@dataclass
class Overview:
    active: list[Subscription]          # lopende abonnementen
    fixed_costs: list[Subscription]     # lopende vaste lasten die geen abonnement zijn
    cancelled: list[Subscription]
    ended: list[Subscription]           # onlangs vanzelf gestopt
    ignored: list[Subscription]
    monthly_total: Decimal
    yearly_total: Decimal
    cancelled_yearly: Decimal
    by_kind: list[dict]                 # [{"label", "count", "monthly"}], duurste soort eerst


def build_overview(subscriptions: list[Subscription], today: datetime.date | None = None) -> Overview:
    today = today or clock.today_nl()
    by_status: dict[str, list[Subscription]] = {"active": [], "ended": [], "cancelled": [], "ignored": []}
    for sub in subscriptions:
        by_status[sub.status].append(sub)
    active = [s for s in by_status["active"] if not s.is_fixed_cost]
    fixed = [s for s in by_status["active"] if s.is_fixed_cost]
    ended = [s for s in by_status["ended"] if (today - s.last_date).days <= s.cadence.days + ENDED_VISIBLE_DAYS]

    kinds: dict[str, dict] = {}
    for sub in active:
        row = kinds.setdefault(sub.kind, {"label": sub.kind_label, "count": 0, "monthly": Decimal("0")})
        row["count"] += 1
        row["monthly"] += sub.monthly_cost
    return Overview(
        active=active,
        fixed_costs=fixed,
        cancelled=by_status["cancelled"],
        ended=ended,
        ignored=by_status["ignored"],
        monthly_total=sum((s.monthly_cost for s in active), Decimal("0")),
        yearly_total=sum((s.yearly_cost for s in active), Decimal("0")),
        cancelled_yearly=sum((s.yearly_cost for s in by_status["cancelled"]), Decimal("0")),
        by_kind=sorted(kinds.values(), key=lambda row: -row["monthly"]),
    )


def _euro(amount: Decimal) -> str:
    whole, cents = f"{amount.quantize(CENT):,.2f}".split(".")
    return f"€ {whole.replace(',', '.')},{cents}"


def cancellation_subject(sub: Subscription) -> str:
    return f"Opzegging {sub.name}"


def cancellation_letter(sub: Subscription, today: datetime.date | None = None) -> str:
    """Opzegbericht om te mailen of te versturen; de gebruiker vult naam en klantnummer zelf in."""
    today = today or clock.today_nl()
    last = sub.payments[-1]
    charge = f"{_euro(last.amount)} op {last.date.strftime('%d-%m-%Y')}"
    if sub.account_iban:
        charge += f", van rekening {sub.account_iban}"
    lines = [
        "Geachte heer, mevrouw,",
        "",
        f"Hierbij zeg ik mijn abonnement of lidmaatschap bij {sub.name} op, per de eerst mogelijke datum.",
        "",
        "Gegevens om mij te vinden:",
        "- Naam: [je naam]",
        "- Adres: [je adres]",
        "- Klant- of lidnummer: [invullen als je dat hebt]",
        f"- Laatste afschrijving: {charge}",
        "",
        "Ik trek mijn machtiging voor automatische incasso in vanaf de einddatum.",
        "Wilt u de opzegging en de einddatum schriftelijk aan mij bevestigen?",
        "",
        "Met vriendelijke groet,",
        "",
        "[je naam]",
        today.strftime("%d-%m-%Y"),
    ]
    return "\n".join(lines)
