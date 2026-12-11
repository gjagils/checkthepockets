"""Bankreferentie per transactie voor het herkennen van al geïmporteerde boekingen (ACT-61).

Revision ID: 073
Revises: 072
"""
from alembic import op
import sqlalchemy as sa

revision = "073"
down_revision = "072"
branch_labels = None
depends_on = None

INDEX = "ix_transactions_account_bank_reference"


def upgrade():
    op.add_column("transactions", sa.Column("bank_reference", sa.String(64), nullable=True))
    op.create_index(INDEX, "transactions", ["account_id", "bank_reference"])


def downgrade():
    op.drop_index(INDEX, table_name="transactions")
    op.drop_column("transactions", "bank_reference")
