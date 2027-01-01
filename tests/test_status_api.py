"""ACT-63: alleen-lezen status-API met API-sleutel, en het beheer van sleutels op de instellingenpagina."""
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app import rate_limit
from app.api_keys import MAX_KEYS_PER_USER, create_api_key, hash_key
from app.auth import create_session_cookie, hash_password
from app.financial_status import budget_status, build_status, month_budget_totals, wealth_status
from app.main import app
from app.models import (
    Account, ApiKey, Budget, Category, Person, RecurringTransaction, Transaction, User, WealthPlan, WealthPlanEntry,
)
from app.template_config import templates

D = Decimal
TODAY = date(2026, 12, 15)


@pytest.fixture(autouse=True)
def _clean_rate_limits(monkeypatch):
    rate_limit._buckets.clear()
    monkeypatch.setattr("app.clock.today_nl", lambda: TODAY)
    yield
    rate_limit._buckets.clear()


def _user(db, name="eigenaar"):
    user = User(username=name, password_hash=hash_password("x" * 10))
    db.add(user)
    db.flush()
    return user


def _world(db, *, plan_total="9500"):
    """Vermogen 10.000 tegenover een plan; budget 1.550 met 1.250 uitgegeven (waarvan 950 vast, 50 nog verwacht)."""
    user = _user(db)
    gerdjan = Person(user_id=user.id, name="Gerd-Jan", sort_order=0)
    anna = Person(user_id=user.id, name="Anna", sort_order=1)
    db.add_all([gerdjan, anna])
    checking = Account(user_id=user.id, name="Betaal", bank="abn_amro", iban="NL91ABNA0417164300", kind="payment")
    savings = Account(user_id=user.id, name="Spaar", bank="bunq", iban="NL81BUNQ2088619097", kind="savings")
    db.add_all([checking, savings])
    db.flush()
    savings.owners = [gerdjan]

    groceries = Category(user_id=user.id, name="Boodschappen")
    housing = Category(user_id=user.id, name="Wonen")
    income = Category(user_id=user.id, name="Inkomen", is_income=1)
    transfers = Category(user_id=user.id, name="Overboekingen", exclude_from_budget=1, exclude_from_totals=1)
    db.add_all([groceries, housing, income, transfers])
    db.flush()
    rent = Category(user_id=user.id, name="Huur", parent_id=housing.id)
    internet = Category(user_id=user.id, name="Internet", parent_id=housing.id)
    db.add_all([rent, internet])
    db.flush()
    for category, amount in [(groceries, "600"), (rent, "900"), (internet, "50"), (housing, "5000"), (income, "3000")]:
        db.add(Budget(user_id=user.id, category_id=category.id, year=2026, month=12, amount=D(amount)))

    rent_item = RecurringTransaction(user_id=user.id, account_id=checking.id, name="Huur", amount_expected=D("-900"),
                                     frequency="monthly", is_active=1, counterparty="Verhuurder", category_id=rent.id,
                                     start_date=date(2026, 1, 1))
    internet_item = RecurringTransaction(user_id=user.id, account_id=checking.id, name="Internet", is_active=1,
                                         amount_expected=D("-50"), frequency="monthly", counterparty="Glasvezel BV",
                                         category_id=internet.id, start_date=date(2026, 1, 1))
    db.add_all([rent_item, internet_item])
    db.flush()

    def tx(n, account, day, amount, category=None, **extra):
        db.add(Transaction(account_id=account.id, date=day, amount=D(amount), counterparty=f"Partij {n}",
                           description=f"Omschrijving {n}", import_hash=f"status-{n}",
                           category_id=category.id if category else None, **extra))

    tx(1, savings, date(2026, 11, 20), "100.00", income, balance_after=D("10000.00"))
    tx(2, checking, date(2026, 12, 1), "-900.00", rent, recurring_id=rent_item.id)
    tx(3, checking, date(2026, 12, 5), "-200.00", groceries)
    tx(4, checking, date(2026, 12, 10), "-100.00", groceries)
    tx(5, checking, date(2026, 12, 12), "-500.00", transfers)
    tx(6, checking, date(2026, 12, 14), "3000.00", income)
    tx(7, checking, date(2026, 12, 13), "-40.00")                      # nog zonder categorie

    if plan_total:
        plan = WealthPlan(user_id=user.id, year=2026)
        db.add(plan)
        db.flush()
        for person, total in [(gerdjan, plan_total), (anna, "0")]:
            db.add(WealthPlanEntry(plan_id=plan.id, person_id=person.id, month=12, portfolio_amount=D("0"),
                                   savings_amount=D(total), total_amount=D(total)))
    db.commit()
    return user


