"""ACT-62: afspraken en inkomstenprognose per persoon (verzonnen bedragen)."""
import datetime
from decimal import Decimal

from fastapi.testclient import TestClient

from app.agreements_service import build_months, build_overview, parse_month
from app.auth import create_session_cookie, hash_password
from app.main import app
from app.models import AgreementAmount, AgreementItem, IncomeExtra, Person, PersonPeriod, User


def _user(db, name="ann"):
    user = User(username=name, email=f"{name}@x.nl", password_hash=hash_password("pw"))
    db.add(user)
    db.commit()
    return user


def _client(user) -> TestClient:
    client = TestClient(app)
    client.cookies.set("session", create_session_cookie(user.id))
    return client


def _person(db, user, name, order=0):
    person = Person(user_id=user.id, name=name, sort_order=order)
    db.add(person)
    db.commit()
    return person


def _item(db, user, name, private=False, order=0, active=True):
    item = AgreementItem(user_id=user.id, name=name, is_private=private, sort_order=order, is_active=active)
    db.add(item)
    db.commit()
    return item


def _period(db, user, person, start, net, amounts=None, excluded=0):
    period = PersonPeriod(
        user_id=user.id, person_id=person.id, start_date=start,
        net_amount=None if net is None else Decimal(str(net)), excluded_amount=Decimal(str(excluded)),
    )
    for item, amount in (amounts or {}).items():
        period.amounts.append(AgreementAmount(item_id=item.id, amount=Decimal(str(amount))))
    db.add(period)
    db.commit()
    return period


def _household(db):
    user = _user(db)
    a, b = _person(db, user, "Persoon A", 0), _person(db, user, "Persoon B", 1)
    joint, saving = _item(db, user, "Samen", order=0), _item(db, user, "Samen sparen", order=1)
    fixed = _item(db, user, "Vast eigen", private=True)
    return user, a, b, joint, saving, fixed


# ── Berekening ────────────────────────────────────────────────────────────

def test_parse_month_accepts_only_year_month():
    assert parse_month("2026-07") == datetime.date(2026, 7, 1)
    for bad in ("", None, "2026-13", "2026-7", "2026-07-01", "juli", "0000-01"):
        assert parse_month(bad) is None


def test_overview_totals_percentage_and_rest_per_person_and_period(db):
    user, a, b, joint, saving, fixed = _household(db)
    _period(db, user, a, datetime.date(2024, 1, 1), 4000, {joint: 2000, saving: 400, fixed: 300})
    _period(db, user, a, datetime.date(2025, 7, 1), 4400, {joint: 2100, saving: 400, fixed: 300})
    _period(db, user, b, datetime.date(2024, 1, 1), 5000, {joint: 2500, saving: 500})

    overview = build_overview(db, user.id)

    assert [c["month"] for c in overview["columns"]] == ["2024-01", "2025-07"]
    first_a, first_b = [cell["summary"] for cell in overview["columns"][0]["cells"]]
    assert first_a["total"] == Decimal("2400") and first_a["rest"] == Decimal("1600")
    assert first_a["pct"] == Decimal("60")
    assert first_a["private_total"] == Decimal("300") and first_a["free"] == Decimal("1300")
    assert first_b["total"] == Decimal("3000") and first_b["rest"] == Decimal("2000")
    later_a, later_b = overview["columns"][1]["cells"]
    assert later_a["own"] and later_a["summary"]["rest"] == Decimal("1900")
    # Persoon B wijzigde niets in juli 2025: de periode van januari 2024 loopt door.
    assert not later_b["own"] and later_b["summary"]["total"] == Decimal("3000")


