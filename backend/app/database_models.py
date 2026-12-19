from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class ProvenanceMixin:
    source_document_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("source_document.id", ondelete="SET NULL")
    )
    source_url: Mapped[str | None] = mapped_column(Text)
    source_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    quality_status: Mapped[str] = mapped_column(
        String(24), nullable=False, server_default=text("'unavailable'")
    )


class SourceDocument(Base, TimestampMixin):
    __tablename__ = "source_document"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    document_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    content_sha256: Mapped[str | None] = mapped_column(String(64))
    raw_storage_path: Mapped[str | None] = mapped_column(Text)
    mime_type: Mapped[str | None] = mapped_column(String(120))
    document_metadata: Mapped[dict[str, Any]] = mapped_column(
        "metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (
        UniqueConstraint("url", "retrieved_at", name="uq_source_document_url_retrieved_at"),
        Index("ix_source_document_published_at", "published_at"),
    )


class IndexFamily(Base, TimestampMixin, ProvenanceMixin):
    __tablename__ = "index_family"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    short_name: Mapped[str] = mapped_column(String(100), nullable=False)
    region: Mapped[str] = mapped_column(String(100), nullable=False)
    currency: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'active'"))

    __table_args__ = (
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_index_family_quality_status",
        ),
    )


class IndexCollectionSetting(Base):
    __tablename__ = "index_collection_setting"

    family_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    on_exchange: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    off_exchange: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    keywords: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))


class IndexDefinition(Base, TimestampMixin, ProvenanceMixin):
    __tablename__ = "index_definition"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    family_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("index_family.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    short_name: Mapped[str] = mapped_column(String(100), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(120))
    region: Mapped[str] = mapped_column(String(100), nullable=False)
    currency: Mapped[str] = mapped_column(String(32), nullable=False)
    index_code: Mapped[str | None] = mapped_column(String(64))
    benchmark_type: Mapped[str] = mapped_column(String(32), nullable=False)
    fx_adjustment: Mapped[str | None] = mapped_column(String(200))
    exact_benchmark: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'active'"))

    __table_args__ = (
        CheckConstraint(
            "benchmark_type IN ('价格指数', '净收益指数', '全收益指数', '自定义业绩基准')",
            name="ck_index_definition_benchmark_type",
        ),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_index_definition_quality_status",
        ),
        Index("ix_index_definition_provider_code", "provider", "index_code"),
        Index("ix_index_definition_family", "family_id"),
    )


class FundProduct(Base, TimestampMixin, ProvenanceMixin):
    __tablename__ = "fund_product"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    canonical_code: Mapped[str] = mapped_column(String(120), nullable=False)
    registration_code: Mapped[str | None] = mapped_column(String(80), unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    fund_company: Mapped[str] = mapped_column(String(200), nullable=False)
    product_structure: Mapped[str] = mapped_column(String(40), nullable=False)
    trading_venue: Mapped[str] = mapped_column(String(20), nullable=False)
    investment_scopes: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    tracking_method: Mapped[str] = mapped_column(String(24), nullable=False)
    exact_benchmark_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("index_definition.id", ondelete="RESTRICT")
    )
    benchmark_description: Mapped[str] = mapped_column(Text, nullable=False)
    feeder_target_product_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("fund_product.id", name="fk_fund_product_feeder_target", ondelete="SET NULL"),
    )
    inception_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'active'"))

    __table_args__ = (
        CheckConstraint(
            "product_structure IN ('ETF', '普通开放式指数基金', 'ETF联接基金', '普通开放式基金', 'LOF')",
            name="ck_fund_product_structure",
        ),
        CheckConstraint(
            "trading_venue IN ('仅场内', '仅场外')",
            name="ck_fund_product_trading_venue",
        ),
        CheckConstraint(
            "tracking_method IN ('被动指数', '指数增强', '主动管理')",
            name="ck_fund_product_tracking_method",
        ),
        CheckConstraint(
            "((product_structure = 'ETF' AND trading_venue = '仅场内') OR "
            "(product_structure <> 'ETF' AND trading_venue = '仅场外'))",
            name="ck_fund_product_structure_venue",
        ),
        Index("ix_fund_product_benchmark", "exact_benchmark_id"),
        Index("ix_fund_product_structure_method", "product_structure", "tracking_method"),
        UniqueConstraint("canonical_code", name="uq_fund_product_canonical_code"),
    )


