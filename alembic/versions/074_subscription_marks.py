"""Opgezegde en verborgen abonnementen per gebruiker (ACT-62).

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
        "subscription_marks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subscription_key", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("cancelled_on", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("user_id", "subscription_key", name="uq_subscription_mark_user_key"),
    )
    op.create_index("ix_subscription_marks_user_id", "subscription_marks", ["user_id"])


def downgrade():
    op.drop_index("ix_subscription_marks_user_id", table_name="subscription_marks")
    op.drop_table("subscription_marks")
