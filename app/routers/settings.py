import json
import logging
from decimal import Decimal, InvalidOperation
from datetime import date

from fastapi import APIRouter, Depends, Request, Form, UploadFile, File
from fastapi.responses import RedirectResponse, StreamingResponse
from sqlalchemy.orm import Session, object_session
import io

from app.database import get_db
from app.api_keys import MAX_KEYS_PER_USER, create_api_key
from app.config import APP_URL
from app.models import Account, ApiKey, Budget, Category, RecurringTransaction, Rule, Transaction, User
from app.ownership import get_owned_or_404
from app.budget_scope import category_group_id, find_budget, put_budget
from app.auth import (
    COOKIE_NAME, allowed_start_pages, hash_password, require_login, revoke_sessions, verify_password,
)
from app.validation import clean_email as _clean_email
from app.template_config import templates

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/settings")


def _decimal_default(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


@router.get("/export")
def export_settings(request: Request, db: Session = Depends(get_db)):
    user = require_login(request, db)

    # Categories: parents first, then children (so import can resolve parent names)
    all_cats = (
        db.query(Category)
        .filter(Category.user_id == user.id)
        .order_by(Category.parent_id.is_(None).desc(), Category.sort_order, Category.id)
        .all()
    )
    # Build id→name map for parent resolution
    cat_id_name = {c.id: c.name for c in all_cats}

    categories_export = []
    for c in all_cats:
        categories_export.append({
            "name": c.name,
            "parent_name": cat_id_name.get(c.parent_id) if c.parent_id else None,
            "color": c.color,
            "is_income": int(c.is_income or 0),
            "sort_order": c.sort_order,
            "exclude_from_budget": int(c.exclude_from_budget or 0),
            "exclude_from_totals": int(c.exclude_from_totals or 0),
            "is_archived": int(c.is_archived or 0),
        })

    # Rules (store category by name, not ID)
    rules_export = []
    for r in db.query(Rule).filter(Rule.user_id == user.id).order_by(Rule.id).all():
        rules_export.append({
            "name": r.name,
            "is_active": int(r.is_active or 0),
            "match_field": r.match_field,
            "match_type": r.match_type,
            "match_value": r.match_value,
            "amount_min": r.amount_min,
            "amount_max": r.amount_max,
            "assign_category_name": r.assign_category.name if r.assign_category else None,
        })

    # Recurring transactions
    recurring_export = []
    for rt in (
        db.query(RecurringTransaction)
        .filter(RecurringTransaction.user_id == user.id)
        .order_by(RecurringTransaction.id)
        .all()
    ):
        recurring_export.append({
            "name": rt.name,
            "amount_expected": rt.amount_expected,
            "frequency": rt.frequency,
            "category_name": rt.category.name if rt.category else None,
            "counterparty": rt.counterparty,
            "description_match": rt.description_match,
            "is_active": int(rt.is_active or 0),
            "start_date": rt.start_date,
            "end_date": rt.end_date,
            "active_months": rt.active_months,
        })

    # Budgets (recent 12 months to keep export compact but useful)
    budgets_export = []
    for b in db.query(Budget).filter(Budget.user_id == user.id).order_by(Budget.year, Budget.month, Budget.id).all():
        cat = db.query(Category).filter(Category.id == b.category_id).first()
        budgets_export.append({
            "year": b.year,
            "month": b.month,
            "category_name": cat.name if cat else None,
            "amount": b.amount,
        })

    payload = {
        "version": 1,
        "categories": categories_export,
        "rules": rules_export,
        "recurring": recurring_export,
        "budgets": budgets_export,
    }

    json_bytes = json.dumps(payload, default=_decimal_default, ensure_ascii=False, indent=2).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(json_bytes),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=checkthepockets-export.json"},
    )


@router.post("/import/preview")
async def import_preview(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)

    content = await file.read()
    try:
        data = json.loads(content.decode("utf-8"))
    except Exception:
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, import_error="Ongeldig JSON-bestand."),
        )

    if data.get("version") != 1:
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, import_error="Onbekende versie van het exportbestand."),
        )

    counts = {
        "categories": len(data.get("categories", [])),
        "rules": len(data.get("rules", [])),
        "recurring": len(data.get("recurring", [])),
        "budgets": len(data.get("budgets", [])),
    }

    # Pass JSON as hidden field so confirm can use it without a session
    raw_json = content.decode("utf-8")

    return templates.TemplateResponse(
        request,
        "settings/import_preview.html",
        {
            "request": request,
            "user": user,
            "counts": counts,
            "raw_json": raw_json,
        },
    )


