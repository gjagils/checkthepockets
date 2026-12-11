"""Shared persistence for imported transactions (bank sync, scheduler and CSV)."""
import hashlib
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.models import Account, Transaction
from app.rules_engine import apply_rules_to_transaction

logger = logging.getLogger(__name__)

# Extra hash slots probed per content, so a deleted twin (a gap in the numbering) is still found.
_SLOT_MARGIN = 3


@dataclass
class ImportResult:
    imported: int = 0
    skipped: int = 0
    rejected: int = 0
    auto_categorized: int = 0


def find_import_account(db: Session, user_id: int, bank: str, iban: str | None) -> Account | None:
    """Return the user's account an import for this bank and IBAN is stored on."""
    return db.query(Account).filter(
        Account.user_id == user_id,
        Account.bank == bank,
        Account.iban == iban,
    ).first()


def existing_import_hashes(db: Session, account: Account | None, import_hashes) -> set[str]:
    """Hashes already imported on this account; other accounts and users never count."""
    import_hashes = list(import_hashes)
    if account is None or not import_hashes:
        return set()
    return {row[0] for row in db.query(Transaction.import_hash).filter(
        Transaction.account_id == account.id,
        Transaction.import_hash.in_(import_hashes),
    )}


def _already_imported(db: Session, account: Account, import_hash: str) -> bool:
    return db.query(Transaction.id).filter(
        Transaction.account_id == account.id,
        Transaction.import_hash == import_hash,
    ).first() is not None


def _add_transaction(db: Session, account: Account, import_batch_id: int | None, **fields) -> Transaction:
    transaction = Transaction(account_id=account.id, import_batch_id=import_batch_id, **fields)
    db.add(transaction)
    db.flush()
    return transaction


def store_parsed_transactions(
    db: Session,
    account: Account,
    parsed_transactions,
    active_rules=(),
    import_batch_id: int | None = None,
) -> ImportResult:
    """Store parsed transactions once per account and apply active rules."""
    result = ImportResult()
    for parsed in parsed_transactions:
        if _already_imported(db, account, parsed.import_hash):
            result.skipped += 1
            continue
        transaction = _add_transaction(
            db, account, import_batch_id,
            date=parsed.date,
            amount=parsed.amount,
            currency=parsed.currency,
            description=parsed.description,
            counterparty=parsed.counterparty,
            counterparty_iban=parsed.counterparty_iban,
            balance_after=parsed.balance_after,
            import_hash=parsed.import_hash,
        )
        if active_rules:
            apply_rules_to_transaction(active_rules, transaction, db)
            if transaction.category_id is not None:
                result.auto_categorized += 1
        result.imported += 1
    return result


def bank_reference_hash(reference: str | None) -> str | None:
    """Fixed-length, non-reversible form of a bank's transaction id for `Transaction.bank_reference`."""
    reference = (reference or "").strip()
    return hashlib.sha256(f"ref|{reference}".encode()).hexdigest() if reference else None


def _slot_hash(content_hash: str, slot: int) -> str:
    """import_hash of the n-th identical booking: the first keeps the plain content hash."""
    if slot == 1:
        return content_hash
    return hashlib.sha256(f"{content_hash}|#{slot}".encode()).hexdigest()


