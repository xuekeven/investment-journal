"""Add manager announcement and trading calendar cache tables.

Revision ID: a9b8c7d6e5f4
Revises: f7b8c9d0e123
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "a9b8c7d6e5f4"
down_revision = "f7b8c9d0e123"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "manager_announcement_company",
        sa.Column("company_code", sa.String(32), nullable=False),
        sa.Column("company_name", sa.String(200), nullable=False),
        sa.Column("fetched_through", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("company_code"),
    )
    op.create_table(
        "manager_announcement_document",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("company_code", sa.String(32), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["company_code"],
            ["manager_announcement_company.company_code"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "company_code", "url", name="uq_manager_announcement_document_url"
        ),
    )
    op.create_index(
        "ix_manager_announcement_document_company",
        "manager_announcement_document",
        ["company_code"],
    )
    op.create_table(
        "trading_calendar_month",
        sa.Column("month", sa.String(7), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("days", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("month"),
    )


def downgrade() -> None:
    op.drop_table("trading_calendar_month")
    op.drop_index(
        "ix_manager_announcement_document_company",
        table_name="manager_announcement_document",
    )
    op.drop_table("manager_announcement_document")
    op.drop_table("manager_announcement_company")