class FundShareClass(Base, TimestampMixin, ProvenanceMixin):
    __tablename__ = "fund_share_class"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_product.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    share_class: Mapped[str | None] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'人民币'"))
    currency_form: Mapped[str | None] = mapped_column(String(32))
    inception_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'active'"))

    __table_args__ = (
        UniqueConstraint(
            "fund_product_id", "share_class", "currency", "currency_form",
            name="uq_fund_share_class_identity",
        ),
        Index("ix_fund_share_class_product", "fund_product_id"),
    )


class FundBlacklistEntry(Base):
    __tablename__ = "fund_blacklist_entry"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    entry_type: Mapped[str] = mapped_column(String(16), nullable=False)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    manager_name: Mapped[str] = mapped_column(String(200), nullable=False, server_default=text("''"))
    fund_name: Mapped[str] = mapped_column(String(200), nullable=False, server_default=text("''"))
    reason: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("entry_type IN ('company', 'code')", name="ck_fund_blacklist_entry_type"),
        UniqueConstraint("user_id", "entry_type", "value", "manager_name", name="uq_fund_blacklist_entry_identity"),
        Index("ix_fund_blacklist_entry_order", "user_id", "entry_type", "sort_order"),
    )


class UserFundTag(Base, TimestampMixin):
    __tablename__ = "user_fund_tag"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    fund_share_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE"), nullable=False
    )
    tag_type: Mapped[str] = mapped_column(String(24), nullable=False)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 6), nullable=True)
    cost: Mapped[Decimal | None] = mapped_column(Numeric(24, 6), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "tag_type IN ('favorite', 'holding', 'recurring')",
            name="ck_user_fund_tag_type",
        ),
        CheckConstraint("amount IS NULL OR amount >= 0", name="ck_user_fund_tag_amount"),
        CheckConstraint("cost IS NULL OR cost >= 0", name="ck_user_fund_tag_cost"),
        UniqueConstraint(
            "user_id",
            "fund_share_class_id",
            "tag_type",
            name="uq_user_fund_tag_identity",
        ),
        Index("ix_user_fund_tag_user", "user_id"),
        Index("ix_user_fund_tag_share", "fund_share_class_id"),
    )


class LimitNotificationSubscription(Base, TimestampMixin):
    __tablename__ = "limit_notification_subscription"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_value: Mapped[str] = mapped_column(String(64), nullable=False)
    fund_type: Mapped[str] = mapped_column(String(16), nullable=False)
    deviation_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    deviation_threshold: Mapped[Decimal] = mapped_column(Numeric(8, 2), nullable=False, server_default=text("0"))
    deviation_direction: Mapped[str] = mapped_column(String(8), nullable=False, server_default=text("'above'"))
    notify_limit_decrease: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    notify_limit_increase: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    notify_suspended: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    notify_resumed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    notify_first_seen: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    wework_user_id: Mapped[str] = mapped_column(String(256), nullable=False)
    wework_app: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'main'"))
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("scope_type IN ('index', 'tag')", name="ck_limit_notification_scope_type"),
        CheckConstraint("fund_type IN ('on_exchange', 'off_exchange', 'all')", name="ck_limit_notification_fund_type"),
        CheckConstraint("deviation_direction IN ('above', 'below')", name="ck_limit_notification_deviation_direction"),
        UniqueConstraint(
            "user_id", "scope_type", "scope_value",
            name="uq_limit_notification_subscription_scope",
        ),
    )


class LimitNotificationOutbox(Base):
    __tablename__ = "limit_notification_outbox"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    subscription_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("limit_notification_subscription.id", ondelete="CASCADE"),
        nullable=False,
    )
    fund_share_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE"), nullable=False
    )
    event_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    delivery_key: Mapped[str | None] = mapped_column(String(64))
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    fund_code: Mapped[str] = mapped_column(String(32), nullable=False)
    fund_name: Mapped[str] = mapped_column(String(200), nullable=False)
    previous_state: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    current_state: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'sending', 'sent', 'failed')", name="ck_limit_notification_outbox_status"),
        Index("ix_limit_notification_outbox_pending", "status", "detected_at"),
        Index("ix_limit_notification_outbox_delivery", "delivery_key"),
    )


class InvestmentNote(Base, TimestampMixin):
    __tablename__ = "investment_note"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    note_date: Mapped[date] = mapped_column(Date, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False)
    action: Mapped[str | None] = mapped_column(String(24))
    is_pinned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    is_archived: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    source_name: Mapped[str | None] = mapped_column(String(200))
    source_option_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("content_option.id", ondelete="RESTRICT")
    )
    source_url: Mapped[str | None] = mapped_column(Text)
    source_excerpt: Mapped[str | None] = mapped_column(Text)
    own_summary: Mapped[str | None] = mapped_column(Text)
    content_markdown: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("''")
    )
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    index_ids: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    fund_codes: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )

    __table_args__ = (
        CheckConstraint(
            "category IN ('长期', '实时')",
            name="ck_investment_note_category",
        ),
        CheckConstraint(
            "action IS NULL OR action IN ('加仓', '减仓', '清仓', '持有', '观察')",
            name="ck_investment_note_action",
        ),
        Index("ix_investment_note_user_date", "user_id", "note_date"),
    )


