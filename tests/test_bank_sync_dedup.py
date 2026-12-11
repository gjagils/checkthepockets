"""ACT-61: de Enable Banking-sync herkent al opgeslagen boekingen op inhoud én op entry_reference."""
import json
from datetime import date
from decimal import Decimal

import pytest

from app import bank_sync, enable_banking
from app.import_service import bank_reference_hash
from app.models import Account, BankConnection, Transaction, User

UID = "uid-a"
IBAN = "NL91ABNA0417164300"


def _raw(ref, day=5, amount="10.00", text="Albert Heijn pas1", status="BOOK", name="Albert Heijn"):
    tx = {
        "booking_date": f"2026-05-{day:02d}",
        "transaction_amount": {"amount": amount, "currency": "EUR"},
        "credit_debit_indicator": "DBIT",
        "remittance_information": [text],
        "creditor": {"name": name},
    }
    if ref is not None:
        tx["entry_reference"] = ref
    if status is not None:
        tx["status"] = status
    return tx


@pytest.fixture
def conn(db):
    user = User(username="dedup-user", password_hash="x")
    db.add(user)
    db.flush()
    connection = BankConnection(
        user_id=user.id, bank_name="Testbank", session_id="sess", status="active",
        accounts_json=json.dumps([{"uid": UID, "iban": IBAN, "name": "A"}]),
    )
    db.add(connection)
    db.commit()
    return connection


def _sync(db, conn, monkeypatch, raw):
    monkeypatch.setattr(enable_banking, "get_transactions", lambda uid, **kwargs: raw)
    result = bank_sync.sync_account(db, conn, UID)
    db.commit()
    return result


def _rows(db):
    return db.query(Transaction).order_by(Transaction.id).all()


def test_legacy_row_without_reference_is_recognised_and_takes_over_the_reference(db, conn, monkeypatch):
    # Zoals vóór ACT-61 opgeslagen: inhoudshash, geen bankreferentie.
    parsed = bank_sync.map_eb_transactions([_raw(None)])[0]
    account = Account(user_id=conn.user_id, name="Testbank - A", bank="testbank", iban=IBAN, external_uid=UID)
    db.add(account)
    db.flush()
    db.add(Transaction(
        account_id=account.id, date=parsed.date, amount=parsed.amount, description=parsed.description,
        counterparty=parsed.counterparty, import_hash=parsed.import_hash,
    ))
    db.commit()

    result = _sync(db, conn, monkeypatch, [_raw("ref-1")])

    assert (result.imported, result.skipped) == (0, 1)
    assert [t.bank_reference for t in _rows(db)] == [bank_reference_hash("ref-1")]


def test_identical_bookings_with_their_own_reference_are_both_stored_once(db, conn, monkeypatch):
    raw = [_raw("ref-1"), _raw("ref-2")]

    first = _sync(db, conn, monkeypatch, raw)
    again = _sync(db, conn, monkeypatch, raw)

    assert (first.imported, first.skipped) == (2, 0)
    assert (again.status, again.imported, again.skipped) == ("ok", 0, 2)
    rows = _rows(db)
    assert len(rows) == 2 and len({t.import_hash for t in rows}) == 2
    assert all(t.amount == Decimal("-10.00") and t.date == date(2026, 5, 5) for t in rows)


def test_identical_bookings_stay_two_when_the_bank_regenerates_the_references(db, conn, monkeypatch):
    _sync(db, conn, monkeypatch, [_raw("pos1"), _raw("pos2")])

    again = _sync(db, conn, monkeypatch, [_raw("pos7"), _raw("pos8")])

    assert (again.imported, again.skipped) == (0, 2)
    assert {t.bank_reference for t in _rows(db)} == {bank_reference_hash("pos7"), bank_reference_hash("pos8")}


def test_reference_that_moved_to_a_new_booking_does_not_hide_the_new_booking(db, conn, monkeypatch):
    _sync(db, conn, monkeypatch, [_raw("pos1", text="Albert Heijn pas1")])

    # De bank boekt er later een transactie vóór: die krijgt pos1, de bestaande schuift naar pos2.
    again = _sync(db, conn, monkeypatch, [
        _raw("pos1", amount="25.00", text="Bakker pas1", name="Bakker"),
        _raw("pos2", text="Albert Heijn pas1"),
    ])

    assert (again.imported, again.skipped) == (1, 1)
    by_ref = {t.bank_reference: t for t in _rows(db)}
    assert by_ref[bank_reference_hash("pos2")].counterparty == "Albert Heijn"
    assert by_ref[bank_reference_hash("pos1")].counterparty == "Bakker"


