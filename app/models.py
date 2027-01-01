from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    String,
    Numeric,
    Date,
    DateTime,
    Text,
    ForeignKey,
    Index,
    UniqueConstraint,
    text,
    Table,
)
from sqlalchemy.orm import relationship

from app.db_types import Flag

from app import clock
from app.database import Base
from app.crypto import EncryptedText


# Many-to-many: een Account heeft 0..N eigenaren (Persons); een Person kan
# eigenaar zijn van meerdere rekeningen. Composite PK.
account_owners = Table(
    "account_owners",
    Base.metadata,
    Column("account_id", Integer, ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True),
    Column("person_id", Integer, ForeignKey("persons.id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(150), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    email = Column(String(255), nullable=True)
    is_verified = Column(Flag, default=1, nullable=False)   # 1 = verified, 0 = pending email verification
    is_admin = Column(Flag, default=0, nullable=False)       # 1 = admin
    is_active = Column(Flag, default=1, nullable=False)      # 0 = deactivated by admin
    session_version = Column(Integer, nullable=False, default=0)
    # Hypotheek-module feature-flag (GJA-47). Losgekoppeld van is_admin zodat
    # hypotheek-toegang een persoonlijke-finance keuze is, niet systeembeheer.
    can_access_mortgage = Column(Flag, nullable=False, default=0)
    last_login_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=clock.now_utc)

    # Weekly digest voorkeuren — opt-in, jouw eigen ritme.
    weekly_digest_enabled = Column(Flag, default=0, nullable=False)        # 1 = abonneer, 0 = uit
    weekly_digest_weekday = Column(Integer, default=4, nullable=False)        # 0=ma ... 6=zo, default vrijdag
    weekly_digest_hour = Column(Integer, default=8, nullable=False)           # 0..23 in Europe/Amsterdam
    weekly_digest_last_sent_at = Column(DateTime, nullable=True)

    # Startpagina: de route die getoond wordt bij inloggen of bezoek aan "/".
    start_page = Column(String(100), default="/dashboard")

    accounts = relationship("Account", back_populates="user", cascade="all, delete-orphan")
    categories = relationship("Category", back_populates="user", cascade="all, delete-orphan")
    savings_plans = relationship("SavingsPlan", back_populates="user", cascade="all, delete-orphan")
    budgets = relationship("Budget", back_populates="user", cascade="all, delete-orphan")
    rules = relationship("Rule", back_populates="user", cascade="all, delete-orphan")
    recurring_transactions = relationship("RecurringTransaction", back_populates="user", cascade="all, delete-orphan")
    portfolio_assets = relationship("PortfolioAsset", back_populates="user", cascade="all, delete-orphan")
    persons = relationship("Person", back_populates="user", cascade="all, delete-orphan")
    portfolio_holdings = relationship("PortfolioHolding", back_populates="user", cascade="all, delete-orphan")
    wealth_plans = relationship("WealthPlan", back_populates="user", cascade="all, delete-orphan")
    wealth_adjustments = relationship("WealthAdjustment", back_populates="user", cascade="all, delete-orphan")
    networth_accounts = relationship("NetWorthAccount", back_populates="user", cascade="all, delete-orphan")
    networth_snapshots = relationship("NetWorthSnapshot", back_populates="user", cascade="all, delete-orphan")
    budget_presets = relationship("BudgetPreset", back_populates="user", cascade="all, delete-orphan")
    auth_tokens = relationship("AuthToken", back_populates="user", cascade="all, delete-orphan")


class AuthToken(Base):
    __tablename__ = "auth_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    token = Column(String(128), unique=True, nullable=False)
    token_type = Column(String(20), nullable=False)  # verify_email | reset_password | invite
    email = Column(String(255), nullable=True)        # stored on invite tokens
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=clock.now_utc, nullable=False)

    user = relationship("User", back_populates="auth_tokens")


class ApiKey(Base):
    """Sleutel voor de alleen-lezen API (ACT-63). Alleen de sha256 van de sleutel wordt bewaard.

    `hint` zijn de eerste tekens, om sleutels in de lijst uit elkaar te houden. Zonder
    `include_amounts` geeft de API alleen oordelen en percentages, geen bedragen in euro.
    """
    __tablename__ = "api_keys"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    key_hash = Column(String(64), nullable=False, unique=True)
    hint = Column(String(12), nullable=False)
    include_amounts = Column(Flag, default=0, nullable=False)
    created_at = Column(DateTime, default=clock.now_utc)
    last_used_at = Column(DateTime, nullable=True)


class AccountGroup(Base):
    """Rekeningen die functioneel één rekening vormen (bijv. betaalrekening + bunq-potje).

    Elke rekening zit in precies één groep; een nieuwe rekening krijgt vanzelf een eigen
    groep (zie ``app/account_groups.py``). Budgetten gelden per groep (ACT-55).
    """
    __tablename__ = "account_groups"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=clock.now_utc)

    accounts = relationship("Account", back_populates="group")