@router.post("/import/confirm")
async def import_confirm(
    request: Request,
    raw_json: str = Form(...),
    strategy: str = Form("overwrite"),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)
    skip_existing = strategy == "skip"

    try:
        data = json.loads(raw_json)
    except Exception:
        return RedirectResponse("/settings?error=json", status_code=302)

    stats = {"categories": 0, "rules": 0, "recurring": 0, "budgets": 0, "skipped": 0}

    try:

        # --- Categories ---
        # Build local name→id map as we upsert (parents first)
        cat_name_to_id = {
            c.name: c.id
            for c in db.query(Category).filter(Category.user_id == user.id).all()
        }

        for cat in data.get("categories", []):
            name = cat.get("name", "").strip()
            if not name:
                continue
            parent_id = None
            if cat.get("parent_name"):
                parent_id = cat_name_to_id.get(cat["parent_name"])

            existing = db.query(Category).filter(
                Category.user_id == user.id, Category.name == name
            ).first()
            if existing:
                if skip_existing:
                    cat_name_to_id[name] = existing.id
                    stats["skipped"] += 1
                    continue
                existing.color = cat.get("color") or existing.color
                existing.is_income = cat.get("is_income", existing.is_income)
                existing.sort_order = cat.get("sort_order", existing.sort_order)
                existing.exclude_from_budget = cat.get("exclude_from_budget", existing.exclude_from_budget)
                existing.exclude_from_totals = cat.get("exclude_from_totals", existing.exclude_from_totals)
                existing.is_archived = cat.get("is_archived", existing.is_archived)
                if parent_id is not None:
                    existing.parent_id = parent_id
                db.flush()
                cat_name_to_id[name] = existing.id
            else:
                new_cat = Category(
                    user_id=user.id,
                    name=name,
                    parent_id=parent_id,
                    color=cat.get("color"),
                    is_income=cat.get("is_income", 0),
                    sort_order=cat.get("sort_order", 0),
                    exclude_from_budget=cat.get("exclude_from_budget", 0),
                    exclude_from_totals=cat.get("exclude_from_totals", 0),
                    is_archived=cat.get("is_archived", 0),
                )
                db.add(new_cat)
                db.flush()
                cat_name_to_id[name] = new_cat.id
                stats["categories"] += 1

        db.flush()  # one transaction for the whole import; committed at the end

        # Rebuild full cat_name_to_id after commit
        cat_name_to_id = {
            c.name: c.id
            for c in db.query(Category).filter(Category.user_id == user.id).all()
        }

        # --- Rules ---
        for rule in data.get("rules", []):
            name = rule.get("name", "").strip()
            if not name:
                continue
            cat_id = cat_name_to_id.get(rule.get("assign_category_name")) if rule.get("assign_category_name") else None

            existing = db.query(Rule).filter(
                Rule.user_id == user.id,
                Rule.name == name,
                Rule.match_field == rule.get("match_field", ""),
                Rule.match_value == rule.get("match_value", ""),
            ).first()

            if existing:
                if skip_existing:
                    stats["skipped"] += 1
                    continue
                existing.match_type = rule.get("match_type", existing.match_type)
                existing.is_active = rule.get("is_active", existing.is_active)
                existing.assign_category_id = cat_id
                amount_min = rule.get("amount_min")
                amount_max = rule.get("amount_max")
                existing.amount_min = Decimal(str(amount_min)) if amount_min is not None else None
                existing.amount_max = Decimal(str(amount_max)) if amount_max is not None else None
            else:
                amount_min = rule.get("amount_min")
                amount_max = rule.get("amount_max")
                new_rule = Rule(
                    user_id=user.id,
                    name=name,
                    is_active=rule.get("is_active", 1),
                    match_field=rule.get("match_field", "description"),
                    match_type=rule.get("match_type", "contains"),
                    match_value=rule.get("match_value", ""),
                    amount_min=Decimal(str(amount_min)) if amount_min is not None else None,
                    amount_max=Decimal(str(amount_max)) if amount_max is not None else None,
                    assign_category_id=cat_id,
                )
                db.add(new_rule)
                stats["rules"] += 1

        db.flush()  # one transaction for the whole import; committed at the end

        # --- Recurring transactions ---
        for rt in data.get("recurring", []):
            name = rt.get("name", "").strip()
            if not name:
                continue
            cat_id = cat_name_to_id.get(rt.get("category_name")) if rt.get("category_name") else None

            existing = db.query(RecurringTransaction).filter(
                RecurringTransaction.user_id == user.id,
                RecurringTransaction.name == name,
            ).first()

            start_date = None
            end_date = None
            if rt.get("start_date"):
                try:
                    start_date = date.fromisoformat(rt["start_date"])
                except (TypeError, ValueError):
                    pass  # Invalid date in an uploaded settings file: keep the default.
            if rt.get("end_date"):
                try:
                    end_date = date.fromisoformat(rt["end_date"])
                except (TypeError, ValueError):
                    pass  # Invalid date in an uploaded settings file: leave open-ended.

            if existing:
                if skip_existing:
                    stats["skipped"] += 1
                    continue
                existing.amount_expected = Decimal(str(rt.get("amount_expected", existing.amount_expected)))
                existing.frequency = rt.get("frequency", existing.frequency)
                existing.category_id = cat_id
                existing.counterparty = rt.get("counterparty", existing.counterparty)
                existing.description_match = rt.get("description_match", existing.description_match)
                existing.is_active = rt.get("is_active", existing.is_active)
                existing.start_date = start_date
                existing.end_date = end_date
                existing.active_months = rt.get("active_months", existing.active_months)
            else:
                new_rt = RecurringTransaction(
                    user_id=user.id,
                    name=name,
                    amount_expected=Decimal(str(rt.get("amount_expected", "0"))),
                    frequency=rt.get("frequency", "monthly"),
                    category_id=cat_id,
                    counterparty=rt.get("counterparty"),
                    description_match=rt.get("description_match"),
                    is_active=rt.get("is_active", 1),
                    start_date=start_date,
                    end_date=end_date,
                    active_months=rt.get("active_months"),
                )
                db.add(new_rt)
                stats["recurring"] += 1

        db.flush()  # one transaction for the whole import; committed at the end

        # --- Budgets ---
        for b in data.get("budgets", []):
            cat_name = b.get("category_name")
            if not cat_name:
                continue
            cat_id = cat_name_to_id.get(cat_name)
            if not cat_id:
                continue
            year = b.get("year")
            month = b.get("month")
            if not year or not month:
                continue

            # De export kent geen groepen: de groep volgt de rekening van de categorie.
            group_id = category_group_id(db, db.get(Category, cat_id))
            existing = find_budget(db, user.id, cat_id, group_id, year, month)

            amount = Decimal(str(b.get("amount", "0")))
            if existing:
                if skip_existing:
                    stats["skipped"] += 1
                    continue
                existing.amount = amount
            else:
                put_budget(db, user.id, cat_id, group_id, year, month, amount)
                stats["budgets"] += 1

        db.commit()
    except (InvalidOperation, ValueError, TypeError, KeyError, AttributeError) as exc:
        # A hand-edited or damaged export file: nothing is saved.
        db.rollback()
        logger.warning("Instellingen-import mislukt: %s", type(exc).__name__)
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, import_error="Het bestand bevat ongeldige waarden; er is niets geïmporteerd."),
        )

    msg = (
        f"Import voltooid: {stats['categories']} categorie(ën), "
        f"{stats['rules']} regel(s), "
        f"{stats['recurring']} terugkerend, {stats['budgets']} budget(ten) nieuw toegevoegd."
    )
    if stats["skipped"]:
        msg += f" {stats['skipped']} bestaande item(s) overgeslagen."

    return templates.TemplateResponse(
        request,
        "auth/settings.html",
        _settings_ctx(request, user, import_success=msg),
    )