class KnowledgeArticle(Base, TimestampMixin):
    __tablename__ = "knowledge_article"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False)
    category_option_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("content_option.id", ondelete="RESTRICT"), nullable=False
    )
    category_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    article_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    content_markdown: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("''")
    )
    tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    sources: Mapped[list[dict[str, str | None]]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb")
    )

    __table_args__ = (
        Index("ix_knowledge_article_user_category", "user_id", "category"),
        Index(
            "ix_knowledge_article_user_order",
            "user_id",
            "category_order",
            "article_order",
        ),
    )


class ContentOption(Base, TimestampMixin):
    __tablename__ = "content_option"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    option_type: Mapped[str] = mapped_column(String(64), nullable=False)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (
        CheckConstraint(
            "option_type IN ('investment_note_source', 'knowledge_category', 'asset_purpose', 'asset_risk', 'asset_region', 'asset_class', 'asset_category')",
            name="ck_content_option_type",
        ),
        UniqueConstraint(
            "user_id", "option_type", "value", name="uq_content_option_identity"
        ),
        Index(
            "ix_content_option_user_type_order",
            "user_id",
            "option_type",
            "sort_order",
        ),
    )


class AssetAccount(Base, TimestampMixin):
    __tablename__ = "asset_account"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    region: Mapped[str] = mapped_column(String(16), nullable=False)
    currency: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'人民币'"))
    asset_category: Mapped[str] = mapped_column(String(64), nullable=False, server_default=text("'基金'"))
    asset_category_option_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("content_option.id", ondelete="RESTRICT"), nullable=False
    )
    target_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_asset_account_user_name"),
        Index("ix_asset_account_user_order", "user_id", "sort_order"),
    )


class AssetPosition(Base, TimestampMixin):
    __tablename__ = "asset_position"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    asset_account_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("asset_account.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(64), nullable=False)
    asset_class_option_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("content_option.id", ondelete="RESTRICT"), nullable=False
    )
    purpose: Mapped[str | None] = mapped_column(String(24), nullable=True)
    purpose_option_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("content_option.id", ondelete="RESTRICT"), nullable=True
    )
    risk_level: Mapped[str | None] = mapped_column(String(16), nullable=True)
    risk_option_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("content_option.id", ondelete="RESTRICT"), nullable=True
    )
    is_investable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))

    __table_args__ = (
        UniqueConstraint("asset_account_id", "name", name="uq_asset_position_account_name"),
        Index("ix_asset_position_account_order", "asset_account_id", "sort_order"),
    )


class AssetSnapshot(Base, TimestampMixin):
    __tablename__ = "asset_snapshot"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot_date: Mapped[date] = mapped_column(Date, nullable=False)
    base_currency: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'人民币'"))
    note: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        UniqueConstraint("user_id", "snapshot_date", name="uq_asset_snapshot_user_date"),
        Index("ix_asset_snapshot_user_date", "user_id", "snapshot_date"),
    )


class AssetSnapshotItem(Base, TimestampMixin):
    __tablename__ = "asset_snapshot_item"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    asset_snapshot_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("asset_snapshot.id", ondelete="CASCADE"), nullable=False
    )
    asset_position_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("asset_position.id", ondelete="RESTRICT"), nullable=False
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False, server_default=text("1"))
    amount_cny: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    expected_annual_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    position_name: Mapped[str] = mapped_column(String(160), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(64), nullable=False)
    asset_class_option_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purpose: Mapped[str | None] = mapped_column(String(24))
    purpose_option_id: Mapped[int | None] = mapped_column(BigInteger)
    risk_level: Mapped[str | None] = mapped_column(String(16))
    risk_option_id: Mapped[int | None] = mapped_column(BigInteger)
    is_investable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    position_sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    account_name: Mapped[str] = mapped_column(String(120), nullable=False)
    account_region: Mapped[str] = mapped_column(String(16), nullable=False)
    account_currency: Mapped[str] = mapped_column(String(16), nullable=False)
    account_asset_category: Mapped[str] = mapped_column(String(64), nullable=False)
    account_asset_category_option_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    account_target_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    account_sort_order: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint("fx_rate > 0", name="ck_asset_snapshot_item_fx_positive"),
        UniqueConstraint(
            "asset_snapshot_id", "asset_position_id", name="uq_asset_snapshot_position"
        ),
        Index("ix_asset_snapshot_item_snapshot", "asset_snapshot_id"),
    )