class Account(Base):
    __tablename__ = "accounts"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    iban = Column(String(34), nullable=True)
    bank = Column(String(50), nullable=False)  # "abn_amro", "bunq", "ics"
    external_uid = Column(String(255), nullable=True, index=True)  # Enable Banking account_uid
    kind = Column(String(20), nullable=False, default="payment", server_default="payment")  # "payment" of "savings"
    group_id = Column(Integer, ForeignKey("account_groups.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="accounts")
    group = relationship("AccountGroup", back_populates="accounts")
    transactions = relationship(
        "Transaction", back_populates="account", cascade="all, delete-orphan"
    )
    categories = relationship(
        "Category", back_populates="account", cascade="all, delete-orphan"
    )
    savings_plans = relationship(
        "SavingsPlan", back_populates="account", cascade="all, delete-orphan"
    )
    owners = relationship(
        "Person", secondary=account_owners, back_populates="accounts",
        order_by="Person.sort_order",
    )

    __table_args__ = (
        UniqueConstraint("user_id", "iban", "bank", name="uq_user_account"),
    )


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    name = Column(String(100), nullable=False)
    parent_id = Column(Integer, ForeignKey("categories.id"), nullable=True)
    color = Column(String(7), nullable=True)
    created_at = Column(DateTime, default=clock.now_utc)
    is_income = Column(Flag, default=0)
    sort_order = Column(Integer, default=0, nullable=False)
    exclude_from_budget = Column(Flag, default=0, nullable=False)
    exclude_from_totals = Column(Flag, default=0, nullable=False)
    is_archived = Column(Flag, default=0, nullable=False)
    # LIN-45: markering waarmee een scenario-factor wordt toegepast.
    # Waardes: "municipal" | "insurance" | "mortgage" | NULL (geen auto-factor).
    cost_scale_type = Column(String(20), nullable=True)

    user = relationship("User", back_populates="categories")
    account = relationship("Account", back_populates="categories")
    parent = relationship("Category", remote_side=[id], backref="children")
    transactions = relationship("Transaction", back_populates="category")
    savings_lines = relationship("SavingsLine", back_populates="category")
    budgets = relationship("Budget", back_populates="category")

    __table_args__ = (
        UniqueConstraint("user_id", "account_id", "name", name="uq_user_account_category"),
        # NULL != NULL: the constraint above does not stop duplicate names among the
        # categories that belong to no account ("global" ones).
        Index(
            "uq_user_category_global_name", "user_id", "name", unique=True,
            postgresql_where=text("account_id IS NULL"), sqlite_where=text("account_id IS NULL"),
        ),
    )


class Rule(Base):
    __tablename__ = "rules"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    is_active = Column(Flag, default=1)  # 1=active, 0=inactive

    # IF conditions
    match_field = Column(String(20), nullable=False)  # "counterparty", "description", "counterparty_iban"
    match_type = Column(String(20), nullable=False)  # "contains", "exact", "starts_with"
    match_value = Column(String(255), nullable=False)
    amount_min = Column(Numeric(12, 2), nullable=True)
    amount_max = Column(Numeric(12, 2), nullable=True)
    condition_account_id = Column(Integer, ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)

    # THEN actions
    assign_category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    action_rename_counterparty = Column(String(255), nullable=True)
    action_set_reviewed = Column(Flag, default=0, nullable=False)

    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="rules")
    assign_category = relationship("Category")
    condition_account = relationship("Account", foreign_keys=[condition_account_id])


class RecurringTransaction(Base):
    __tablename__ = "recurring_transactions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    name = Column(String(150), nullable=False)
    amount_expected = Column(Numeric(12, 2), nullable=False)
    frequency = Column(String(20), nullable=False)  # "monthly", "weekly", "yearly", "quarterly"
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    counterparty = Column(String(255), nullable=True)
    description_match = Column(String(255), nullable=True)  # for auto-detection
    is_active = Column(Flag, default=1)
    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    active_months = Column(String(50), nullable=True)  # comma-separated month numbers, NULL = all
    skipped_months = Column(String(2000), nullable=True)  # comma-separated "YYYY-MM" — maanden waarin deze verwachting NIET plaatsvindt
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="recurring_transactions")
    account = relationship("Account")
    category = relationship("Category")


class RuleSuggestion(Base):
    __tablename__ = "rule_suggestions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    match_value = Column(String(255), nullable=False)
    match_field = Column(String(20), nullable=False, default="description")
    counterparty_clean = Column(String(255), nullable=True)
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    category_name = Column(String(100), nullable=True)
    reasoning = Column(Text, nullable=True)
    uncat_count = Column(Integer, default=0, nullable=False)
    cat_count = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User")
    category = relationship("Category")


class MerchantCategorySuggestion(Base):
    """AI-categorie per tegenpartij, één keer gevraagd en daarna hergebruikt (ACT-58).

    `merchant_hash` is een HMAC van de genormaliseerde naam, zodat er geen leesbare tegenpartij
    naast de versleutelde transactievelden staat. `category_id` NULL betekent "AI wist het niet":
    ook dat bewaren we, zodat dezelfde naam niet opnieuw wordt gevraagd.
    """
    __tablename__ = "merchant_category_suggestions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    merchant_hash = Column(String(64), nullable=False)
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=clock.now_utc)

    __table_args__ = (
        UniqueConstraint("user_id", "merchant_hash", name="uq_merchant_suggestion_user_hash"),
    )


class SubscriptionMark(Base):
    """Wat de gebruiker over een herkend abonnement heeft vastgelegd (ACT-62).

    `subscription_key` is een HMAC van de genormaliseerde tegenpartij en het ritme, zodat er geen
    leesbare tegenpartij naast de versleutelde transactievelden staat. `status`: "cancelled"
    (opgezegd op `cancelled_on`) of "ignored" (geen abonnement, niet meer tonen).
    """
    __tablename__ = "subscription_marks"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    subscription_key = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False)
    cancelled_on = Column(Date, nullable=True)
    created_at = Column(DateTime, default=clock.now_utc)

    __table_args__ = (
        UniqueConstraint("user_id", "subscription_key", name="uq_subscription_mark_user_key"),
    )