def _key(db, user, *, amounts=False, name="Maatje"):
    _, raw = create_api_key(db, user.id, name, amounts)
    db.commit()
    return raw


def _api(raw=None, **params):
    headers = {"Authorization": f"Bearer {raw}"} if raw else {}
    return TestClient(app, follow_redirects=False).get("/api/v1/status", headers=headers, params=params)


def _session(user):
    client = TestClient(app, follow_redirects=False)
    client.cookies.set("session", create_session_cookie(user.id))
    return client


# --- oordelen -----------------------------------------------------------------

def test_wealth_status_thresholds():
    assert wealth_status(D("10000"), D("9500"))[0] == "ahead"
    assert wealth_status(D("10000"), D("10100"))[0] == "on_track"       # 1% onder plan valt binnen de marge
    assert wealth_status(D("9700"), D("10000"))[0] == "attention"
    assert wealth_status(D("9000"), D("10000"))[0] == "behind"
    assert wealth_status(D("9000"), None) == ("unknown", None)
    assert wealth_status(D("9000"), D("0")) == ("unknown", None)


def test_budget_status_looks_at_total_and_at_the_pace_of_daily_spending():
    half = D("0.5")
    assert budget_status(D("0"), D("10"), D("10"), D("0"), half) == "unknown"
    assert budget_status(D("1000"), D("1100"), D("300"), D("200"), half) == "behind"
    assert budget_status(D("1000"), D("700"), D("300"), D("600"), half) == "on_track"     # 50% op de helft
    assert budget_status(D("1000"), D("800"), D("400"), D("600"), half) == "attention"    # 67% op de helft
    assert budget_status(D("1000"), D("400"), D("0"), D("600"), half) == "on_track"
    assert budget_status(D("1000"), D("1000"), D("50"), D("0"), half) == "attention"      # vaste lasten vullen het budget


# --- zelfde cijfers als de pagina's ---------------------------------------------

def test_budget_totals_equal_the_budget_page(db, monkeypatch):
    user = _world(db)
    seen = {}
    original = templates.TemplateResponse

    def capture(request, name, context, **kwargs):
        seen.update(context)
        return original(request, name, context, **kwargs)

    monkeypatch.setattr(templates, "TemplateResponse", capture)
    assert _session(user).get("/budgets").status_code == 200           # werkt ook de verwachte posten bij
    totals = month_budget_totals(db, user.id, 2026, 12)
    assert totals["budget"] == seen["total_budgeted"] == D("1550")
    assert totals["spent"] == seen["total_spent"] == D("1250")
    assert (totals["expected"], totals["fixed"]) == (D("50"), D("950"))


def test_status_with_amounts(db):
    user = _world(db)
    status = build_status(db, user.id, include_amounts=True, today=TODAY)
    assert status["overall"] == "on_track" and status["as_of"] == "2026-12-15"
    now = status["wealth"]["together"]["now"]
    assert (now["status"], now["plan"], now["actual"], now["difference"]) == ("ahead", 9500.0, 10000.0, 500.0)
    assert now["difference_pct"] == 5.26
    assert [p["name"] for p in status["wealth"]["persons"]] == ["Gerd-Jan", "Anna"]
    budget = status["budget"]
    assert (budget["status"], budget["budget"], budget["spent"], budget["remaining"]) == ("on_track", 1550.0, 1250.0, 300.0)
    assert (budget["variable_spent"], budget["variable_budget"], budget["expected"]) == (300.0, 600.0, 50.0)
    assert budget["used_pct"] == 80.65 and budget["variable_used_pct"] == 50.0 and budget["month_progress_pct"] == 48.39
    assert status["data"] == {"last_transaction_date": "2026-12-14", "days_since_last_transaction": 1,
                              "stale": False, "uncategorized": 1}
    assert status["summary"] == [
        "Het vermogen ligt nu € 500 (5,3%) boven plan.",
        "De verwachting voor december ligt € 500 (5,3%) boven plan.",
        "Van het budget is 81% gebruikt op 48% van de maand; er is nog € 300 over.",
    ]