# ──────────────────────────────────────────────────────────────────────────────
# Account settings (start page, password, e-mail, digest, delete)
# ──────────────────────────────────────────────────────────────────────────────

def _settings_ctx(request: Request, user: User, **extra) -> dict:
    """Basiscontext voor auth/settings.html (zodat elke render alle vaste
    opties ontvangt zoals de startpagina-dropdown)."""
    db = object_session(user)
    ctx = {
        "request": request,
        "user": user,
        "start_page_options": allowed_start_pages(user),
        "api_keys": db.query(ApiKey).filter(ApiKey.user_id == user.id).order_by(ApiKey.created_at, ApiKey.id).all(),
        "api_keys_max": MAX_KEYS_PER_USER,
        "api_status_url": f"{APP_URL.rstrip('/')}/api/v1/status",
    }
    ctx.update(extra)
    return ctx


@router.get("")
def settings_page(request: Request, db: Session = Depends(get_db)):
    user = require_login(request, db)
    return templates.TemplateResponse(
        request,
        "auth/settings.html", _settings_ctx(request, user),
    )


@router.post("/start-page")
def update_start_page(
    request: Request,
    start_page: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)
    options = allowed_start_pages(user)
    if not any(opt["path"] == start_page for opt in options):
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(
                request, user,
                start_page_error="Onbekende startpagina-optie.",
            ),
            status_code=400,
        )
    user.start_page = start_page
    db.commit()
    return templates.TemplateResponse(
        request,
        "auth/settings.html",
        _settings_ctx(request, user, start_page_success="Startpagina opgeslagen."),
    )