class RecurringSuggestion(Base):
    __tablename__ = "recurring_suggestions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(150), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    frequency = Column(String(20), nullable=False)
    counterparty_match = Column(String(255), nullable=True)
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="SET NULL"), nullable=True)
    category_name = Column(String(100), nullable=True)
    reasoning = Column(Text, nullable=True)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User")
    category = relationship("Category")


class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False, index=True)
    date = Column(Date, nullable=False, index=True)
    # Oorspronkelijke boekingsdatum door de bank; wordt gevuld zodra de
    # zichtbare datum verplaatst wordt bij koppelen aan een terugkerend item
    # waarvan de periode afwijkt (bv. hypotheek op 31-12 voor de januari-termijn).
    original_date = Column(Date, nullable=True)
    amount = Column(Numeric(12, 2), nullable=False)
    currency = Column(String(3), default="EUR")
    description = Column(EncryptedText, nullable=True)        # encrypted when FIELD_ENCRYPTION_KEY is set
    counterparty = Column(EncryptedText, nullable=True)        # encrypted when FIELD_ENCRYPTION_KEY is set
    counterparty_iban = Column(EncryptedText, nullable=True)   # encrypted when FIELD_ENCRYPTION_KEY is set
    balance_after = Column(Numeric(12, 2), nullable=True)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True, index=True)
    parent_id = Column(Integer, ForeignKey("transactions.id", ondelete="CASCADE"), nullable=True, index=True)
    import_hash = Column(String(64), nullable=False)
    # sha256 of the bank's own transaction id (Enable Banking entry_reference). Not unique: banks
    # without real ids get a generated one that can move to another booking (ACT-61).
    bank_reference = Column(String(64), nullable=True)
    is_excluded = Column(Flag, default=0, nullable=False)
    is_reviewed = Column(Flag, default=0, nullable=False)
    is_projected = Column(Flag, default=0, nullable=False)
    recurring_id = Column(Integer, ForeignKey("recurring_transactions.id", ondelete="SET NULL"), nullable=True, index=True)
    transfer_id = Column(Integer, ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True, index=True)
    assigned_by_rule_id = Column(Integer, ForeignKey("rules.id", ondelete="SET NULL"), nullable=True, index=True)
    import_batch_id = Column(Integer, ForeignKey("import_batches.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, default=clock.now_utc)

    __table_args__ = (
        UniqueConstraint("account_id", "import_hash", name="uq_transaction_account_import_hash"),
        Index("ix_transactions_account_bank_reference", "account_id", "bank_reference"),
    )

    account = relationship("Account", back_populates="transactions")
    category = relationship("Category", back_populates="transactions")
    parent = relationship(
        "Transaction", remote_side="Transaction.id", foreign_keys="[Transaction.parent_id]", back_populates="children",
    )
    # Split parts die hun ouder volgen: een ORM-delete van de ouder verwijdert ze ook (anders werden ze
    # wezen met parent_id NULL); de database doet hetzelfde via ON DELETE CASCADE.
    children = relationship(
        "Transaction", foreign_keys="[Transaction.parent_id]", back_populates="parent",
        cascade="all, delete-orphan", passive_deletes=True,
    )
    assigned_by_rule = relationship("Rule", foreign_keys=[assigned_by_rule_id])


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True, index=True)
    source = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False, default="completed")
    total_count = Column(Integer, nullable=False, default=0)
    imported_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    rejected_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=clock.now_utc, nullable=False)

    user = relationship("User")
    account = relationship("Account")
    transactions = relationship("Transaction", backref="import_batch")


class SavingsPlan(Base):
    __tablename__ = "savings_plans"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    year = Column(Integer, nullable=False)
    starting_balance = Column(Numeric(12, 2), default=0)
    source_plan_id = Column(
        Integer, ForeignKey("savings_plans.id", ondelete="SET NULL"), nullable=True,
    )
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="savings_plans")
    account = relationship("Account", back_populates="savings_plans")
    source_plan = relationship(
        "SavingsPlan", remote_side="SavingsPlan.id", foreign_keys=[source_plan_id],
    )
    lines = relationship(
        "SavingsLine", back_populates="plan", cascade="all, delete-orphan",
        order_by="SavingsLine.sort_order",
    )

    __table_args__ = (
        UniqueConstraint("account_id", "year", name="uq_savings_plan_account_year"),
        Index("ix_savings_plans_user_year", "user_id", "year"),
    )