class AssetSnapshotTarget(Base, TimestampMixin):
    __tablename__ = "asset_snapshot_target"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    asset_snapshot_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("asset_snapshot.id", ondelete="CASCADE"), nullable=False
    )
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    target_percent: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    warning_threshold: Mapped[Decimal] = mapped_column(
        Numeric(8, 4), nullable=False, server_default=text("5")
    )

    __table_args__ = (
        CheckConstraint("risk_level IN ('低', '中', '高')", name="ck_asset_snapshot_target_risk"),
        CheckConstraint(
            "target_percent >= 0 AND target_percent <= 100",
            name="ck_asset_snapshot_target_percent",
        ),
        CheckConstraint("warning_threshold >= 0", name="ck_asset_snapshot_target_threshold"),
        UniqueConstraint(
            "asset_snapshot_id", "risk_level", name="uq_asset_snapshot_target_risk"
        ),
        Index("ix_asset_snapshot_target_snapshot", "asset_snapshot_id"),
    )


class AssetAllocationTarget(Base, TimestampMixin):
    __tablename__ = "asset_allocation_target"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    target_percent: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False)
    warning_threshold: Mapped[Decimal] = mapped_column(
        Numeric(8, 4), nullable=False, server_default=text("5")
    )

    __table_args__ = (
        CheckConstraint("risk_level IN ('低', '中', '高')", name="ck_asset_target_risk"),
        CheckConstraint(
            "target_percent >= 0 AND target_percent <= 100",
            name="ck_asset_target_percent",
        ),
        CheckConstraint("warning_threshold >= 0", name="ck_asset_target_threshold"),
        UniqueConstraint("user_id", "risk_level", name="uq_asset_target_user_risk"),
    )


class FundListing(Base, TimestampMixin, ProvenanceMixin):
    __tablename__ = "fund_listing"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_share_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE"), nullable=False
    )
    exchange: Mapped[str] = mapped_column(String(16), nullable=False)
    ticker: Mapped[str] = mapped_column(String(32), nullable=False)
    listing_name: Mapped[str | None] = mapped_column(String(100))
    listing_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(24), nullable=False, server_default=text("'listed'"))

    __table_args__ = (
        CheckConstraint("exchange IN ('上交所', '深交所')", name="ck_fund_listing_exchange"),
        UniqueConstraint("exchange", "ticker", name="uq_fund_listing_exchange_ticker"),
        UniqueConstraint("fund_share_class_id", name="uq_fund_listing_share_class"),
    )


class FeeHistory(Base, ProvenanceMixin):
    __tablename__ = "fee_history"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_share_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE"), nullable=False
    )
    fee_type: Mapped[str] = mapped_column(String(32), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(14, 8), nullable=False)
    rate_unit: Mapped[str] = mapped_column(String(16), nullable=False, server_default=text("'percent'"))
    tier_description: Mapped[str | None] = mapped_column(Text)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "fee_type IN ('management', 'custody', 'sales_service', "
            "'comprehensive_operating', 'subscription', 'redemption', 'other')",
            name="ck_fee_history_type",
        ),
        CheckConstraint("rate >= 0", name="ck_fee_history_rate_nonnegative"),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_fee_history_quality_status",
        ),
        Index("ix_fee_history_share_type_effective", "fund_share_class_id", "fee_type", "effective_from"),
    )


class NavDaily(Base, ProvenanceMixin):
    __tablename__ = "nav_daily"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_share_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE"), nullable=False
    )
    nav_date: Mapped[date] = mapped_column(Date, nullable=False)
    unit_nav: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    accumulated_nav: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))

    __table_args__ = (
        CheckConstraint("unit_nav > 0", name="ck_nav_daily_unit_nav_positive"),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_nav_daily_quality_status",
        ),
        UniqueConstraint("fund_share_class_id", "nav_date", name="uq_nav_daily_share_date"),
        Index("ix_nav_daily_date", "nav_date"),
    )


