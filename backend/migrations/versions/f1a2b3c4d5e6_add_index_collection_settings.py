"""Add editable index collection settings.

Revision ID: f1a2b3c4d5e6
Revises: a6b7c8d9e012
"""

from alembic import op
import sqlalchemy as sa


revision = "f1a2b3c4d5e6"
down_revision = "a6b7c8d9e012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "index_collection_setting",
        sa.Column("family_id", sa.String(64), primary_key=True),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("on_exchange", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("off_exchange", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("keywords", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_table("index_collection_setting")