class SavingsLine(Base):
    __tablename__ = "savings_lines"

    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("savings_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=True)
    is_income = Column(Flag, default=0, nullable=False)
    annual_budget = Column(Numeric(12, 2), default=0)
    frequency = Column(String(20), nullable=False, default="monthly")
    default_amount = Column(Numeric(12, 2), default=0)
    sort_order = Column(Integer, default=0)

    plan = relationship("SavingsPlan", back_populates="lines")
    category = relationship("Category", back_populates="savings_lines")
    entries = relationship(
        "SavingsEntry", back_populates="line", cascade="all, delete-orphan",
        order_by="SavingsEntry.month",
    )


class SavingsEntry(Base):
    __tablename__ = "savings_entries"

    id = Column(Integer, primary_key=True)
    line_id = Column(Integer, ForeignKey("savings_lines.id", ondelete="CASCADE"), nullable=False, index=True)
    month = Column(Integer, nullable=False)
    amount = Column(Numeric(12, 2), nullable=True)
    status = Column(String(20), default="forecast")  # forecast, pending, confirmed

    line = relationship("SavingsLine", back_populates="entries")

    __table_args__ = (
        UniqueConstraint("line_id", "month", name="uq_savings_entry_line_month"),
    )


class PortfolioAsset(Base):
    __tablename__ = "portfolio_assets"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(100), nullable=False)       # "Goud", "Zilver", "Bitcoin", "ASML"
    symbol = Column(String(20), nullable=False)       # "XAU", "XAG", "bitcoin", "ASML.AS"
    asset_class = Column(String(20), nullable=False)  # "metal", "crypto", "stock"
    unit = Column(String(20), default="oz")           # "oz", "gram", "coin", "aandeel"
    ticker = Column(String(20), nullable=True)        # Optional stock ticker, e.g. "ASML.AS"
    exchange = Column(String(50), nullable=True)      # Optional exchange, e.g. "Euronext Amsterdam"
    current_price_eur = Column(Numeric(16, 4), default=0)
    price_updated_at = Column(DateTime, nullable=True)
    monthly_growth_pct = Column(Numeric(6, 2), default=0)
    cashout_fee_fixed_eur = Column(Numeric(12, 2), default=0)
    cashout_fee_pct = Column(Numeric(6, 2), default=0)
    # Spread (% lager dan spot) die op de gehaalde prijs wordt toegepast bij
    # auto-fetch. Voor edelmetalen via Goldrepublic-achtige bronnen ligt dit
    # rond 0,6% onder spot. 0 = geen aanpassing (raw spot price).
    spread_pct = Column(Numeric(6, 2), default=0)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="portfolio_assets")
    holdings = relationship("PortfolioHolding", back_populates="asset", cascade="all, delete-orphan")


class Person(Base):
    __tablename__ = "persons"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    birthdate = Column(Date, nullable=True)
    sort_order = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="persons")
    holdings = relationship("PortfolioHolding", back_populates="person", cascade="all, delete-orphan")
    accounts = relationship(
        "Account", secondary=account_owners, back_populates="owners",
    )


class PortfolioHolding(Base):
    __tablename__ = "portfolio_holdings"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    asset_id = Column(Integer, ForeignKey("portfolio_assets.id", ondelete="CASCADE"), nullable=False)
    person_id = Column(Integer, ForeignKey("persons.id", ondelete="CASCADE"), nullable=False)
    quantity = Column(Numeric(16, 8), default=0)
    monthly_contribution_eur = Column(Numeric(12, 2), default=0)

    user = relationship("User", back_populates="portfolio_holdings")
    asset = relationship("PortfolioAsset", back_populates="holdings")
    person = relationship("Person", back_populates="holdings")

    __table_args__ = (
        UniqueConstraint("user_id", "asset_id", "person_id", name="uq_holding_user_asset_person"),
    )


class Budget(Base):
    __tablename__ = "budgets"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    category_id = Column(Integer, ForeignKey("categories.id"), nullable=False)
    year = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)
    amount = Column(Numeric(12, 2), nullable=False, default=0)
    # ACT-55b: het budget geldt voor een rekeninggroep; NULL = niet aan een groep gebonden (legacy/global).
    group_id = Column(Integer, ForeignKey("account_groups.id", ondelete="SET NULL"), nullable=True, index=True)

    user = relationship("User", back_populates="budgets")
    category = relationship("Category", back_populates="budgets")
    group = relationship("AccountGroup")

    __table_args__ = (
        UniqueConstraint("user_id", "category_id", "group_id", "year", "month", name="uq_budget_user_cat_group_year_month"),
        # NULL != NULL: zonder groep houdt deze partiële index de combinatie toch uniek.
        Index(
            "uq_budget_user_cat_year_month_nogroup", "user_id", "category_id", "year", "month",
            unique=True, postgresql_where=text("group_id IS NULL"), sqlite_where=text("group_id IS NULL"),
        ),
    )


class BudgetPreset(Base):
    __tablename__ = "budget_presets"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(100), nullable=False)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="budget_presets")
    lines = relationship("BudgetPresetLine", back_populates="preset", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_budget_preset_user_name"),
    )


class BudgetPresetLine(Base):
    __tablename__ = "budget_preset_lines"

    id = Column(Integer, primary_key=True)
    preset_id = Column(Integer, ForeignKey("budget_presets.id", ondelete="CASCADE"), nullable=False)
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="CASCADE"), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False, default=0)

    preset = relationship("BudgetPreset", back_populates="lines")
    category = relationship("Category")


class NetWorthAccount(Base):
    __tablename__ = "networth_accounts"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    name = Column(String(150), nullable=False)
    account_type = Column(String(20), nullable=False)  # "asset" or "liability"
    category = Column(String(50), nullable=False)  # "savings", "investment", "property", "mortgage", "loan", "other"
    balance = Column(Numeric(14, 2), default=0)
    notes = Column(Text, nullable=True)
    is_active = Column(Flag, default=1)
    updated_at = Column(DateTime, default=clock.now_utc)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="networth_accounts")
    snapshots = relationship("NetWorthSnapshot", back_populates="account", cascade="all, delete-orphan")


