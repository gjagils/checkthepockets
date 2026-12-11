"""Afspraken en inkomstenprognose per persoon (ACT-62).

Revision ID: 074
Revises: 073
"""
from alembic import op
import sqlalchemy as sa

revision = "074"
down_revision = "073"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agreement_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_private", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("user_id", "name", name="uq_agreement_item_user_name"),
    )
    op.create_index("ix_agreement_items_user_id", "agreement_items", ["user_id"])

    op.create_table(
        "person_periods",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("net_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("gross_amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("parttime_pct", sa.Numeric(5, 2), nullable=True),
        sa.Column("excluded_amount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("person_id", "start_date", name="uq_person_period_start"),
    )
    op.create_index("ix_person_periods_user_id", "person_periods", ["user_id"])
    op.create_index("ix_person_periods_person_id", "person_periods", ["person_id"])

    op.create_table(
        "agreement_amounts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("period_id", sa.Integer(), sa.ForeignKey("person_periods.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("agreement_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.UniqueConstraint("period_id", "item_id", name="uq_agreement_amount_period_item"),
    )
    op.create_index("ix_agreement_amounts_period_id", "agreement_amounts", ["period_id"])
    op.create_index("ix_agreement_amounts_item_id", "agreement_amounts", ["item_id"])

    op.create_table(
        "income_extras",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("person_id", sa.Integer(), sa.ForeignKey("persons.id", ondelete="CASCADE"), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_income_extras_user_id", "income_extras", ["user_id"])
    op.create_index("ix_income_extras_person_id", "income_extras", ["person_id"])


def downgrade():
    op.drop_table("income_extras")
    op.drop_table("agreement_amounts")
    op.drop_table("person_periods")
    op.drop_table("agreement_items")