def test_excluded_amount_lowers_the_base_for_percentage_and_rest(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    _period(db, user, a, datetime.date(2025, 1, 1), 5000, {joint: 2400}, excluded=200)

    summary = build_overview(db, user.id)["columns"][0]["cells"][0]["summary"]

    assert summary["base"] == Decimal("4800")
    assert summary["pct"] == Decimal("50") and summary["rest"] == Decimal("2400")


def test_period_without_net_income_shows_no_percentage_or_rest(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    _period(db, user, a, datetime.date(2025, 1, 1), None, {joint: 1000})

    summary = build_overview(db, user.id)["columns"][0]["cells"][0]["summary"]
    assert summary["total"] == Decimal("1000") and summary["pct"] is None and summary["rest"] is None
    block = build_months(db, user.id, 2025)[0]
    assert block["rows"][0]["rest"] is None and not block["complete"]
    assert _client(user).get("/afspraken?year=2025").status_code == 200


def test_person_before_first_period_has_an_empty_cell(db):
    user, a, b, joint, _saving, _fixed = _household(db)
    _period(db, user, a, datetime.date(2023, 1, 1), 4000, {joint: 2000})
    _period(db, user, b, datetime.date(2024, 1, 1), 5000, {joint: 2500})

    first = build_overview(db, user.id)["columns"][0]["cells"]
    assert first[0]["summary"] is not None and first[1]["summary"] is None
    assert _client(user).get("/afspraken").status_code == 200


def test_months_follow_the_period_and_signed_one_offs(db):
    user, a, _b, joint, _saving, fixed = _household(db)
    _period(db, user, a, datetime.date(2025, 11, 1), 4000, {joint: 2500, fixed: 500})
    _period(db, user, a, datetime.date(2026, 7, 1), 4300, {joint: 2600, fixed: 500})
    db.add_all([
        IncomeExtra(user_id=user.id, person_id=a.id, year=2026, month=4, name="Uitbetaling", amount=Decimal("1200")),
        IncomeExtra(user_id=user.id, person_id=a.id, year=2026, month=4, name="Aankoop", amount=Decimal("-900")),
        IncomeExtra(user_id=user.id, person_id=a.id, year=2025, month=4, name="Ander jaar", amount=Decimal("50")),
    ])
    db.commit()

    block = build_months(db, user.id, 2026)[0]
    rows = {row["month"]: row for row in block["rows"]}

    assert rows[1]["net"] == Decimal("4000") and rows[1]["rest"] == Decimal("1000")
    assert rows[4]["extra_total"] == Decimal("300") and rows[4]["rest"] == Decimal("1300")
    assert rows[7]["starts_here"] and rows[7]["rest"] == Decimal("1200")
    assert block["complete"]
    assert block["totals"]["net"] == Decimal("4000") * 6 + Decimal("4300") * 6
    assert block["totals"]["rest"] == Decimal("1000") * 6 + Decimal("300") + Decimal("1200") * 6


def test_months_before_the_first_period_stay_empty(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    _period(db, user, a, datetime.date(2026, 3, 1), 4000, {joint: 2500})

    block = build_months(db, user.id, 2026)[0]
    assert block["rows"][0]["net"] is None and block["rows"][0]["rest"] is None
    assert block["rows"][2]["rest"] == Decimal("1500") and not block["complete"]
    assert block["totals"]["rest"] == Decimal("1500") * 10
    # De totaalregel telt alleen maanden met inkomen en klopt dus als som: netto - bijdragen = over.
    assert block["totals"]["net"] - block["totals"]["total"] == block["totals"]["rest"]


def test_one_off_in_a_month_without_income_stays_out_of_the_totals(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    _period(db, user, a, datetime.date(2026, 3, 1), 4000, {joint: 2500})
    db.add(IncomeExtra(user_id=user.id, person_id=a.id, year=2026, month=1, name="Vroeg", amount=Decimal("100")))
    db.commit()
    block = build_months(db, user.id, 2026)[0]
    assert block["rows"][0]["extra_total"] == Decimal("100") and block["totals"]["extra"] == Decimal("0")


def test_gross_income_row_only_appears_when_filled_in(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    period = _period(db, user, a, datetime.date(2026, 3, 1), 4000, {joint: 2500})
    client = _client(user)
    assert "Bruto inkomen" not in client.get("/afspraken").text
    period.gross_amount, period.parttime_pct = Decimal("6000"), Decimal("90")
    db.commit()
    page = client.get("/afspraken").text
    assert "Bruto inkomen" in page and "6.000,00" in page and "(90,00%)" in page


# ── Pagina en routes ──────────────────────────────────────────────────────

def test_page_renders_empty_states(db):
    user = _user(db)
    client = _client(user)
    assert "Voeg eerst een persoon toe" in client.get("/afspraken").text
    assert client.get("/afspraken/periode", follow_redirects=False).headers["location"] == "/afspraken?error=person"
    _person(db, user, "Persoon A")
    body = client.get("/afspraken").text
    assert "Nog geen periodes" in body and "Periode voor Persoon A" in body


def test_save_period_creates_then_updates_and_prefills_the_next_one(db):
    user, a, _b, joint, saving, _fixed = _household(db)
    client = _client(user)
    data = {"person_id": a.id, "start": "2022-01", "net_amount": "4.000,00", "gross_amount": "",
            "parttime_pct": "90", "excluded_amount": "", f"amount_{joint.id}": "2.000", f"amount_{saving.id}": "150,50"}
    saved = client.post("/afspraken/periode", data=data, follow_redirects=False)
    assert saved.status_code == 303 and saved.headers["location"] == "/afspraken"

    period = db.query(PersonPeriod).one()
    assert period.start_date == datetime.date(2022, 1, 1) and period.net_amount == Decimal("4000.00")
    assert period.parttime_pct == Decimal("90.00") and period.excluded_amount == Decimal("0")
    assert {a_.item_id: a_.amount for a_ in period.amounts} == {joint.id: Decimal("2000.00"), saving.id: Decimal("150.50")}

    # Zelfde maand opnieuw opslaan werkt bij; een leeg bedrag haalt de post uit de periode.
    client.post("/afspraken/periode", data={**data, "net_amount": "4100", f"amount_{saving.id}": ""})
    db.expire_all()
    period = db.query(PersonPeriod).one()
    assert period.net_amount == Decimal("4100.00") and [a_.item_id for a_ in period.amounts] == [joint.id]

    form = client.get(f"/afspraken/periode?person_id={a.id}&start=2023-06").text
    assert "Nieuwe periode" in form and 'value="4.100,00"' in form and 'value="2.000,00"' in form
    edit = client.get(f"/afspraken/periode?person_id={a.id}&start=2022-01").text
    assert "Periode bewerken" in edit and "Periode verwijderen" in edit

    page = client.get("/afspraken?year=2022").text
    assert "Jan 2022" in page and "48,78%" in page


def test_invalid_input_redirects_with_an_error_and_saves_nothing(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    client = _client(user)
    base = {"person_id": a.id, "start": "2024-01", "net_amount": "4000"}
    cases = [
        ({**base, "start": "2024"}, "error=month"),
        ({**base, "net_amount": "veel"}, "error=amount"),
        ({**base, "net_amount": "-5"}, "error=amount"),
        ({**base, f"amount_{joint.id}": "x"}, "error=amount"),
        ({**base, "excluded_amount": "99999999999999"}, "error=amount"),
        ({**base, "parttime_pct": "140"}, "error=percent"),
    ]
    for data, expected in cases:
        resp = client.post("/afspraken/periode", data=data, follow_redirects=False)
        assert resp.status_code == 303 and expected in resp.headers["location"], data
    assert db.query(PersonPeriod).count() == 0
    shown = client.get(f"/afspraken/periode?person_id={a.id}&start=2024-01&error=amount")
    assert shown.status_code == 200 and "geldig bedrag" in shown.text

    for data, expected in [
        ({"person_id": a.id, "month": "nu", "name": "Bonus", "amount": "100"}, "error=month"),
        ({"person_id": a.id, "month": "2026-04", "name": " ", "amount": "100"}, "error=name"),
        ({"person_id": a.id, "month": "2026-04", "name": "Bonus", "amount": "abc"}, "error=extra_amount"),
        ({"person_id": a.id, "month": "2026-04", "name": "Bonus", "amount": "0"}, "error=extra_amount"),
    ]:
        resp = client.post("/afspraken/eenmalig", data=data, follow_redirects=False)
        assert resp.status_code == 303 and expected in resp.headers["location"], data
    assert db.query(IncomeExtra).count() == 0


def test_one_off_amounts_can_be_negative_and_are_deleted_per_year(db):
    user, a, _b, _joint, _saving, _fixed = _household(db)
    client = _client(user)
    resp = client.post("/afspraken/eenmalig", follow_redirects=False,
                       data={"person_id": a.id, "month": "2026-12", "name": "Aankoop", "amount": "-1.500,00"})
    assert resp.headers["location"] == "/afspraken?year=2026"
    extra = db.query(IncomeExtra).one()
    assert (extra.year, extra.month, extra.amount) == (2026, 12, Decimal("-1500.00"))
    assert "Aankoop" in client.get("/afspraken?year=2026").text
    assert "Aankoop" not in client.get("/afspraken?year=2025").text
    gone = client.post(f"/afspraken/eenmalig/{extra.id}/delete", follow_redirects=False)
    assert gone.headers["location"] == "/afspraken?year=2026" and db.query(IncomeExtra).count() == 0


def test_items_unique_name_edit_and_delete_only_when_unused(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    client = _client(user)
    assert "error=duplicate" in client.post(
        "/afspraken/posten", data={"name": "samen"}, follow_redirects=False).headers["location"]
    assert "error=name" in client.post(
        "/afspraken/posten", data={"name": "  "}, follow_redirects=False).headers["location"]
    client.post("/afspraken/posten", data={"name": "Kinderen", "is_private": ""})
    kids = db.query(AgreementItem).filter_by(name="Kinderen").one()
    assert not kids.is_private and kids.is_active

    _period(db, user, a, datetime.date(2024, 1, 1), 4000, {joint: 2000})
    blocked = client.post(f"/afspraken/posten/{joint.id}/delete", follow_redirects=False)
    assert "error=item_in_use" in blocked.headers["location"]
    assert db.query(AgreementAmount).count() == 1

    # Inactief: blijft in het overzicht (heeft bedragen), verdwijnt uit een lege nieuwe periode.
    client.post(f"/afspraken/posten/{joint.id}/edit", data={"name": "Samen oud", "sort_order": "3"})
    db.expire_all()
    assert db.get(AgreementItem, joint.id).name == "Samen oud" and not db.get(AgreementItem, joint.id).is_active
    assert "Samen oud" in client.get("/afspraken").text
    assert "Samen oud" not in client.get(f"/afspraken/periode?person_id={a.id}&start=2020-01").text

    client.post(f"/afspraken/posten/{kids.id}/delete")
    assert db.query(AgreementItem).filter_by(name="Kinderen").count() == 0


def test_other_users_objects_are_404(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    period = _period(db, user, a, datetime.date(2024, 1, 1), 4000, {joint: 2000})
    extra = IncomeExtra(user_id=user.id, person_id=a.id, year=2026, month=1, name="Bonus", amount=Decimal("10"))
    db.add(extra)
    db.commit()
    other = _client(_user(db, "bob"))

    assert other.get(f"/afspraken/periode?person_id={a.id}").status_code == 404
    assert other.post("/afspraken/periode", data={"person_id": a.id, "start": "2025-01"}).status_code == 404
    assert other.post(f"/afspraken/periode/{period.id}/delete").status_code == 404
    assert other.post(f"/afspraken/posten/{joint.id}/edit", data={"name": "x"}).status_code == 404
    assert other.post(f"/afspraken/posten/{joint.id}/delete").status_code == 404
    assert other.post("/afspraken/eenmalig", data={"person_id": a.id, "month": "2026-01", "name": "x", "amount": "1"}).status_code == 404
    assert other.post(f"/afspraken/eenmalig/{extra.id}/delete").status_code == 404
    assert other.post("/afspraken/periode", data={"person_id": "abc", "start": "2025-01"}).status_code == 404
    assert "Persoon A" not in other.get("/afspraken").text
    assert db.query(PersonPeriod).count() == 1 and db.query(IncomeExtra).count() == 1


def test_other_users_item_amount_is_ignored_when_saving(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    stranger = _user(db, "bob")
    foreign = _item(db, stranger, "Vreemd")
    _client(user).post("/afspraken/periode", data={
        "person_id": a.id, "start": "2024-01", "net_amount": "4000",
        f"amount_{joint.id}": "100", f"amount_{foreign.id}": "999"})
    assert [x.item_id for x in db.query(AgreementAmount).all()] == [joint.id]


def test_deleting_a_person_or_period_removes_the_dependent_rows(db):
    user, a, b, joint, _saving, _fixed = _household(db)
    _period(db, user, a, datetime.date(2024, 1, 1), 4000, {joint: 2000})
    kept = _period(db, user, b, datetime.date(2024, 1, 1), 5000, {joint: 2500})
    db.add(IncomeExtra(user_id=user.id, person_id=a.id, year=2026, month=1, name="Bonus", amount=Decimal("10")))
    db.commit()
    client = _client(user)

    assert client.post(f"/persons/{a.id}/delete", follow_redirects=False).status_code == 302
    db.expire_all()
    assert [p.person_id for p in db.query(PersonPeriod).all()] == [b.id]
    assert db.query(IncomeExtra).count() == 0 and db.query(AgreementAmount).count() == 1

    client.post(f"/afspraken/periode/{kept.id}/delete")
    db.expire_all()
    assert db.query(PersonPeriod).count() == 0 and db.query(AgreementAmount).count() == 0
    assert db.query(AgreementItem).count() == 3   # posten blijven


def test_deleting_the_user_removes_everything(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    _period(db, user, a, datetime.date(2024, 1, 1), 4000, {joint: 2000})
    db.delete(db.get(User, user.id))
    db.commit()
    assert db.query(PersonPeriod).count() == 0 and db.query(AgreementItem).count() == 0


def test_names_are_escaped_in_page_and_confirm(db):
    user = _user(db)
    person = _person(db, user, "<b>O'Neil</b>")
    item = _item(db, user, "<script>x</script>")
    _period(db, user, person, datetime.date(2024, 1, 1), 4000, {item: 100})
    client = _client(user)
    page = client.get("/afspraken").text
    assert "<script>x</script>" not in page and "<b>O'Neil</b>" not in page
    form = client.get(f"/afspraken/periode?person_id={person.id}&start=2024-01").text
    assert "<b>O'Neil</b>" not in form


def test_menu_links_to_the_page(db):
    user = _user(db)
    assert 'href="/afspraken"' in _client(user).get("/budgets").text


def test_dutch_thousands_separator_without_decimals_is_not_read_as_a_fraction(db):
    user, a, _b, joint, _saving, _fixed = _household(db)
    client = _client(user)
    client.post("/afspraken/periode", data={
        "person_id": a.id, "start": "2024-01", "net_amount": "€ 4.000", f"amount_{joint.id}": "1.250.000"})
    client.post("/afspraken/eenmalig", data={"person_id": a.id, "month": "2024-02", "name": "Uit", "amount": "-1.500"})
    client.post("/afspraken/eenmalig", data={"person_id": a.id, "month": "2024-02", "name": "In", "amount": "12.5"})
    period = db.query(PersonPeriod).one()
    assert period.net_amount == Decimal("4000.00") and period.amounts[0].amount == Decimal("1250000.00")
    assert sorted(e.amount for e in db.query(IncomeExtra)) == [Decimal("-1500.00"), Decimal("12.50")]