class NetWorthSnapshot(Base):
    __tablename__ = "networth_snapshots"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    account_id = Column(Integer, ForeignKey("networth_accounts.id", ondelete="CASCADE"), nullable=False)
    year = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)
    balance = Column(Numeric(14, 2), nullable=False, default=0)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User", back_populates="networth_snapshots")
    account = relationship("NetWorthAccount", back_populates="snapshots")

    __table_args__ = (
        UniqueConstraint("account_id", "year", "month", name="uq_networth_snapshot_account_year_month"),
    )


class BankConnection(Base):
    """PSD2 bank connection via Enable Banking."""
    __tablename__ = "bank_connections"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    bank_name = Column(String(100), nullable=False)        # ASPSP name, e.g. "ING"
    display_name = Column(String(100), nullable=True)      # Custom user-facing name
    bank_country = Column(String(2), nullable=False, default="NL")
    session_id = Column(String(255), nullable=True)        # Enable Banking session ID
    accounts_json = Column(Text, nullable=True)             # JSON list of {uid, iban, name}
    valid_until = Column(DateTime, nullable=True)           # consent expiry
    status = Column(String(20), nullable=False, default="pending")  # pending, active, expired, revoked
    last_synced_at = Column(DateTime, nullable=True)
    last_sync_status = Column(String(20), nullable=False, default="never")
    last_sync_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User")


class HouseholdFinance(Base):
    """Stabiele huishoud-waardes die alle hypotheek-scenarios gebruiken."""
    __tablename__ = "household_finance"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)

    salary_primary = Column(Numeric(12, 2), default=0)
    salary_primary_name = Column(String(100), nullable=True)
    salary_secondary = Column(Numeric(12, 2), default=0)
    salary_secondary_name = Column(String(100), nullable=True)

    existing_mortgage_pim = Column(Numeric(12, 2), default=0)
    existing_mortgage_interest_only = Column(Numeric(12, 2), default=0)
    existing_mortgage_interest_only_monthly = Column(Numeric(12, 2), default=0)
    existing_mortgage_pim_rate = Column(Numeric(6, 4), default=0)
    existing_mortgage_pim_refund_rate = Column(Numeric(6, 4), default=0)

    current_home_debt = Column(Numeric(12, 2), default=0)
    tax_rate = Column(Numeric(6, 4), default=Decimal("0.3697"))
    notional_rent_value = Column(Numeric(12, 2), default=Decimal("3600"))
    purchase_costs_pct = Column(Numeric(6, 4), default=Decimal("0.025"))
    selling_costs_pct = Column(Numeric(6, 4), default=Decimal("0.015"))
    # HRA-correctiefactor: afwijking tussen modelmatige teruggaaf en werkelijke
    # aangifte (2025 aangifte €3.043 vs modelberekening €3.209 → factor 0,9482).
    # Default 1,0 = geen correctie. Kalibreer na elke aangifte.
    hra_correction_factor = Column(Numeric(5, 4), nullable=False, default=Decimal("1.0000"))
    # Eigenwoningforfait-percentage. 2026: 0,35% tot drempel, 2,35% daarboven.
    # Alleen de lage grens is configureerbaar; drempel + hoge tarief staan vast.
    ewf_pct = Column(Numeric(6, 4), nullable=False, default=Decimal("0.0035"))
    # Jaarlijkse groeipercentages voor scenario-projecties. Gelden voor ALLE
    # scenarios van deze user.
    # * inflation_pct: verhoogt de budget-categorieën (excl. hypotheek) elk jaar.
    #   Default 2,5% — tussen het 10-jr NL-CPI gemiddelde (2,8%) en het ECB-doel
    #   op lange termijn (2,0%).
    # * contribution_growth_pct: verhoogt de persoons-bijdragen elk jaar.
    #   Default 3,0% — typische loon-indexering in NL.
    inflation_pct = Column(Numeric(5, 4), nullable=False, default=Decimal("0.0250"))
    contribution_growth_pct = Column(Numeric(5, 4), nullable=False, default=Decimal("0.0300"))

    # Jaarlijkse inkomsten/uitgaven die op de spaarrekening landen. Worden
    # gebruikt in het "Jaarlijks spaarsaldo"-overzicht op de scenario-detail
    # pagina. Allemaal bedragen per jaar, default 0.
    annual_child_benefit = Column(Numeric(10, 2), nullable=False, default=Decimal("0"))
    annual_private_loan_refund = Column(Numeric(10, 2), nullable=False, default=Decimal("0"))
    annual_extra_primary = Column(Numeric(10, 2), nullable=False, default=Decimal("0"))
    annual_extra_secondary = Column(Numeric(10, 2), nullable=False, default=Decimal("0"))
    annual_vacation_budget = Column(Numeric(10, 2), nullable=False, default=Decimal("0"))
    annual_house_budget = Column(Numeric(10, 2), nullable=False, default=Decimal("0"))

    # Rente voor een overbruggingshypotheek. Default 4,20% (ABN variabele
    # overbruggingslening-rente op 2026-04-24). De 1-jaar-vast variant staat
    # op 4,65%. Geldt voor alle scenarios — aanpasbaar op de huishouden-pagina.
    bridge_rate_pct = Column(Numeric(6, 4), nullable=False, default=Decimal("0.0420"))

    created_at = Column(DateTime, default=clock.now_utc)
    updated_at = Column(DateTime, default=clock.now_utc, onupdate=clock.now_utc)

    user = relationship("User")