def test_same_reference_with_corrected_text_or_date_is_not_stored_twice(db, conn, monkeypatch):
    _sync(db, conn, monkeypatch, [_raw("ref-1", day=5, text="Albert Heijn pas1")])

    again = _sync(db, conn, monkeypatch, [_raw("ref-1", day=6, text="Albert Heijn 1234 Amsterdam")])

    assert (again.imported, again.skipped) == (0, 1)
    rows = _rows(db)
    assert len(rows) == 1
    assert rows[0].date == date(2026, 5, 5)                      # bestaande rij wordt niet herschreven


def test_same_reference_with_another_amount_is_a_new_booking(db, conn, monkeypatch):
    _sync(db, conn, monkeypatch, [_raw("pos1", amount="10.00")])

    again = _sync(db, conn, monkeypatch, [_raw("pos1", amount="12.50")])

    assert again.imported == 1
    assert len(_rows(db)) == 2


def test_pending_is_skipped_and_imported_once_when_booked(db, conn, monkeypatch):
    pending = _sync(db, conn, monkeypatch, [_raw(None, status="PDNG", text="Reservering AH")])
    assert pending.status == "no_transactions" and _rows(db) == []

    booked = _sync(db, conn, monkeypatch, [_raw("ref-1", day=6, text="Albert Heijn pas1")])
    again = _sync(db, conn, monkeypatch, [_raw("ref-1", day=6, text="Albert Heijn pas1")])

    assert booked.imported == 1 and again.imported == 0
    assert len(_rows(db)) == 1


@pytest.mark.parametrize("status", ["HOLD", "SCHD", "RJCT", "CNCL"])
def test_other_not_booked_statuses_are_skipped(status):
    assert bank_sync.map_eb_transactions([_raw("r", status=status)]) == []


@pytest.mark.parametrize("status", ["BOOK", "OTHR", None])
def test_booked_unknown_or_missing_status_is_imported(status):
    parsed = bank_sync.map_eb_transactions([_raw("r", status=status)])
    assert len(parsed) == 1 and parsed[0].bank_reference == "r"


def test_identical_items_without_reference_still_count_as_one(db, conn, monkeypatch):
    first = _sync(db, conn, monkeypatch, [_raw(None), _raw(None)])
    again = _sync(db, conn, monkeypatch, [_raw(None), _raw(None)])

    assert (first.imported, first.skipped) == (1, 1)
    assert again.imported == 0
    assert len(_rows(db)) == 1


def test_the_same_reference_twice_in_one_fetch_counts_as_one(db, conn, monkeypatch):
    result = _sync(db, conn, monkeypatch, [_raw("ref-1"), _raw("ref-1")])

    assert (result.imported, result.skipped) == (1, 1)


def test_deleted_twin_leaves_a_gap_that_the_next_sync_fills_without_a_collision(db, conn, monkeypatch):
    raw = [_raw("ref-1"), _raw("ref-2"), _raw("ref-3")]
    _sync(db, conn, monkeypatch, raw)
    first = _rows(db)[0]                                         # de rij met de kale inhoudshash
    db.delete(first)
    db.commit()

    again = _sync(db, conn, monkeypatch, raw)

    assert again.imported == 1
    assert len(_rows(db)) == 3 and len({t.import_hash for t in _rows(db)}) == 3


def test_reference_on_another_account_is_never_matched(db, conn, monkeypatch):
    other = Account(user_id=conn.user_id, name="Andere", bank="testbank", iban="NL81BUNQ2088619097")
    db.add(other)
    db.flush()
    db.add(Transaction(
        account_id=other.id, date=date(2026, 5, 1), amount=Decimal("-10.00"), description="x",
        import_hash="h" * 64, bank_reference=bank_reference_hash("ref-1"),
    ))
    db.commit()

    result = _sync(db, conn, monkeypatch, [_raw("ref-1", text="Iets heel anders")])

    assert result.imported == 1