class MarketQuote(Base, ProvenanceMixin):
    __tablename__ = "market_quote"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_listing_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_listing.id", ondelete="CASCADE"), nullable=False
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    open_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    high_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    low_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    close_price: Mapped[Decimal] = mapped_column(Numeric(20, 8), nullable=False)
    volume: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    turnover_amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    iopv: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))

    __table_args__ = (
        CheckConstraint("close_price >= 0", name="ck_market_quote_close_nonnegative"),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_market_quote_quality_status",
        ),
        UniqueConstraint("fund_listing_id", "trade_date", name="uq_market_quote_listing_date"),
        Index("ix_market_quote_trade_date", "trade_date"),
    )


class BenchmarkDaily(Base, ProvenanceMixin):
    __tablename__ = "benchmark_daily"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    index_definition_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("index_definition.id", ondelete="CASCADE"), nullable=False
    )
    value_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(24, 8), nullable=False)

    __table_args__ = (
        CheckConstraint("value > 0", name="ck_benchmark_daily_value_positive"),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_benchmark_daily_quality_status",
        ),
        UniqueConstraint("index_definition_id", "value_date", name="uq_benchmark_daily_index_date"),
        Index("ix_benchmark_daily_value_date", "value_date"),
    )


class FundScale(Base, ProvenanceMixin):
    __tablename__ = "fund_scale"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_product_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("fund_product.id", ondelete="CASCADE")
    )
    fund_share_class_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE")
    )
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(24, 4), nullable=False)
    currency: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'人民币'"))
    amount_cny: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))

    __table_args__ = (
        CheckConstraint(
            "((fund_product_id IS NOT NULL)::int + (fund_share_class_id IS NOT NULL)::int) = 1",
            name="ck_fund_scale_single_owner",
        ),
        CheckConstraint("amount >= 0", name="ck_fund_scale_amount_nonnegative"),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_fund_scale_quality_status",
        ),
        Index("ix_fund_scale_product_date", "fund_product_id", "report_date"),
        Index("ix_fund_scale_share_date", "fund_share_class_id", "report_date"),
    )


class SalesLimitHistory(Base, ProvenanceMixin):
    __tablename__ = "sales_limit_history"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_share_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(120), nullable=False)
    investor_type: Mapped[str] = mapped_column(String(64), nullable=False)
    business_type: Mapped[str] = mapped_column(String(64), nullable=False)
    limit_amount: Mapped[Decimal | None] = mapped_column(Numeric(24, 4))
    currency: Mapped[str] = mapped_column(String(32), nullable=False, server_default=text("'人民币'"))
    limit_status: Mapped[str] = mapped_column(String(24), nullable=False)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("limit_amount IS NULL OR limit_amount >= 0", name="ck_sales_limit_amount_nonnegative"),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_sales_limit_quality_status",
        ),
        Index(
            "ix_sales_limit_share_effective", "fund_share_class_id", "effective_from", "effective_to"
        ),
    )


class CalculatedMetric(Base, ProvenanceMixin):
    __tablename__ = "calculated_metric"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    fund_share_class_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("fund_share_class.id", ondelete="CASCADE"), nullable=False
    )
    index_definition_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("index_definition.id", ondelete="SET NULL")
    )
    metric_code: Mapped[str] = mapped_column(String(64), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(24, 10))
    value_unit: Mapped[str] = mapped_column(String(24), nullable=False)
    calculation_version: Mapped[str] = mapped_column(String(64), nullable=False)
    calculation_inputs: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (
        CheckConstraint("period_start <= period_end", name="ck_calculated_metric_period"),
        CheckConstraint(
            "quality_status IN ('verified', 'delayed', 'sample', 'unavailable', 'estimated')",
            name="ck_calculated_metric_quality_status",
        ),
        UniqueConstraint(
            "fund_share_class_id", "metric_code", "period_start", "period_end", "calculation_version",
            name="uq_calculated_metric_identity",
        ),
        Index("ix_calculated_metric_share_code_end", "fund_share_class_id", "metric_code", "period_end"),
    )


class ManagerAnnouncementCompany(Base, TimestampMixin):
    __tablename__ = "manager_announcement_company"

    company_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    company_name: Mapped[str] = mapped_column(String(200), nullable=False)
    fetched_through: Mapped[date | None] = mapped_column(Date)


class ManagerAnnouncementDocument(Base, TimestampMixin):
    __tablename__ = "manager_announcement_document"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_code: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("manager_announcement_company.company_code", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    report_date: Mapped[date | None] = mapped_column(Date)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "company_code", "url", name="uq_manager_announcement_document_url"
        ),
        Index("ix_manager_announcement_document_company", "company_code"),
    )


class TradingCalendarMonth(Base):
    __tablename__ = "trading_calendar_month"

    month: Mapped[str] = mapped_column(String(7), primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    days: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