class MortgageRateTable(Base):
    """Rente-tabel per user: rentevast × LTV-bucket → %."""
    __tablename__ = "mortgage_rate_table"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    fixed_years = Column(Integer, nullable=False)
    ltv_max_pct = Column(Numeric(6, 4), nullable=False)
    interest_rate = Column(Numeric(6, 4), nullable=False)
    updated_at = Column(DateTime, default=clock.now_utc, onupdate=clock.now_utc)

    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("user_id", "fixed_years", "ltv_max_pct", name="uq_rate_user_fixed_ltv"),
    )


class MortgageScenario(Base):
    """Een hypotheek-scenario voor één potentieel huis."""
    __tablename__ = "mortgage_scenarios"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    name = Column(String(150), nullable=False)
    valuation = Column(Numeric(12, 2), default=0)
    offer = Column(Numeric(12, 2), default=0)
    renovation_cost = Column(Numeric(12, 2), default=0)
    own_contribution = Column(Numeric(12, 2), default=0)
    sale_old_home = Column(Numeric(12, 2), default=0)
    # Per-scenario aan/verkoopkosten (LIN-44). Percentages, default 2,5 / 1,5.
    purchase_fee_pct = Column(Numeric(5, 2), nullable=False, default=Decimal("2.5"))
    sale_fee_pct = Column(Numeric(5, 2), nullable=False, default=Decimal("1.5"))
    # LIN-45: schaal-factoren die op auto-overrides worden toegepast
    # (municipal = OZB/heffingen, insurance = opstal/inboedel).
    municipal_cost_factor = Column(Numeric(4, 2), nullable=False, default=Decimal("1.50"))
    insurance_cost_factor = Column(Numeric(4, 2), nullable=False, default=Decimal("1.50"))
    # WOZ-waarde voor eigenwoningforfait. NULL → fallback = valuation (taxatie).
    # Zet dit als je een WOZ-beschikking hebt die afwijkt van de taxatie.
    woz_value = Column(Numeric(12, 2), nullable=True)
    # Overbruggings-timing. Als overdracht nieuwe huis vóór verkoop oude huis
    # plaatsvindt, heb je een overbruggingshypotheek nodig voor de overwaarde.
    # Periode = sale_date_old − transfer_date_new (in maanden).
    transfer_date_new = Column(Date, nullable=True)
    sale_date_old = Column(Date, nullable=True)
    # Hoeveel je overbrugt. NULL → fallback = berekende overwaarde oude woning.
    bridge_amount_override = Column(Numeric(12, 2), nullable=True)
    # Hoeveel van de maandelijkse hypotheek-rente-teruggaaf (HRA) daadwerkelijk
    # wordt gebruikt om de maandlasten te verlagen. De rest valt vrij als
    # jaarlijks spaarbedrag. NULL = oude gedrag (volledige teruggaaf → maandlast).
    monthly_refund_usage = Column(Numeric(10, 2), nullable=True)
    energy_label = Column(String(2), default="A")
    notes = Column(Text, nullable=True)
    funda_url = Column(String(500), nullable=True)
    photo_url = Column(String(500), nullable=True)
    is_archived = Column(Flag, default=0)
    created_at = Column(DateTime, default=clock.now_utc)
    updated_at = Column(DateTime, default=clock.now_utc, onupdate=clock.now_utc)

    user = relationship("User")
    variants = relationship(
        "MortgageVariant", back_populates="scenario", cascade="all, delete-orphan"
    )
    existing_mortgages = relationship(
        "ScenarioExistingMortgage",
        back_populates="scenario",
        cascade="all, delete-orphan",
        order_by="ScenarioExistingMortgage.sort_order, ScenarioExistingMortgage.id",
    )