def test_status_without_amounts_has_no_euro_values_anywhere(db):
    user = _world(db)
    status = build_status(db, user.id, include_amounts=False, today=TODAY)
    assert status["amounts_included"] is False
    assert status["wealth"]["together"]["now"] == {"status": "ahead", "difference_pct": 5.26}
    assert set(status["budget"]) == {"year", "month", "status", "used_pct", "variable_used_pct", "month_progress_pct"}
    assert status["summary"][0] == "Het vermogen ligt nu 5,3% boven plan."
    assert "€" not in str(status) and "10000" not in str(status) and "1550" not in str(status)


def test_behind_plan_and_over_budget_make_the_overall_verdict_behind(db):
    user = _world(db, plan_total="11000")
    db.add(Transaction(account_id=db.query(Account).filter_by(name="Betaal").one().id, date=date(2026, 12, 14),
                       amount=D("-400.00"), counterparty="Feestwinkel", import_hash="status-feest",
                       category_id=db.query(Category).filter_by(name="Boodschappen").one().id))
    db.commit()
    status = build_status(db, user.id, include_amounts=True, today=TODAY)
    assert status["wealth"]["together"]["now"]["status"] == "behind"
    assert status["budget"]["status"] == "behind" and status["overall"] == "behind"
    assert "Het vermogen ligt nu € 1.000 (9,1%) onder plan." in status["summary"]
    assert "Het budget van deze maand is € 100 overschreden (106% gebruikt)." in status["summary"]


def test_without_plan_or_budget_the_verdict_is_unknown_and_says_what_is_missing(db):
    user = _user(db, "leeg")
    db.commit()
    status = build_status(db, user.id, include_amounts=True, today=TODAY)
    assert status["overall"] == "unknown" and status["wealth"]["has_plan"] is False
    assert status["summary"] == ["Er is geen vermogensplan voor 2026 vastgelegd.", "Er is geen budget voor deze maand.",
                                 "Er zijn nog geen transacties."]


def test_person_filter_ignores_case_and_punctuation(db):
    user = _world(db)
    status = build_status(db, user.id, include_amounts=True, person="gerdjan", today=TODAY)
    assert [p["name"] for p in status["wealth"]["persons"]] == ["Gerd-Jan"]
    assert build_status(db, user.id, include_amounts=True, person="niemand", today=TODAY)["wealth"]["persons"] == []


# --- API ------------------------------------------------------------------------

def test_api_needs_a_valid_key_and_a_session_cookie_is_not_enough(db):
    user = _world(db)
    assert _api().status_code == 401
    wrong = _api("ctp_" + "a" * 43)
    assert wrong.status_code == 401 and wrong.json() == {"ok": False, "error": "invalid_key"}
    assert wrong.headers["www-authenticate"] == "Bearer"
    assert _session(user).get("/api/v1/status").status_code == 401
    assert TestClient(app).get("/api/v1/status", params={"key": _key(db, user)}).status_code == 401   # nooit via de URL


def test_api_returns_the_status_without_amounts_by_default(db):
    user = _world(db)
    response = _api(_key(db, user))
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["ok"] is True and body["overall"] == "on_track" and body["amounts_included"] is False
    assert "plan" not in body["wealth"]["together"]["now"] and "€" not in response.text
    assert "Partij" not in response.text and "NL91ABNA" not in response.text      # geen transacties of IBAN's
    db.expire_all()
    assert db.query(ApiKey).one().last_used_at is not None


def test_api_with_amounts_and_person(db):
    user = _world(db)
    body = _api(_key(db, user, amounts=True), person="Gerd-Jan").json()
    assert body["wealth"]["together"]["now"]["actual"] == 10000.0
    assert [p["name"] for p in body["wealth"]["persons"]] == ["Gerd-Jan"]


def test_a_key_only_reads_its_own_users_data(db):
    user = _world(db)
    other = _user(db, "ander")
    db.commit()
    body = _api(_key(db, other, amounts=True)).json()
    assert body["overall"] == "unknown" and body["wealth"]["persons"] == []
    assert _api(_key(db, user, amounts=True)).json()["budget"]["budget"] == 1550.0