def store_bank_transactions(
    db: Session,
    account: Account,
    parsed_transactions,
    active_rules=(),
    import_batch_id: int | None = None,
) -> ImportResult:
    """Store booked bank transactions that carry a bank reference (Enable Banking), once each.

    A booking is recognised on its content (date, amount, description, counterparty) and counted per
    content, so two real identical payments on one day are both kept. The bank reference tells such
    twins apart and recognises a booking whose content the bank corrected. Content goes before the
    reference because a generated reference can move to another booking when the bank reorders a day.

    Passes over the whole batch:
      1. same reference and same content: known;
      2. same content, by count: known, and the stored row takes over the reference;
      3. same reference and amount but other content: a correction by the bank; skipped, not rewritten;
      4. everything else is new.
    Identical items without distinct references count as one, as before: a page overlap in the API
    must not create duplicates.
    """
    result = ImportResult()

    # Per content hash: the distinct items of this fetch, as (reference hash or None, parsed).
    groups: dict[str, list] = defaultdict(list)
    for parsed in parsed_transactions:
        content, ref = parsed.import_hash, bank_reference_hash(parsed.bank_reference)
        items = groups[content]
        if ref is None:
            if items:
                result.skipped += 1
                continue
        elif any(existing_ref == ref for existing_ref, _ in items):
            result.skipped += 1
            continue
        elif len(items) == 1 and items[0][0] is None:
            items.clear()          # the same booking came once without and once with a reference
            result.skipped += 1
        items.append((ref, parsed))
    if not groups:
        return result

    slots = {
        content: [_slot_hash(content, n) for n in range(1, len(items) + _SLOT_MARGIN + 1)]
        for content, items in groups.items()
    }
    all_slots = [h for hashes in slots.values() for h in hashes]
    refs = [ref for items in groups.values() for ref, _ in items if ref]
    by_hash = {t.import_hash: t for t in _transactions_where(db, account, Transaction.import_hash, all_slots)}
    by_ref: dict[str, list[Transaction]] = defaultdict(list)
    for row in _transactions_where(db, account, Transaction.bank_reference, refs):
        by_ref[row.bank_reference].append(row)

    used: set[int] = set()
    leftovers: list[tuple[str, str | None, object]] = []
    for content, items in groups.items():
        stored = [by_hash[h] for h in slots[content] if h in by_hash]
        pending = []
        # Pass 1: reference and content both match.
        for ref, parsed in items:
            row = next((r for r in stored if r.id not in used and ref and r.bank_reference == ref), None)
            if row is None:
                pending.append((ref, parsed))
                continue
            used.add(row.id)
            result.skipped += 1
        # Pass 2: content matches, counted.
        for ref, parsed in pending:
            row = next((r for r in stored if r.id not in used), None)
            if row is None:
                leftovers.append((content, ref, parsed))
                continue
            used.add(row.id)
            if ref and row.bank_reference != ref:
                row.bank_reference = ref
            result.skipped += 1

    corrected = twins = 0
    for content, ref, parsed in leftovers:
        # Pass 3: the bank changed a booking we already have.
        row = next(
            (r for r in by_ref.get(ref, ()) if r.id not in used and r.amount == parsed.amount), None,
        ) if ref else None
        if row is not None:
            used.add(row.id)
            result.skipped += 1
            corrected += 1
            continue
        # Pass 4: new. Take the first free slot for this content.
        import_hash = next(h for h in slots[content] if h not in by_hash)
        twins += import_hash != content
        transaction = _add_transaction(
            db, account, import_batch_id,
            date=parsed.date,
            amount=parsed.amount,
            currency=parsed.currency,
            description=parsed.description,
            counterparty=parsed.counterparty,
            counterparty_iban=parsed.counterparty_iban,
            balance_after=parsed.balance_after,
            import_hash=import_hash,
            bank_reference=ref,
        )
        by_hash[import_hash] = transaction
        used.add(transaction.id)
        if active_rules:
            apply_rules_to_transaction(active_rules, transaction, db)
            if transaction.category_id is not None:
                result.auto_categorized += 1
        result.imported += 1

    if corrected or twins:
        logger.info(
            "Bank import account id=%s: %d door de bank gewijzigde boeking(en) niet opnieuw opgeslagen, "
            "%d identieke boeking(en) apart opgeslagen", account.id, corrected, twins,
        )
    return result


def _transactions_where(db: Session, account: Account, column, values, chunk: int = 500) -> list[Transaction]:
    """This account's transactions whose `column` is one of `values`, queried in chunks."""
    values = list(dict.fromkeys(values))
    rows: list[Transaction] = []
    for start in range(0, len(values), chunk):
        rows.extend(db.query(Transaction).filter(
            Transaction.account_id == account.id, column.in_(values[start:start + chunk]),
        ))
    return rows


def store_confirmed_csv_rows(
    db: Session,
    account: Account,
    rows: list[dict],
    categories_by_name: dict,
    active_rules=(),
    import_batch_id: int | None = None,
) -> ImportResult:
    """Store CSV preview rows confirmed by the user.

    Rows already imported on this account are skipped before validation; rows
    with an invalid date or amount are rejected. A category name from the CSV
    (matched case-insensitively) takes precedence over the active rules.
    """
    result = ImportResult()
    for item in rows:
        if _already_imported(db, account, item["import_hash"]):
            result.skipped += 1
            continue

        try:
            tx_date = date.fromisoformat(item["date"])
            tx_amount = Decimal(item["amount"])
        except (ValueError, InvalidOperation):
            result.rejected += 1
            continue

        category_name = (item.get("category_name") or "").strip().lower()
        category = categories_by_name.get(category_name) if category_name else None
        transaction = _add_transaction(
            db, account, import_batch_id,
            date=tx_date,
            amount=tx_amount,
            currency=item.get("currency", "EUR"),
            description=item.get("description"),
            counterparty=item.get("counterparty"),
            counterparty_iban=item.get("counterparty_iban"),
            balance_after=Decimal(item["balance_after"]) if item.get("balance_after") else None,
            import_hash=item["import_hash"],
            category_id=category.id if category else None,
        )

        if category:
            result.auto_categorized += 1
        elif active_rules and apply_rules_to_transaction(active_rules, transaction, db):
            result.auto_categorized += 1

        result.imported += 1
    return result