class ScenarioExistingMortgage(Base):
    """Bestaande hypotheek die in dit scenario wordt meegenomen (LIN-44)."""
    __tablename__ = "scenario_existing_mortgages"

    id = Column(Integer, primary_key=True)
    scenario_id = Column(
        Integer, ForeignKey("mortgage_scenarios.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    name = Column(String(100), nullable=False)
    balance_eur = Column(Numeric(12, 2), nullable=False, default=0)
    mortgage_type = Column(String(20), nullable=False, default="annuity")  # "annuity" | "interest_only"
    rate_pct = Column(Numeric(6, 3), nullable=True)
    months_remaining = Column(Integer, nullable=True)
    monthly_payment_eur = Column(Numeric(10, 2), nullable=True)
    sort_order = Column(Integer, default=0, nullable=False)
    # Wanneer 0 telt deze hypotheek niet mee in de LTV-berekening van de
    # nieuwe financiering. Gebruikt voor privé-leningen (bv. van familie/Pim)
    # die juridisch geen hypotheek-recht op het nieuwe pand krijgen, terwijl
    # ze wel deel zijn van de dekking (overwaarde-aftrek + nieuwe-annuïteit).
    # Default 1 = meetellen (normaal gedrag voor bank-hypotheken).
    counts_in_ltv = Column(Flag, nullable=False, default=1)
    # Einddatum hypotheekrenteaftrek. Na deze datum telt de rente niet meer
    # mee voor HRA (de schuld loopt door maar verhuist effectief naar box 3).
    # Leeg = altijd aftrekbaar (bv. nieuwe annuïteit 30 jr na afsluiten). Voor
    # oude aflossingsvrije hypotheken (Wet IB 2001, 30-jr-regel): typisch
    # 30 jaar na fiscale startdatum.
    hra_end_date = Column(Date, nullable=True)
    # Rentesprong: veel bestaande leningen hebben een rentevast-periode die op
    # een specifieke datum afloopt, waarna een nieuwe rente geldt. Beide velden
    # samen beschrijven die stap. Leeg = rente blijft constant op rate_pct.
    rate_pct_after = Column(Numeric(6, 3), nullable=True)
    rate_change_date = Column(Date, nullable=True)

    scenario = relationship("MortgageScenario", back_populates="existing_mortgages")


class MortgageVariant(Base):
    """Rentevast-keuze binnen één hypotheek-scenario."""
    __tablename__ = "mortgage_variants"

    id = Column(Integer, primary_key=True)
    scenario_id = Column(Integer, ForeignKey("mortgage_scenarios.id", ondelete="CASCADE"), nullable=False)
    fixed_years = Column(Integer, nullable=False)
    interest_rate_override = Column(Numeric(6, 4), nullable=True)

    scenario = relationship("MortgageScenario", back_populates="variants")

    __table_args__ = (
        UniqueConstraint("scenario_id", "fixed_years", name="uq_variant_scenario_fixed"),
    )


class MortgageScenarioBudget(Base):
    """Scenario-specifieke budget-override per categorie."""
    __tablename__ = "mortgage_scenario_budgets"

    id = Column(Integer, primary_key=True)
    scenario_id = Column(
        Integer, ForeignKey("mortgage_scenarios.id", ondelete="CASCADE"), nullable=False,
    )
    category_id = Column(
        Integer, ForeignKey("categories.id", ondelete="CASCADE"), nullable=False,
    )
    amount = Column(Numeric(12, 2), nullable=False, default=0)
    # LIN-45: "auto" = laatst gezet door factor-engine / hypotheek-som,
    # "manual" = user heeft de waarde expliciet vastgelegd (wint van auto).
    source = Column(String(10), nullable=False, default="manual")

    scenario = relationship("MortgageScenario")
    category = relationship("Category")

    __table_args__ = (
        UniqueConstraint(
            "scenario_id", "category_id", name="uq_scenario_budget_scenario_category",
        ),
    )


class ScenarioPersonContribution(Base):
    """Maandbijdrage van één persoon aan één scenario (LIN-45)."""
    __tablename__ = "scenario_person_contributions"

    id = Column(Integer, primary_key=True)
    scenario_id = Column(
        Integer, ForeignKey("mortgage_scenarios.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    person_id = Column(
        Integer, ForeignKey("persons.id", ondelete="CASCADE"), nullable=False, index=True,
    )
    monthly_contribution_eur = Column(Numeric(10, 2), nullable=False, default=0)

    scenario = relationship("MortgageScenario")
    person = relationship("Person")

    __table_args__ = (
        UniqueConstraint(
            "scenario_id", "person_id", name="uq_scenario_person_contribution",
        ),
    )


class PortfolioPriceSnapshot(Base):
    __tablename__ = "portfolio_price_snapshots"

    id = Column(Integer, primary_key=True)
    asset_id = Column(Integer, ForeignKey("portfolio_assets.id", ondelete="CASCADE"), nullable=False)
    year = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)
    price_eur = Column(Numeric(16, 4), nullable=False)
    created_at = Column(DateTime, default=clock.now_utc)

    asset = relationship("PortfolioAsset")

    __table_args__ = (
        UniqueConstraint("asset_id", "year", "month", name="uq_price_snapshot_asset_year_month"),
    )


class WealthPlan(Base):
    """Frozen January baseline for a user's yearly wealth forecast."""

    __tablename__ = "wealth_plans"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    year = Column(Integer, nullable=False)
    captured_at = Column(DateTime, default=clock.now_utc, nullable=False)
    captured_automatically = Column(Flag, default=0, nullable=False)

    user = relationship("User", back_populates="wealth_plans")
    entries = relationship("WealthPlanEntry", back_populates="plan", cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("user_id", "year", name="uq_wealth_plan_user_year"),)


class WealthPlanEntry(Base):
    """A person's frozen opening-of-month portfolio and savings values."""

    __tablename__ = "wealth_plan_entries"

    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("wealth_plans.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id = Column(Integer, ForeignKey("persons.id", ondelete="CASCADE"), nullable=False, index=True)
    month = Column(Integer, nullable=False)
    portfolio_amount = Column(Numeric(14, 2), nullable=False, default=0)
    savings_amount = Column(Numeric(14, 2), nullable=False, default=0)
    total_amount = Column(Numeric(14, 2), nullable=False, default=0)

    plan = relationship("WealthPlan", back_populates="entries")
    person = relationship("Person")

    __table_args__ = (UniqueConstraint("plan_id", "person_id", "month", name="uq_wealth_plan_entry_month"),)


class WealthAdjustment(Base):
    """A one-off euro booking for a person's portfolio asset in one month."""

    __tablename__ = "wealth_adjustments"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_id = Column(Integer, ForeignKey("portfolio_assets.id", ondelete="CASCADE"), nullable=False)
    person_id = Column(Integer, ForeignKey("persons.id", ondelete="CASCADE"), nullable=False)
    year = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)
    amount = Column(Numeric(14, 2), nullable=False)

    user = relationship("User", back_populates="wealth_adjustments")
    asset = relationship("PortfolioAsset")
    person = relationship("Person")

    __table_args__ = (UniqueConstraint("user_id", "asset_id", "person_id", "year", "month", name="uq_wealth_adjustment_month"),)


class SchedulerRunLog(Base):
    """Eén rij per scheduler-job-uitvoering; gebruikt door /admin/scheduler."""

    __tablename__ = "scheduler_run_log"

    id = Column(Integer, primary_key=True)
    job_id = Column(String(64), nullable=False, index=True)
    started_at = Column(DateTime, default=clock.now_utc, index=True, nullable=False)
    finished_at = Column(DateTime, nullable=True)
    status = Column(String(16), nullable=False, default="running")  # running|ok|error
    summary = Column(Text, nullable=True)


class BunqConnection(Base):
    """Eigen bunq API-sleutel van een gebruiker (ACT-31). Alle geheimen zijn versleuteld."""
    __tablename__ = "bunq_connections"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    api_key = Column(EncryptedText, nullable=False)
    private_key_pem = Column(EncryptedText, nullable=True)       # eigen RSA-sleutel voor ondertekenen
    installation_token = Column(EncryptedText, nullable=True)
    last_checked_at = Column(DateTime, nullable=True)
    last_status = Column(String(20), nullable=False, default="never")  # never, ok, error
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=clock.now_utc)

    user = relationship("User")


class BunqAccountLink(Base):
    """Een rekening uit bunq en of/naar welke eigen rekening die geïmporteerd wordt (ACT-31b)."""
    __tablename__ = "bunq_account_links"

    id = Column(Integer, primary_key=True)
    connection_id = Column(Integer, ForeignKey("bunq_connections.id", ondelete="CASCADE"), nullable=False, index=True)
    bunq_account_id = Column(BigInteger, nullable=False)
    description = Column(String(255), nullable=True)
    iban = Column(String(34), nullable=True)
    bunq_kind = Column(String(60), nullable=True)        # bv. MonetaryAccountSavings
    bunq_status = Column(String(30), nullable=True)      # ACTIVE, CANCELLED, ...
    balance = Column(Numeric(14, 2), nullable=True)
    enabled = Column(Flag, nullable=False, default=0, server_default="0")
    account_id = Column(Integer, ForeignKey("accounts.id", ondelete="SET NULL"), nullable=True)
    last_payment_id = Column(BigInteger, nullable=True)  # hoogste betaling-id die verwerkt is (bunq-id's > 2^31)
    last_synced_at = Column(DateTime, nullable=True)

    account = relationship("Account")

    __table_args__ = (
        UniqueConstraint("connection_id", "bunq_account_id", name="uq_bunq_link_account"),
    )


class AgreementItem(Base):
    """Een post in de afspraken (ACT-64): gezamenlijk (telt als bijdrage) of privé (eigen vaste post)."""
    __tablename__ = "agreement_items"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    sort_order = Column(Integer, nullable=False, default=0, server_default="0")
    is_private = Column(Flag, nullable=False, default=0, server_default="0")
    # Inactief: blijft in de historie staan, verdwijnt uit nieuwe periodes.
    is_active = Column(Flag, nullable=False, default=1, server_default="1")
    created_at = Column(DateTime, default=clock.now_utc)

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_agreement_item_user_name"),
    )


