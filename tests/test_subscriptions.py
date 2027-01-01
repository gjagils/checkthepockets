"""ACT-62: abonnementen herkennen uit transacties, de pagina en het vastleggen van een opzegging."""
from datetime import date, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from app.auth import create_session_cookie, hash_password
from app.main import app
from app.models import Account, Category, SubscriptionMark, Transaction, User
from app.subscription_providers import find_provider, kind_from_category, kind_from_name
from app.subscriptions import (
    Payment, build_overview, cancellation_letter, detect_subscriptions, find_series, is_active,
    load_subscriptions, next_payment_date, series_cadence,
)

D = Decimal
TODAY = date(2026, 12, 31)


def monthly(amount, months, *, day=3, end=TODAY, account_id=1):
    """`months` maandbetalingen, de laatste in de maand van `end`."""
    payments = []
    for back in range(months - 1, -1, -1):
        index = end.year * 12 + (end.month - 1) - back
        payments.append(Payment(date(index // 12, index % 12 + 1, day), D(amount), account_id))
    return payments


# --- herkenning -------------------------------------------------------------

def test_monthly_fixed_amount_is_a_subscription():
    cadence = series_cadence(monthly("12.99", 6))
    assert cadence.code == "monthly"


def test_two_payments_are_not_enough_for_a_monthly_subscription():
    assert series_cadence(monthly("12.99", 2)) is None


def test_yearly_needs_only_two_payments_a_year_apart():
    payments = [Payment(date(2025, 11, 2), D("69.00")), Payment(date(2026, 11, 3), D("72.00"))]
    assert series_cadence(payments).code == "yearly"


def test_four_weekly_is_told_apart_from_monthly():
    payments = [Payment(date(2026, 6, 1) + timedelta(days=28 * i), D("24.99")) for i in range(6)]
    assert series_cadence(payments).code == "four_weekly"


def test_groceries_are_not_a_subscription():
    amounts = ["43.10", "87.55", "12.30", "64.00", "101.20", "23.75", "55.40", "71.15"]
    payments = [Payment(date(2026, 10, 1) + timedelta(days=7 * i), D(a)) for i, a in enumerate(amounts)]
    assert find_series(payments) == []


def test_irregular_payments_with_the_same_amount_are_not_a_subscription():
    days = [0, 3, 40, 44, 120, 131, 200]
    payments = [Payment(date(2026, 1, 5) + timedelta(days=d), D("9.50")) for d in days]
    assert find_series(payments) == []


def test_a_price_increase_keeps_one_subscription_and_reports_the_change():
    payments = monthly("10.99", 12, end=date(2026, 9, 30)) + monthly("13.99", 3)
    subs = detect_subscriptions({"netflix international": payments}, {}, TODAY)
    assert len(subs) == 1
    sub = subs[0]
    assert sub.amount == D("13.99") and sub.previous_amount == D("10.99")
    assert sub.price_change == D("3.00") and sub.price_changed_on == date(2026, 10, 3)
    assert sub.yearly_cost == D("167.88") and sub.monthly_cost == D("13.99")


def test_two_subscriptions_at_one_counterparty_are_split_by_amount():
    payments = monthly("2.99", 8, day=5) + monthly("10.99", 8, day=19)
    subs = detect_subscriptions({"apple com bill": payments}, {}, TODAY)
    assert sorted(s.amount for s in subs) == [D("2.99"), D("10.99")]
    assert len({s.key for s in subs}) == 2                       # elk een eigen sleutel voor de markering
    assert all(s.provider and s.kind == "software" for s in subs)


def test_a_subscription_next_to_loose_purchases_is_still_found():
    purchases = [Payment(date(2026, m, 17), D(a)) for m, a in [(3, "34.95"), (6, "129.00"), (10, "18.49")]]
    subs = detect_subscriptions({"bol com": monthly("3.99", 9) + purchases}, {"bol com": "Bol.com"}, TODAY)
    assert [(s.name, s.amount, s.cadence.code) for s in subs] == [("Bol.com", D("3.99"), "monthly")]


def test_equal_receipts_at_a_busy_shop_are_not_a_yearly_subscription():
    """Bij een winkel waar je vaak komt zijn twee gelijke bonnen een jaar uit elkaar toeval."""
    visits = [Payment(date(2025, 1, 4) + timedelta(days=5 * i), D(20 + (i * 37) % 61) + D("0.15")) for i in range(140)]
    twice = [Payment(date(2025, 6, 2), D("47.11")), Payment(date(2026, 6, 4), D("47.11"))]
    assert find_series(visits + twice) == []
    assert [c.code for c, _ in find_series(twice + visits[:5])] == ["yearly"]   # bij weinig losse aankopen wel


def test_active_until_the_next_payment_is_clearly_missed():
    cadence = series_cadence(monthly("12.99", 6))
    assert is_active(cadence, date(2026, 12, 3), TODAY)
    assert is_active(cadence, date(2026, 11, 20), TODAY)          # 41 dagen: nog binnen de marge
    assert not is_active(cadence, date(2026, 10, 3), TODAY)


def test_next_payment_keeps_the_day_of_the_month():
    cadence = series_cadence(monthly("12.99", 6))
    assert next_payment_date(cadence, date(2026, 12, 3)) == date(2027, 1, 3)
    assert next_payment_date(cadence, date(2027, 1, 31)) == date(2027, 2, 28)


def test_subscriptions_are_sorted_by_yearly_cost():
    subs = detect_subscriptions(
        {"spotify ab": monthly("12.99", 6), "sportschool de hoek": monthly("39.00", 6)}, {}, TODAY)
    assert [s.kind for s in subs] == ["sport", "music"]
    assert subs[1].name == "Spotify"


# --- aanbieders en soorten ----------------------------------------------------

def test_providers_match_whole_words_only():
    assert find_provider("netflix international").name == "Netflix"
    assert find_provider("basic fit").url.startswith("https://my.basic-fit.com")
    assert find_provider("benzinestation ben zuid") is None        # "ben" alleen als "ben nederland"
    assert find_provider("vattenfall klantenservice") is None


def test_collective_providers_keep_the_name_on_the_statement():
    subs = detect_subscriptions({"volkskrant": monthly("34.00", 5)}, {"volkskrant": "De Volkskrant"}, TODAY)
    assert subs[0].name == "De Volkskrant" and subs[0].kind == "news" and subs[0].provider.how


def test_kind_from_name_and_from_the_users_category():
    assert kind_from_name("zilveren kruis zorgverzekeringen") == "insurance"
    assert kind_from_name("gemeente utrecht") == "government"
    assert kind_from_name("jansen") is None
    assert kind_from_category("Wonen Hypotheek") == "housing"
    assert kind_from_category("Vaste lasten Gastouder") == "care"   # niet "gas"
    assert kind_from_category("") is None


def test_every_provider_url_is_https_and_every_kind_has_a_label():
    from app.subscription_providers import KIND_LABELS, PROVIDERS
    for provider in PROVIDERS:
        assert provider.kind in KIND_LABELS
        assert provider.url is None or provider.url.startswith("https://")
        assert provider.url or provider.how                         # altijd een aanwijzing


# --- database, overzicht en opzegbericht -------------------------------------

def _user(db, name="abonnee"):
    user = User(username=name, password_hash=hash_password("x" * 10))
    db.add(user)
    db.flush()
    return user


def _account(db, user, name="Betaal", iban="NL91ABNA0417164300"):
    account = Account(user_id=user.id, name=name, bank="abn_amro", iban=iban, kind="payment")
    db.add(account)
    db.flush()
    return account


def _pay(db, account, counterparty, payments, *, prefix, **extra):
    for i, payment in enumerate(payments):
        db.add(Transaction(account_id=account.id, date=payment.date, amount=-payment.amount, counterparty=counterparty,
                           description=f"Incasso {counterparty}", import_hash=f"{prefix}-{i}", **extra))


def _world(db):
    user = _user(db)
    account = _account(db, user)
    transfers = Category(user_id=user.id, name="Overboekingen", exclude_from_budget=1, exclude_from_totals=1)
    db.add(transfers)
    db.flush()
    _pay(db, account, "Netflix International B.V.", monthly("13.99", 8), prefix="nf")
    _pay(db, account, "Spotify AB", monthly("12.99", 8, day=11), prefix="sp")
    _pay(db, account, "Zilveren Kruis Zorgverzekeringen", monthly("151.00", 8, day=27), prefix="zk")
    _pay(db, account, "Krant van Toen", monthly("31.00", 6, end=date(2026, 9, 30)), prefix="kr")      # gestopt
    _pay(db, account, "Beleggingsrekening", monthly("250.00", 8), prefix="bl", category_id=transfers.id)
    _pay(db, account, "Eigen spaarrekening", monthly("100.00", 8), prefix="tr", is_excluded=1)
    db.add(Transaction(account_id=account.id, date=date(2026, 12, 24), amount=D("2500.00"), counterparty="Werkgever",
                       import_hash="salaris"))
    db.commit()
    return user, account


def test_load_finds_subscriptions_and_skips_income_transfers_and_excluded(db):
    user, account = _world(db)
    subs = load_subscriptions(db, user.id, TODAY)
    assert [s.name for s in subs] == ["Zilveren Kruis Zorgverzekeringen", "Krant van Toen", "Netflix", "Spotify"]
    netflix = next(s for s in subs if s.name == "Netflix")
    assert netflix.account_names == ["Betaal"] and netflix.account_iban == account.iban
    assert netflix.provider.url == "https://www.netflix.com/cancelplan"

    overview = build_overview(subs, TODAY)
    assert [s.name for s in overview.active] == ["Netflix", "Spotify"]
    assert [s.name for s in overview.fixed_costs] == ["Zilveren Kruis Zorgverzekeringen"]
    assert [s.name for s in overview.ended] == ["Krant van Toen"]
    assert overview.monthly_total == D("26.98") and overview.yearly_total == D("323.76")
    assert [row["label"] for row in overview.by_kind] == ["Streaming", "Muziek"]


def test_other_users_transactions_are_never_used(db):
    user, _ = _world(db)
    other = _user(db, "ander")
    _pay(db, _account(db, other, iban="NL20INGB0001234567"), "Videoland", monthly("9.99", 6), prefix="vl")
    db.commit()
    assert "Videoland" not in [s.name for s in load_subscriptions(db, user.id, TODAY)]
    assert [s.name for s in load_subscriptions(db, other.id, TODAY)] == ["Videoland"]


def test_split_credit_card_parts_count_and_the_split_parent_does_not(db):
    user = _user(db)
    card = _account(db, user, "Creditcard", iban=None)
    for i, payment in enumerate(monthly("45.00", 5, day=25)):
        parent = Transaction(account_id=card.id, date=payment.date, amount=D("-45.00"), counterparty="ICS afrekening",
                             import_hash=f"ics-{i}")
        db.add(parent)
        db.flush()
        db.add(Transaction(account_id=card.id, date=payment.date, amount=D("-9.99"), counterparty="Disney Plus",
                           import_hash=f"ics-{i}-a", parent_id=parent.id))
        db.add(Transaction(account_id=card.id, date=payment.date, amount=D("-35.01"), counterparty="ABCDE"[i] + "-markt",
                           import_hash=f"ics-{i}-b", parent_id=parent.id))
    db.commit()
    assert [s.name for s in load_subscriptions(db, user.id, TODAY)] == ["Disney+"]


def test_cancellation_letter_names_the_last_charge_and_the_account(db):
    user, _ = _world(db)
    netflix = next(s for s in load_subscriptions(db, user.id, TODAY) if s.name == "Netflix")
    letter = cancellation_letter(netflix, TODAY)
    assert "bij Netflix op, per de eerst mogelijke datum" in letter
    assert "€ 13,99 op 03-12-2026, van rekening NL91ABNA0417164300" in letter
    assert "machtiging voor automatische incasso" in letter and letter.endswith("31-12-2026")


# --- pagina en vastleggen -----------------------------------------------------

def _client(user):
    client = TestClient(app, follow_redirects=False)
    client.cookies.set("session", create_session_cookie(user.id))
    return client


def _freeze(monkeypatch):
    monkeypatch.setattr("app.clock.today_nl", lambda: TODAY)


def test_page_requires_login():
    assert TestClient(app, follow_redirects=False).get("/subscriptions").status_code == 302


def test_page_shows_totals_cancel_link_and_letter(db, monkeypatch):
    _freeze(monkeypatch)
    user, _ = _world(db)
    page = _client(user).get("/subscriptions")
    assert page.status_code == 200
    assert "Netflix" in page.text and "https://www.netflix.com/cancelplan" in page.text
    assert "€\u00a026,98" in page.text and "€\u00a0323,76" in page.text
    assert "Andere vaste lasten (1)" in page.text and "Onlangs gestopt (1)" in page.text
    assert "Hierbij zeg ik mijn abonnement of lidmaatschap bij Spotify op" in page.text
    assert 'rel="noopener noreferrer"' in page.text


def test_empty_page_points_to_import(db, monkeypatch):
    _freeze(monkeypatch)
    user = _user(db, "leeg")
    db.commit()
    page = _client(user).get("/subscriptions")
    assert page.status_code == 200 and "Nog geen abonnementen herkend" in page.text


def test_mark_cancelled_moves_it_out_of_the_totals_and_restore_undoes_it(db, monkeypatch):
    _freeze(monkeypatch)
    user, _ = _world(db)
    client = _client(user)
    netflix = next(s for s in load_subscriptions(db, user.id, TODAY) if s.name == "Netflix")

    done = client.post(f"/subscriptions/{netflix.key}/cancelled", data={"cancelled_on": "2026-12-30"})
    assert done.status_code == 303 and "done=cancelled" in done.headers["location"]
    mark = db.query(SubscriptionMark).one()
    assert (mark.status, mark.cancelled_on, mark.user_id) == ("cancelled", date(2026, 12, 30), user.id)

    page = client.get("/subscriptions").text
    assert "Opgezegd op 30-12-2026" in page and "€\u00a012,99" in page       # alleen Spotify telt nog
    overview = build_overview(load_subscriptions(db, user.id, TODAY), TODAY)
    assert overview.monthly_total == D("12.99") and overview.cancelled_yearly == D("167.88")

    assert client.post(f"/subscriptions/{netflix.key}/restore").status_code == 303
    assert db.query(SubscriptionMark).count() == 0


def test_a_charge_long_after_cancelling_is_flagged(db, monkeypatch):
    _freeze(monkeypatch)
    user, _ = _world(db)
    netflix = next(s for s in load_subscriptions(db, user.id, TODAY) if s.name == "Netflix")
    db.add(SubscriptionMark(user_id=user.id, subscription_key=netflix.key, status="cancelled",
                            cancelled_on=date(2026, 9, 1)))
    db.commit()
    flagged = next(s for s in load_subscriptions(db, user.id, TODAY) if s.name == "Netflix")
    assert flagged.charged_after_cancel == date(2026, 12, 3)
    assert "Toch nog afgeschreven op 03-12-2026" in _client(user).get("/subscriptions").text


def test_ignore_hides_it_and_bad_input_is_rejected(db, monkeypatch):
    _freeze(monkeypatch)
    user, _ = _world(db)
    client = _client(user)
    spotify = next(s for s in load_subscriptions(db, user.id, TODAY) if s.name == "Spotify")

    assert client.post(f"/subscriptions/{spotify.key}/ignore").status_code == 303
    overview = build_overview(load_subscriptions(db, user.id, TODAY), TODAY)
    assert [s.name for s in overview.ignored] == ["Spotify"] and [s.name for s in overview.active] == ["Netflix"]

    future = client.post(f"/subscriptions/{spotify.key}/cancelled", data={"cancelled_on": "2027-02-01"})
    assert future.status_code == 303 and "error=date" in future.headers["location"]
    assert client.post(f"/subscriptions/{spotify.key}/cancelled", data={"cancelled_on": "morgen"}).headers["location"].count("error=date")
    assert db.query(SubscriptionMark).one().status == "ignored"            # ongeldige datum wijzigt niets

    assert client.post("/subscriptions/geen-sleutel/cancelled").status_code == 404
    assert client.post(f"/subscriptions/{'a' * 64}/ignore").status_code == 404
    assert client.post(f"/subscriptions/{'a' * 64}/restore").status_code == 404


def test_another_user_cannot_mark_or_restore_my_subscription(db, monkeypatch):
    _freeze(monkeypatch)
    user, _ = _world(db)
    other = _user(db, "indringer")
    db.commit()
    netflix = next(s for s in load_subscriptions(db, user.id, TODAY) if s.name == "Netflix")
    intruder = _client(other)
    assert intruder.post(f"/subscriptions/{netflix.key}/cancelled").status_code == 404
    assert _client(user).post(f"/subscriptions/{netflix.key}/ignore").status_code == 303
    assert intruder.post(f"/subscriptions/{netflix.key}/restore").status_code == 404
    assert db.query(SubscriptionMark).one().user_id == user.id