def test_revoked_key_and_deactivated_user_are_refused(db):
    user = _world(db)
    raw = _key(db, user)
    assert _api(raw).status_code == 200
    user.is_active = 0
    db.commit()
    assert _api(raw).status_code == 401
    user.is_active = 1
    db.query(ApiKey).delete()
    db.commit()
    assert _api(raw).status_code == 401


def test_only_the_hash_of_a_key_is_stored(db):
    user = _world(db)
    raw = _key(db, user)
    row = db.query(ApiKey).one()
    assert raw.startswith("ctp_") and len(raw) > 40
    assert row.key_hash == hash_key(raw) and row.hint == raw[:8]
    assert raw not in [str(value) for value in vars(row).values()]


def test_api_is_rate_limited_per_key_and_for_wrong_keys(db, monkeypatch):
    user = _world(db)
    raw = _key(db, user)
    monkeypatch.setattr("app.routers.api.REQUESTS_PER_MINUTE", 2)
    assert [_api(raw).status_code for _ in range(3)] == [200, 200, 429]
    monkeypatch.setattr("app.routers.api.FAILURES_PER_WINDOW", 2)
    assert [_api("ctp_" + "b" * 43).status_code for _ in range(3)] == [401, 401, 429]


def test_api_never_changes_data_except_expected_items_and_last_used(db):
    user = _world(db)
    raw = _key(db, user)
    before = db.query(Transaction).filter(Transaction.is_projected == 0).count()
    client = TestClient(app, follow_redirects=False)
    for method in ("post", "put", "delete", "patch"):
        assert getattr(client, method)("/api/v1/status", headers={"Authorization": f"Bearer {raw}"}).status_code == 405
    _api(raw)
    db.expire_all()
    assert db.query(Transaction).filter(Transaction.is_projected == 0).count() == before
    assert db.query(Budget).count() == 5


# --- sleutels beheren --------------------------------------------------------------

def test_create_shows_the_key_once_and_the_list_shows_only_a_hint(db):
    user = _world(db)
    client = _session(user)
    created = client.post("/settings/api-keys", data={"name": "Maatje", "include_amounts": "1"})
    assert created.status_code == 200 and created.headers["cache-control"] == "no-store"
    row = db.query(ApiKey).one()
    assert (row.name, bool(row.include_amounts), row.user_id) == ("Maatje", True, user.id)
    raw = created.text.split('id="new-api-key" value="')[1].split('"')[0]
    assert hash_key(raw) == row.key_hash and _api(raw).status_code == 200
    page = client.get("/settings").text
    assert raw not in page and f"{row.hint}…" in page and "Maatje" in page


def test_create_needs_a_name_and_has_a_maximum(db):
    user = _world(db)
    client = _session(user)
    assert client.post("/settings/api-keys", data={"name": "  "}).status_code == 400
    for i in range(MAX_KEYS_PER_USER):
        assert client.post("/settings/api-keys", data={"name": f"App {i}"}).status_code == 200
    full = client.post("/settings/api-keys", data={"name": "Te veel"})
    assert full.status_code == 400 and "Trek er eerst een in" in full.text
    assert db.query(ApiKey).count() == MAX_KEYS_PER_USER


def test_revoke_stops_the_key_and_others_cannot_revoke_it(db):
    user = _world(db)
    other = _user(db, "indringer")
    raw = _key(db, user)
    key_id = db.query(ApiKey).one().id
    assert _session(other).post(f"/settings/api-keys/{key_id}/revoke").status_code == 404
    assert _api(raw).status_code == 200
    revoked = _session(user).post(f"/settings/api-keys/{key_id}/revoke")
    assert revoked.status_code == 303 and "api_key=revoked" in revoked.headers["location"]
    assert _api(raw).status_code == 401
    assert TestClient(app, follow_redirects=False).post("/settings/api-keys", data={"name": "x"}).status_code == 302


def test_deleting_the_account_removes_its_keys(db):
    user = _world(db)
    raw = _key(db, user)
    db.query(Transaction).delete()
    db.commit()
    assert _session(user).post("/settings/delete-account", data={"confirm_password": "x" * 10}).status_code == 302
    assert db.query(ApiKey).count() == 0 and _api(raw).status_code == 401