class PersonPeriod(Base):
    """Inkomen en afspraken van één persoon vanaf een ingangsmaand, tot de volgende periode (ACT-64)."""
    __tablename__ = "person_periods"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id = Column(Integer, ForeignKey("persons.id", ondelete="CASCADE"), nullable=False, index=True)
    start_date = Column(Date, nullable=False)  # altijd de eerste van de maand
    net_amount = Column(Numeric(12, 2), nullable=True)  # leidend; leeg = onbekend
    gross_amount = Column(Numeric(12, 2), nullable=True)  # onderbouwing
    parttime_pct = Column(Numeric(5, 2), nullable=True)  # onderbouwing
    # Deel van het netto inkomen dat buiten de verdeling blijft (bijv. een maandelijkse reservering).
    excluded_amount = Column(Numeric(12, 2), nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, default=clock.now_utc)

    person = relationship("Person")
    amounts = relationship("AgreementAmount", back_populates="period", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("person_id", "start_date", name="uq_person_period_start"),
    )


class AgreementAmount(Base):
    """Het maandbedrag van één post binnen één periode (ACT-64)."""
    __tablename__ = "agreement_amounts"

    id = Column(Integer, primary_key=True)
    period_id = Column(Integer, ForeignKey("person_periods.id", ondelete="CASCADE"), nullable=False, index=True)
    item_id = Column(Integer, ForeignKey("agreement_items.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = Column(Numeric(12, 2), nullable=False, default=0)

    period = relationship("PersonPeriod", back_populates="amounts")
    item = relationship("AgreementItem")

    __table_args__ = (
        UniqueConstraint("period_id", "item_id", name="uq_agreement_amount_period_item"),
    )


class IncomeExtra(Base):
    """Eenmalig bedrag voor één persoon in één maand, positief of negatief (ACT-64)."""
    __tablename__ = "income_extras"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    person_id = Column(Integer, ForeignKey("persons.id", ondelete="CASCADE"), nullable=False, index=True)
    year = Column(Integer, nullable=False)
    month = Column(Integer, nullable=False)
    name = Column(String(100), nullable=False)
    amount = Column(Numeric(12, 2), nullable=False)
    created_at = Column(DateTime, default=clock.now_utc)

    person = relationship("Person")


from app import account_groups  # noqa: E402,F401  (registreert de before_flush-hook voor nieuwe rekeningen)