@router.post("/password")
def change_password(
    request: Request,
    current_password: str = Form(...),
    new_password: str = Form(...),
    new_password_confirm: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)

    errors = []
    if not verify_password(current_password, user.password_hash):
        errors.append("Huidig wachtwoord is onjuist")
    if len(new_password) < 8:
        errors.append("Nieuw wachtwoord moet minimaal 8 tekens zijn")
    if new_password != new_password_confirm:
        errors.append("Nieuwe wachtwoorden komen niet overeen")

    if errors:
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, errors=errors),
            status_code=400,
        )

    user.password_hash = hash_password(new_password)
    revoke_sessions(user)
    db.commit()

    return templates.TemplateResponse(
        request,
        "auth/settings.html",
        _settings_ctx(request, user, success="Wachtwoord succesvol gewijzigd"),
    )

@router.post("/email")
def update_email(
    request: Request,
    email: str = Form(""),
    db: Session = Depends(get_db),
):
    """Laat een user zijn/haar eigen e-mailadres zetten of wijzigen. Geen
    verificatie-flow — dit is een kleine-gebruikersgroep app, we vertrouwen
    de eigenaar."""
    user = require_login(request, db)
    cleaned = _clean_email(email)
    if cleaned is None:
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, email_error="Geen geldig e-mailadres."),
        )
    user.email = cleaned or None
    db.commit()
    return templates.TemplateResponse(
        request,
        "auth/settings.html",
        _settings_ctx(
            request, user,
            email_success=("E-mailadres opgeslagen." if cleaned else "E-mailadres verwijderd."),
        ),
    )


@router.post("/digest")
def update_digest_preferences(
    request: Request,
    enabled: str = Form(""),
    weekday: int = Form(4),
    hour: int = Form(8),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)

    user.weekly_digest_enabled = 1 if enabled == "1" else 0
    if 0 <= weekday <= 6:
        user.weekly_digest_weekday = weekday
    if 0 <= hour <= 23:
        user.weekly_digest_hour = hour
    db.commit()

    return templates.TemplateResponse(
        request,
        "auth/settings.html",
        _settings_ctx(request, user, digest_success="Digest-voorkeuren opgeslagen"),
    )


