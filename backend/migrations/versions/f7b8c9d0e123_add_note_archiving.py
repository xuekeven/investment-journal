"""Add archive state to investment notes.

Revision ID: f7b8c9d0e123
Revises: f1a2b3c4d5e6
"""

from alembic import op
import sqlalchemy as sa


revision = "f7b8c9d0e123"
down_revision = "f1a2b3c4d5e6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "investment_note",
        sa.Column("is_archived", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("investment_note", "is_archived")