@router.post("/digest/test")
def send_test_digest(request: Request, db: Session = Depends(get_db)):
    """Verstuur direct een digest-mail naar de huidige user, zonder de 6-dagen-
    skip te triggeren of te wachten op de wekelijkse cron-tick. Gebruikt om
    SMTP/Resend-config te valideren zonder tot het ingestelde dag+uur te wachten.

    `weekly_digest_last_sent_at` wordt bewust NIET geüpdatet, zodat de echte
    wekelijkse digest deze week alsnog plaatsvindt.
    """
    import logging
    log = logging.getLogger(__name__)
    user = require_login(request, db)

    if not user.email:
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, digest_test_error="Geen e-mailadres gevonden voor je account."),
        )

    # Pre-flight diagnostic: rapporteer aan de gebruiker als de Resend-key
    # ontbreekt, in plaats van een generieke "Versturen mislukt".
    from app.config import RESEND_API_KEY, RESEND_FROM_EMAIL
    if not RESEND_API_KEY:
        log.warning(
            "Testdigest aangevraagd door %s maar RESEND_API_KEY is leeg — "
            "stel de env-var in op de deploy en herstart de container.",
            user.username,
        )
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(
                request, user,
                digest_test_error=(
                    "RESEND_API_KEY is niet ingesteld op deze deploy. "
                    "Voeg 'm toe in Portainer (env-var) en redeploy."
                ),
            ),
        )

    from app.scheduler import compute_digest_stats
    from app.email_service import send_weekly_digest

    log.info(
        "Testdigest start: user=%s to=%s from=%s",
        user.username, user.email, RESEND_FROM_EMAIL,
    )
    per_account, uncat_total, new_total = compute_digest_stats(db, user.id)
    sent = send_weekly_digest(
        to=user.email,
        username=user.username,
        per_account=per_account,
        uncat_total=uncat_total,
        new_total=new_total,
    )
    if sent:
        log.info("Testdigest succesvol verzonden naar %s", user.email)
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(
                request, user,
                digest_test_success=f"Testdigest verzonden naar {user.email}. Check ook je spam-folder.",
            ),
        )
    log.error(
        "Testdigest mislukt voor %s — Resend gaf een error terug "
        "(check container-logs voor stacktrace).",
        user.email,
    )
    return templates.TemplateResponse(
        request,
        "auth/settings.html",
        _settings_ctx(
            request, user,
            digest_test_error=(
                "Versturen mislukt. Mogelijke oorzaken: from-domein niet "
                f"geverifieerd in Resend ({RESEND_FROM_EMAIL}), API-key "
                "verlopen, of je test-mail mag alleen naar het account-"
                "geregistreerde e-mailadres (gratis tier zonder eigen domein)."
            ),
        ),
    )


@router.post("/delete-account")
def delete_account(
    request: Request,
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)

    if not verify_password(confirm_password, user.password_hash):
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, delete_error="Wachtwoord is onjuist"),
            status_code=400,
        )

    db.delete(user)
    db.commit()

    response = RedirectResponse("/login", status_code=302)
    response.delete_cookie(COOKIE_NAME)
    return response


@router.post("/delete-transactions")
def delete_all_transactions(
    request: Request,
    confirm_password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = require_login(request, db)

    if not verify_password(confirm_password, user.password_hash):
        return templates.TemplateResponse(
            request,
            "auth/settings.html",
            _settings_ctx(request, user, tx_delete_error="Wachtwoord is onjuist"),
            status_code=400,
        )

    account_ids = db.query(Account.id).filter(Account.user_id == user.id).subquery()
    deleted = db.query(Transaction).filter(Transaction.account_id.in_(account_ids)).delete(synchronize_session=False)
    db.commit()

    return templates.TemplateResponse(
        request,
        "auth/settings.html",
        _settings_ctx(request, user, success=f"{deleted} transactie(s) verwijderd."),
    )


# ──────────────────────────────────────────────────────────────────────────────
# API-sleutels voor koppelingen (ACT-63)
# ──────────────────────────────────────────────────────────────────────────────

@router.post("/api-keys")
def create_api_key_route(
    request: Request,
    name: str = Form(""),
    include_amounts: str = Form(""),
    db: Session = Depends(get_db),
):
    """Maak een sleutel en toon hem één keer; daarna staat alleen de hash in de database."""
    user = require_login(request, db)
    name = name.strip()[:100]
    count = db.query(ApiKey).filter(ApiKey.user_id == user.id).count()
    error = None
    if not name:
        error = "Geef de sleutel een naam, bijvoorbeeld de app die hem gaat gebruiken."
    elif count >= MAX_KEYS_PER_USER:
        error = f"Je hebt al {MAX_KEYS_PER_USER} sleutels. Trek er eerst een in."
    if error:
        return templates.TemplateResponse(
            request, "auth/settings.html", _settings_ctx(request, user, api_key_error=error), status_code=400,
        )
    _, raw = create_api_key(db, user.id, name, include_amounts == "1")
    db.commit()
    return templates.TemplateResponse(
        request, "auth/settings.html", _settings_ctx(request, user, new_api_key=raw, new_api_key_name=name),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api-keys/{key_id}/revoke")
def revoke_api_key(key_id: int, request: Request, db: Session = Depends(get_db)):
    """Trek een sleutel in: hij werkt meteen niet meer."""
    user = require_login(request, db)
    key = get_owned_or_404(db, ApiKey, key_id, user.id)
    db.delete(key)
    db.commit()
    return RedirectResponse("/settings?api_key=revoked#api-keys", status_code=303)
