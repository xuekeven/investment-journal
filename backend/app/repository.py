from abc import ABC, abstractmethod
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from typing import Any

from sqlalchemy import Select, String, and_, case, cast, delete, func, literal, or_, select, union_all, update
from sqlalchemy.orm import Session, aliased

from app.config import get_settings
from app.data.sample import FUND_ROWS, INDEX_ROWS
from app.database import get_session_factory
from app.database_models import (
    AssetAccount,
    AssetPosition,
    AssetSnapshotItem,
    CalculatedMetric,
    ContentOption,
    FeeHistory,
    FundListing,
    FundProduct,
    FundScale,
    FundShareClass,
    IndexDefinition,
    IndexFamily,
    InvestmentNote,
    KnowledgeArticle,
    MarketQuote,
    NavDaily,
    SalesLimitHistory,
    SourceDocument,
    UserFundTag,
)
from app.models import (
    ContentOptionItem,
    ContentOptionType,
    DataStatus,
    DataFreshness,
    DeviationPoint,
    FundComparisonRow,
    FundTagState,
    FundTagType,
    IndexSummary,
    InvestmentNoteCreate,
    InvestmentNoteItem,
    InvestmentNoteUpdate,
    KnowledgeArticleCreate,
    KnowledgeArticleItem,
    KnowledgeReorderRequest,
    KnowledgeArticleUpdate,
    MetricValue,
    NavPoint,
)


RETURN_PERIOD_LABELS = {
    "return_1m": "1月",
    "return_3m": "3月",
    "return_6m": "6月",
    "return_ytd": "今年来",
    "return_1y": "1年",
}
DAILY_DEVIATION_METRIC_CODE = "estimated_deviation"
DAILY_DEVIATION_CALCULATION_VERSION = "close-prior-official-nav-v2"
SINGLE_USER_ID = "default"
FUND_TAG_ORDER = {
    FundTagType.FAVORITE: 0,
    FundTagType.HOLDING: 1,
    FundTagType.RECURRING: 2,
}
DEFAULT_CONTENT_OPTIONS: dict[ContentOptionType, tuple[str, ...]] = {
    ContentOptionType.INVESTMENT_NOTE_SOURCE: (
        "自我总结",
        "教主-群聊",
        "教主-微博",
        "猫笔刀-日报",
        "仓鼠投资-微博",
    ),
    ContentOptionType.KNOWLEDGE_CATEGORY: (
        "资产配置",
        "利率",
        "债券",
        "黄金",
        "红利策略",
        "交易工具",
    ),
    ContentOptionType.ASSET_PURPOSE: ("短期日用", "中期稳健", "长期投资"),
    ContentOptionType.ASSET_RISK: ("低", "中", "高"),
    ContentOptionType.ASSET_REGION: ("境内", "境外"),
    ContentOptionType.ASSET_CATEGORY: ("股票", "基金", "货币", "债券", "存款", "信用"),
    ContentOptionType.ASSET_CLASS: (
        "货币基金", "黄金与红利", "股票基金", "债券基金", "基金组合", "存款",
        "公积金", "应收款", "负债", "股票", "债券与现金", "现金", "其他",
    ),
}


def _normalize_content_options(values: list[str]) -> list[str]:
    normalized = list(dict.fromkeys(value.strip() for value in values if value.strip()))
    if not normalized:
        raise ValueError("At least one option is required")
    if any(len(value) > 200 for value in normalized):
        raise ValueError("Option values must not exceed 200 characters")
    return normalized


def _content_option(
    session: Session,
    option_type: ContentOptionType,
    option_id: int | None,
    value: str | None,
) -> ContentOption | None:
    statement = select(ContentOption).where(
        ContentOption.user_id == SINGLE_USER_ID,
        ContentOption.option_type == option_type.value,
    )
    if option_id is not None:
        statement = statement.where(ContentOption.id == option_id)
    elif value and value.strip():
        statement = statement.where(ContentOption.value == value.strip())
    else:
        return None
    row = session.scalar(statement)
    if row is None:
        raise ValueError("选项不存在或不属于当前类型")
    return row


def _normalized_note_values(
    payload: InvestmentNoteCreate | InvestmentNoteUpdate,
) -> dict[str, Any]:
    values = payload.model_dump()
    values["title"] = payload.title.strip()
    values["category"] = payload.category.value
    values["action"] = payload.action.value if payload.action else None
    for field in (
        "source_name",
        "source_url",
        "source_excerpt",
        "own_summary",
    ):
        value = values[field]
        values[field] = value.strip() if value and value.strip() else None
    values["content_markdown"] = payload.content_markdown.strip()
    for field in ("tags", "index_ids", "fund_codes"):
        values[field] = list(
            dict.fromkeys(value.strip() for value in values[field] if value.strip())
        )
    return values


def _normalized_note_update_values(payload: InvestmentNoteUpdate) -> dict[str, Any]:
    values = _normalized_note_values(payload)
    if "is_archived" not in payload.model_fields_set:
        values.pop("is_archived", None)
    return values


def _note_item(note: InvestmentNote) -> InvestmentNoteItem:
    return InvestmentNoteItem(
        id=note.id,
        note_date=note.note_date,
        title=note.title,
        category=note.category,
        action=note.action,
        is_pinned=note.is_pinned,
        is_archived=note.is_archived,
        source_name=note.source_name,
        source_option_id=note.source_option_id,
        source_url=note.source_url,
        source_excerpt=note.source_excerpt,
        own_summary=note.own_summary,
        content_markdown=note.content_markdown,
        tags=list(note.tags or []),
        index_ids=list(note.index_ids or []),
        fund_codes=list(note.fund_codes or []),
        created_at=note.created_at,
        updated_at=note.updated_at,
    )


def _normalized_knowledge_values(
    payload: KnowledgeArticleCreate | KnowledgeArticleUpdate,
) -> dict[str, Any]:
    values = payload.model_dump()
    for field in ("title", "category", "content_markdown"):
        values[field] = values[field].strip()
    values["tags"] = list(
        dict.fromkeys(value.strip() for value in payload.tags if value.strip())
    )
    values["sources"] = [
        {"name": source.name.strip(), "url": source.url.strip() if source.url else None}
        for source in payload.sources
    ]
    return values


def _knowledge_reorder_values(
    payload: KnowledgeReorderRequest,
    existing_ids: set[int],
) -> dict[int, tuple[str, int, int]]:
    values: dict[int, tuple[str, int, int]] = {}
    seen_categories: set[str] = set()
    for category_order, group in enumerate(payload.categories):
        category = group.category.strip()
        if category in seen_categories:
            raise ValueError(f"Duplicate knowledge category: {category}")
        seen_categories.add(category)
        for article_order, article_id in enumerate(group.article_ids):
            if article_id in values:
                raise ValueError(f"Duplicate knowledge article: {article_id}")
            values[article_id] = (category, category_order, article_order)
    if set(values) != existing_ids:
        raise ValueError("Knowledge reorder payload must contain every article exactly once")
    return values


def _knowledge_item(article: KnowledgeArticle) -> KnowledgeArticleItem:
    return KnowledgeArticleItem(
        id=article.id,
        title=article.title,
        category=article.category,
        category_option_id=article.category_option_id,
        content_markdown=article.content_markdown,
        tags=list(article.tags or []),
        sources=list(article.sources or []),
        category_order=article.category_order,
        article_order=article.article_order,
        created_at=article.created_at,
        updated_at=article.updated_at,
    )


def calculate_operating_rate(
    management_fee: float | None,
    custody_fee: float | None,
    sales_service_fee: float | None = None,
    comprehensive_operating_fee: float | None = None,
) -> float | None:
    if comprehensive_operating_fee is not None:
        return comprehensive_operating_fee
    if management_fee is None or custody_fee is None:
        return None
    return management_fee + custody_fee + (sales_service_fee or 0)


def calculate_estimated_deviation(
    close_price: float | None,
    close_date: date | None,
    nav: float | None,
    nav_date: date | None,
    *,
    allow_lagged_nav: bool = False,
) -> float | None:
    lag_days = (close_date - nav_date).days if close_date is not None and nav_date is not None else None
    lagged_nav_is_usable = (
        allow_lagged_nav
        and lag_days is not None
        and 1 <= lag_days <= 7
    )
    if (
        close_price is None
        or nav in (None, 0)
        or close_date is None
        or nav_date is None
        or (not lagged_nav_is_usable if allow_lagged_nav else close_date != nav_date)
    ):
        return None
    return round((close_price / nav - 1) * 100, 4)


class FundRepository(ABC):
    @abstractmethod
    def list_indices(self) -> list[IndexSummary]: ...

    @abstractmethod
    def get_index(self, index_id: str) -> IndexSummary | None: ...

    @abstractmethod
    def get_last_synced_at(
        self,
        index_id: str,
        venue: str | None = None,
        exchanges: tuple[str, ...] = (),
    ) -> datetime | None: ...

    @abstractmethod
    def get_data_freshness(
        self,
        index_id: str,
        venue: str | None = None,
        exchanges: tuple[str, ...] = (),
    ) -> DataFreshness: ...

    @abstractmethod
    def list_funds(
        self, index_id: str | None = None, venue: str | None = None
    ) -> list[FundComparisonRow]: ...

    @abstractmethod
    def list_tagged_funds(self, tag: FundTagType) -> list[FundComparisonRow]: ...

    @abstractmethod
    def get_fund(self, code: str) -> FundComparisonRow | None: ...

    @abstractmethod
    def get_funds(self, codes: list[str]) -> list[FundComparisonRow]: ...

    @abstractmethod
    def set_fund_tags(
        self,
        code: str,
        tags: list[FundTagType],
        holding_amount: float | None = None,
        recurring_amount: float | None = None,
        holding_cost: float | None = None,
    ) -> FundTagState | None: ...

    @abstractmethod
    def list_content_options(self, option_type: ContentOptionType) -> list[str]: ...

    @abstractmethod
    def list_content_option_items(self, option_type: ContentOptionType) -> list[ContentOptionItem]: ...

    @abstractmethod
    def set_content_options(
        self, option_type: ContentOptionType, values: list[str]
    ) -> list[str]: ...

    @abstractmethod
    def set_content_option_items(
        self, option_type: ContentOptionType, items: list[ContentOptionItem]
    ) -> list[ContentOptionItem]: ...

    @abstractmethod
    def list_notes(
        self,
        query: str | None = None,
        category: str | None = None,
        year: int | None = None,
    ) -> list[InvestmentNoteItem]: ...

    @abstractmethod
    def create_note(self, payload: InvestmentNoteCreate) -> InvestmentNoteItem: ...

    @abstractmethod
    def update_note(
        self, note_id: int, payload: InvestmentNoteUpdate
    ) -> InvestmentNoteItem | None: ...

    @abstractmethod
    def delete_note(self, note_id: int) -> bool: ...

    @abstractmethod
    def list_knowledge_articles(
        self,
        query: str | None = None,
        category: str | None = None,
    ) -> list[KnowledgeArticleItem]: ...

    @abstractmethod
    def create_knowledge_article(
        self, payload: KnowledgeArticleCreate
    ) -> KnowledgeArticleItem: ...

    @abstractmethod
    def update_knowledge_article(
        self, article_id: int, payload: KnowledgeArticleUpdate
    ) -> KnowledgeArticleItem | None: ...

    @abstractmethod
    def delete_knowledge_article(self, article_id: int) -> bool: ...

    @abstractmethod
    def reorder_knowledge_articles(
        self, payload: KnowledgeReorderRequest
    ) -> list[KnowledgeArticleItem]: ...

    @abstractmethod
    def get_nav(
        self,
        code: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 1000,
    ) -> list[NavPoint]: ...

    @abstractmethod
    def get_deviation_history(
        self, code: str, start_date: date, end_date: date
    ) -> list[DeviationPoint]: ...

    @abstractmethod
    def is_ready(self) -> bool: ...


class SampleFundRepository(FundRepository):
    def __init__(self) -> None:
        self._funds = [FundComparisonRow.model_validate(row) for row in FUND_ROWS]
        counts: dict[str, int] = {}
        for fund in self._funds:
            counts[fund.index_id] = counts.get(fund.index_id, 0) + 1
        self._indices = [
            IndexSummary.model_validate({**row, "fund_count": counts.get(row["id"], 0)})
            for row in INDEX_ROWS
        ]
        now = datetime.now(UTC)
        self._notes = [
            InvestmentNoteItem(
                id=1,
                note_date=date(2026, 7, 21),
                title="加减仓",
                category="长期",
                action="加仓",
                source_name="tombkeeper（群）",
                source_excerpt="- 加仓要慢：分批低吸，确认方向\n- 清仓要快：确认结束，立即执行",
                own_summary=(
                    "QDII 基金限购且非实时交易，除非确认行情结束，"
                    "否则不要轻易卖出；场内品种更适合即时调整。"
                ),
                content_markdown="记录市场判断，也记录判断成立的条件和失效信号。",
                tags=["加减仓", "QDII"],
                index_ids=["sp-500", "nasdaq-100"],
                fund_codes=[],
                created_at=now,
                updated_at=now,
            )
        ]
        self._next_note_id = 2
        self._knowledge_articles: list[KnowledgeArticleItem] = []
        self._next_knowledge_article_id = 1
        self._content_options = {
            option_type: list(values)
            for option_type, values in DEFAULT_CONTENT_OPTIONS.items()
        }
        self._content_option_ids = {
            option_type: list(range(index * 1000 + 1, index * 1000 + len(values) + 1))
            for index, (option_type, values) in enumerate(DEFAULT_CONTENT_OPTIONS.items())
        }
        self._next_content_option_id = 100_000

    def list_indices(self) -> list[IndexSummary]:
        return self._indices

    def get_index(self, index_id: str) -> IndexSummary | None:
        return next((item for item in self._indices if item.id == index_id), None)

    def get_last_synced_at(
        self,
        index_id: str,
        venue: str | None = None,
        exchanges: tuple[str, ...] = (),
    ) -> datetime | None:
        return None

    def get_data_freshness(
        self,
        index_id: str,
        venue: str | None = None,
        exchanges: tuple[str, ...] = (),
    ) -> DataFreshness:
        return DataFreshness()

    def list_funds(
        self, index_id: str | None = None, venue: str | None = None
    ) -> list[FundComparisonRow]:
        return [
            fund for fund in self._funds
            if (index_id is None or fund.index_id == index_id)
            and (venue is None or fund.trading_venue.value == venue)
        ]

    def list_tagged_funds(self, tag: FundTagType) -> list[FundComparisonRow]:
        return [fund for fund in self._funds if tag in fund.tags]

    def get_fund(self, code: str) -> FundComparisonRow | None:
        return next((item for item in self._funds if item.code == code), None)

    def get_funds(self, codes: list[str]) -> list[FundComparisonRow]:
        funds_by_code = {fund.code: fund for fund in self._funds}
        return [funds_by_code[code] for code in codes if code in funds_by_code]

    def set_fund_tags(
        self,
        code: str,
        tags: list[FundTagType],
        holding_amount: float | None = None,
        recurring_amount: float | None = None,
        holding_cost: float | None = None,
    ) -> FundTagState | None:
        normalized = sorted(set(tags), key=FUND_TAG_ORDER.__getitem__)
        state = FundTagState(
            tags=normalized,
            holding_amount=(
                holding_amount if FundTagType.HOLDING in normalized else None
            ),
            holding_cost=(
                holding_cost if FundTagType.HOLDING in normalized else None
            ),
            recurring_amount=(
                recurring_amount if FundTagType.RECURRING in normalized else None
            ),
        )
        for index, fund in enumerate(self._funds):
            if fund.code != code:
                continue
            self._funds[index] = fund.model_copy(update=state.model_dump())
            return state
        return None

    def list_content_options(self, option_type: ContentOptionType) -> list[str]:
        return list(self._content_options[option_type])

    def list_content_option_items(self, option_type: ContentOptionType) -> list[ContentOptionItem]:
        return [
            ContentOptionItem(id=option_id, value=value)
            for option_id, value in zip(
                self._content_option_ids[option_type], self._content_options[option_type]
            )
        ]

    def set_content_options(
        self, option_type: ContentOptionType, values: list[str]
    ) -> list[str]:
        normalized = _normalize_content_options(values)
        existing_by_value = {
            value: option_id
            for option_id, value in zip(
                self._content_option_ids[option_type], self._content_options[option_type]
            )
        }
        saved = self.set_content_option_items(
            option_type,
            [
                ContentOptionItem(id=existing_by_value.get(value), value=value)
                for value in normalized
            ],
        )
        return [item.value for item in saved]

    def set_content_option_items(
        self, option_type: ContentOptionType, items: list[ContentOptionItem]
    ) -> list[ContentOptionItem]:
        normalized = _normalize_content_options([item.value for item in items])
        if len(normalized) != len(items):
            raise ValueError("选项不能为空或重复")
        old_pairs = dict(
            zip(self._content_option_ids[option_type], self._content_options[option_type])
        )
        existing_ids = set(self._content_option_ids[option_type])
        ids: list[int] = []
        for item in items:
            if item.value.strip() not in normalized:
                continue
            if item.id is not None and item.id in existing_ids:
                ids.append(item.id)
            else:
                ids.append(self._next_content_option_id)
                self._next_content_option_id += 1
        renamed = {
            option_id: value
            for option_id, value in zip(ids, normalized)
            if old_pairs.get(option_id) not in (None, value)
        }
        if option_type == ContentOptionType.INVESTMENT_NOTE_SOURCE and renamed:
            self._notes = [
                note.model_copy(update={"source_name": renamed[note.source_option_id]})
                if note.source_option_id in renamed
                else note
                for note in self._notes
            ]
        elif option_type == ContentOptionType.KNOWLEDGE_CATEGORY and renamed:
            self._knowledge_articles = [
                article.model_copy(update={"category": renamed[article.category_option_id]})
                if article.category_option_id in renamed
                else article
                for article in self._knowledge_articles
            ]
        self._content_options[option_type] = normalized
        self._content_option_ids[option_type] = ids
        return self.list_content_option_items(option_type)

    def list_notes(
        self,
        query: str | None = None,
        category: str | None = None,
        year: int | None = None,
    ) -> list[InvestmentNoteItem]:
        normalized_query = query.strip().casefold() if query else None
        notes = [
            note
            for note in self._notes
            if (category is None or note.category.value == category)
            and (year is None or note.note_date.year == year)
            and (
                normalized_query is None
                or normalized_query
                in " ".join(
                    filter(
                        None,
                        (
                            note.title,
                            note.source_name,
                            note.source_excerpt,
                            note.own_summary,
                            note.content_markdown,
                            " ".join(note.tags),
                        ),
                    )
                ).casefold()
            )
        ]
        return sorted(
            notes,
            key=lambda note: (note.is_pinned, note.note_date, note.id),
            reverse=True,
        )

    def create_note(self, payload: InvestmentNoteCreate) -> InvestmentNoteItem:
        now = datetime.now(UTC)
        values = _normalized_note_values(payload)
        if payload.source_option_id is not None:
            try:
                source_index = self._content_option_ids[ContentOptionType.INVESTMENT_NOTE_SOURCE].index(payload.source_option_id)
            except ValueError as exc:
                raise ValueError("选项不存在或不属于当前类型") from exc
            values["source_name"] = self._content_options[ContentOptionType.INVESTMENT_NOTE_SOURCE][source_index]
        note = InvestmentNoteItem(
            id=self._next_note_id,
            **values,
            created_at=now,
            updated_at=now,
        )
        self._next_note_id += 1
        self._notes.append(note)
        return note

    def update_note(
        self, note_id: int, payload: InvestmentNoteUpdate
    ) -> InvestmentNoteItem | None:
        for index, note in enumerate(self._notes):
            if note.id != note_id:
                continue
            updated = InvestmentNoteItem.model_validate(
                {
                    **note.model_dump(),
                    **_normalized_note_update_values(payload),
                    "updated_at": datetime.now(UTC),
                }
            )
            self._notes[index] = updated
            return updated
        return None

    def delete_note(self, note_id: int) -> bool:
        original_count = len(self._notes)
        self._notes = [note for note in self._notes if note.id != note_id]
        return len(self._notes) != original_count

    def list_knowledge_articles(
        self,
        query: str | None = None,
        category: str | None = None,
    ) -> list[KnowledgeArticleItem]:
        normalized_query = query.strip().casefold() if query else None
        articles = [
            article
            for article in self._knowledge_articles
            if (category is None or article.category == category)
            and (
                normalized_query is None
                or normalized_query
                in " ".join(
                    (
                        article.title,
                        article.category,
                        article.content_markdown,
                        " ".join(article.tags),
                        " ".join(
                            value
                            for source in article.sources
                            for value in (source.name, source.url or "")
                        ),
                    )
                ).casefold()
            )
        ]
        return sorted(
            articles,
            key=lambda article: (
                article.category_order,
                article.article_order,
                article.id,
            ),
        )

    def create_knowledge_article(
        self, payload: KnowledgeArticleCreate
    ) -> KnowledgeArticleItem:
        category = payload.category.strip()
        if payload.category_option_id is not None:
            try:
                category_index = self._content_option_ids[ContentOptionType.KNOWLEDGE_CATEGORY].index(payload.category_option_id)
            except ValueError as exc:
                raise ValueError("选项不存在或不属于当前类型") from exc
            category = self._content_options[ContentOptionType.KNOWLEDGE_CATEGORY][category_index]
        category_orders = [
            article.category_order
            for article in self._knowledge_articles
            if article.category == category
        ]
        category_order = (
            min(category_orders)
            if category_orders
            else max(
                (article.category_order for article in self._knowledge_articles),
                default=-1,
            ) + 1
        )
        article_order = max(
            (
                article.article_order for article in self._knowledge_articles
                if article.category == category
            ),
            default=-1,
        ) + 1
        now = datetime.now(UTC)
        values = _normalized_knowledge_values(payload)
        values["category"] = category
        article = KnowledgeArticleItem(
            id=self._next_knowledge_article_id,
            **values,
            category_order=category_order,
            article_order=article_order,
            created_at=now,
            updated_at=now,
        )
        self._next_knowledge_article_id += 1
        self._knowledge_articles.append(article)
        return article

    def update_knowledge_article(
        self, article_id: int, payload: KnowledgeArticleUpdate
    ) -> KnowledgeArticleItem | None:
        for index, article in enumerate(self._knowledge_articles):
            if article.id != article_id:
                continue
            values = _normalized_knowledge_values(payload)
            if payload.category_option_id is not None:
                try:
                    category_index = self._content_option_ids[ContentOptionType.KNOWLEDGE_CATEGORY].index(
                        payload.category_option_id
                    )
                except ValueError as exc:
                    raise ValueError("选项不存在或不属于当前类型") from exc
                values["category"] = self._content_options[
                    ContentOptionType.KNOWLEDGE_CATEGORY
                ][category_index]
            if values["category"] != article.category:
                category_matches = [
                    item for item in self._knowledge_articles
                    if item.category == values["category"]
                ]
                values["category_order"] = min(
                    (item.category_order for item in category_matches),
                    default=max(
                        (item.category_order for item in self._knowledge_articles),
                        default=-1,
                    ) + 1,
                )
                values["article_order"] = max(
                    (item.article_order for item in category_matches), default=-1
                ) + 1
            updated = KnowledgeArticleItem.model_validate(
                {
                    **article.model_dump(),
                    **values,
                    "updated_at": datetime.now(UTC),
                }
            )
            self._knowledge_articles[index] = updated
            return updated
        return None

    def delete_knowledge_article(self, article_id: int) -> bool:
        original_count = len(self._knowledge_articles)
        self._knowledge_articles = [
            article for article in self._knowledge_articles if article.id != article_id
        ]
        return len(self._knowledge_articles) != original_count

    def reorder_knowledge_articles(
        self, payload: KnowledgeReorderRequest
    ) -> list[KnowledgeArticleItem]:
        values = _knowledge_reorder_values(
            payload, {article.id for article in self._knowledge_articles}
        )
        now = datetime.now(UTC)
        self._knowledge_articles = [
            article.model_copy(
                update={
                    "category": values[article.id][0],
                    "category_order": values[article.id][1],
                    "article_order": values[article.id][2],
                    "updated_at": now,
                }
            )
            for article in self._knowledge_articles
        ]
        return self.list_knowledge_articles()

    def get_nav(
        self,
        code: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 1000,
    ) -> list[NavPoint]:
        fund = self.get_fund(code)
        if fund is None or fund.nav is None or fund.nav_date is None:
            return []

        daily_step = {
            "csi-500": 0.0018,
            "sp-500": 0.0011,
            "nasdaq-100": 0.0015,
        }.get(fund.index_id, 0.001)
        dates: list[date] = []
        cursor = fund.nav_date
        while len(dates) < 30:
            if cursor.weekday() < 5:
                dates.append(cursor)
            cursor -= timedelta(days=1)

        points = [
            NavPoint(
                date=point_date,
                value=round(fund.nav / ((1 + daily_step) ** (29 - position)), 4),
                accumulated_value=round(
                    fund.nav / ((1 + daily_step) ** (29 - position)), 4
                ),
                status="sample",
            )
            for position, point_date in enumerate(reversed(dates))
        ]
        return [
            point
            for point in points
            if (start_date is None or point.date >= start_date)
            and (end_date is None or point.date <= end_date)
        ][-limit:]

    def get_deviation_history(
        self, code: str, start_date: date, end_date: date
    ) -> list[DeviationPoint]:
        fund = self.get_fund(code)
        if (
            fund is None or fund.estimated_deviation is None
            or fund.close_date is None or fund.nav_date is None
            or fund.close_price is None or fund.nav is None
            or not start_date <= fund.close_date <= end_date
        ):
            return []
        return [DeviationPoint(
            date=fund.close_date,
            value=fund.estimated_deviation,
            nav_date=fund.nav_date,
            close_price=fund.close_price,
            unit_nav=fund.nav,
        )]

    def is_ready(self) -> bool:
        return True


class PostgresFundRepository(FundRepository):
    def __init__(self, session_factory=None) -> None:
        self._session_factory = session_factory or get_session_factory()

    def list_indices(self) -> list[IndexSummary]:
        with self._session_factory() as session:
            count_subquery = (
                select(
                    IndexDefinition.family_id.label("family_id"),
                    func.count(FundShareClass.id).label("fund_count"),
                )
                .join(FundProduct, FundProduct.exact_benchmark_id == IndexDefinition.id)
                .join(FundShareClass, FundShareClass.fund_product_id == FundProduct.id)
                .where(FundProduct.status == "active", FundShareClass.status == "active")
                .group_by(IndexDefinition.family_id)
                .subquery()
            )
            rows = session.execute(
                select(IndexFamily, func.coalesce(count_subquery.c.fund_count, 0))
                .outerjoin(count_subquery, count_subquery.c.family_id == IndexFamily.id)
                .where(IndexFamily.status == "active")
                .order_by(
                    case(
                        (IndexFamily.id == "csi-300", 1),
                        (IndexFamily.id == "csi-500", 2),
                        (IndexFamily.id == "gold", 3),
                        (IndexFamily.id == "sp-500", 4),
                        (IndexFamily.id == "nasdaq-100", 5),
                        (IndexFamily.id == "other-qdii", 6),
                        else_=99,
                    )
                )
            ).all()
            return [self._index_summary(family, count) for family, count in rows]

    def get_index(self, index_id: str) -> IndexSummary | None:
        with self._session_factory() as session:
            fund_count = (
                select(func.count(FundShareClass.id))
                .join(FundProduct, FundShareClass.fund_product_id == FundProduct.id)
                .join(IndexDefinition, FundProduct.exact_benchmark_id == IndexDefinition.id)
                .where(
                    IndexDefinition.family_id == IndexFamily.id,
                    FundProduct.status == "active",
                    FundShareClass.status == "active",
                )
                .correlate(IndexFamily)
                .scalar_subquery()
            )
            row = session.execute(
                select(IndexFamily, fund_count)
                .where(IndexFamily.id == index_id, IndexFamily.status == "active")
            ).one_or_none()
            if row is None:
                return None
            family, count = row
            return self._index_summary(family, count or 0)

    @staticmethod
    def _scoped_product_ids(
        index_id: str,
        venue: str | None,
        exchanges: tuple[str, ...],
    ) -> Select[Any]:
        product_ids = (
            select(FundProduct.id)
            .join(IndexDefinition, FundProduct.exact_benchmark_id == IndexDefinition.id)
            .where(IndexDefinition.family_id == index_id)
        )
        if venue:
            product_ids = product_ids.where(FundProduct.trading_venue == f"仅{venue}")
        if exchanges:
            product_ids = (
                product_ids
                .join(FundShareClass, FundShareClass.fund_product_id == FundProduct.id)
                .join(FundListing, FundListing.fund_share_class_id == FundShareClass.id)
                .where(FundListing.exchange.in_(exchanges))
            )
        return product_ids.distinct()

    def get_data_freshness(
        self,
        index_id: str,
        venue: str | None = None,
        exchanges: tuple[str, ...] = (),
    ) -> DataFreshness:
        product_ids = self._scoped_product_ids(index_id, venue, exchanges)
        statements = (
            select(
                literal("master").label("category"),
                func.max(FundProduct.collected_at).label("collected_at"),
            )
            .where(FundProduct.id.in_(product_ids)),
            select(
                literal("master").label("category"),
                func.max(FundShareClass.collected_at).label("collected_at"),
            )
            .where(FundShareClass.fund_product_id.in_(product_ids)),
            select(
                literal("master").label("category"),
                func.max(FundListing.collected_at).label("collected_at"),
            )
            .join(FundShareClass, FundListing.fund_share_class_id == FundShareClass.id)
            .where(FundShareClass.fund_product_id.in_(product_ids)),
            select(
                literal("nav").label("category"),
                func.max(NavDaily.collected_at).label("collected_at"),
            )
            .join(FundShareClass, NavDaily.fund_share_class_id == FundShareClass.id)
            .where(FundShareClass.fund_product_id.in_(product_ids)),
            select(
                literal("quote").label("category"),
                func.max(MarketQuote.collected_at).label("collected_at"),
            )
            .join(FundListing, MarketQuote.fund_listing_id == FundListing.id)
            .join(FundShareClass, FundListing.fund_share_class_id == FundShareClass.id)
            .where(FundShareClass.fund_product_id.in_(product_ids)),
            select(
                literal("scale").label("category"),
                func.max(FundScale.collected_at).label("collected_at"),
            )
            .outerjoin(FundShareClass, FundScale.fund_share_class_id == FundShareClass.id)
            .where(
                or_(
                    FundScale.fund_product_id.in_(product_ids),
                    FundShareClass.fund_product_id.in_(product_ids),
                )
            ),
            select(
                literal("fee").label("category"),
                func.max(FeeHistory.collected_at).label("collected_at"),
            )
            .join(FundShareClass, FeeHistory.fund_share_class_id == FundShareClass.id)
            .where(FundShareClass.fund_product_id.in_(product_ids)),
            select(
                literal("metric").label("category"),
                func.max(CalculatedMetric.collected_at).label("collected_at"),
            )
            .join(FundShareClass, CalculatedMetric.fund_share_class_id == FundShareClass.id)
            .where(
                FundShareClass.fund_product_id.in_(product_ids),
                CalculatedMetric.metric_code.in_(RETURN_PERIOD_LABELS),
            ),
            select(
                literal("subscription").label("category"),
                func.max(SalesLimitHistory.collected_at).label("collected_at"),
            )
            .join(
                FundShareClass,
                SalesLimitHistory.fund_share_class_id == FundShareClass.id,
            )
            .where(FundShareClass.fund_product_id.in_(product_ids)),
        )
        freshness_rows = union_all(*statements).subquery()
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    freshness_rows.c.category,
                    func.max(freshness_rows.c.collected_at),
                ).group_by(freshness_rows.c.category)
            )
            return DataFreshness(
                **{
                    category: collected_at
                    for category, collected_at in rows
                    if collected_at is not None
                }
            )

    def get_last_synced_at(
        self,
        index_id: str,
        venue: str | None = None,
        exchanges: tuple[str, ...] = (),
    ) -> datetime | None:
        return self.get_data_freshness(index_id, venue, exchanges).latest_at

    def list_funds(
        self, index_id: str | None = None, venue: str | None = None
    ) -> list[FundComparisonRow]:
        with self._session_factory() as session:
            statement = self._fund_statement()
            if index_id is not None:
                statement = statement.where(IndexDefinition.family_id == index_id)
            if venue is not None:
                statement = statement.where(
                    FundProduct.trading_venue == (
                        "仅场内" if venue == "场内" else "仅场外"
                    )
                )
            rows = session.execute(statement.order_by(FundShareClass.code)).mappings().all()
            row_dicts = [dict(row) for row in rows]
            fees_by_share, metrics_by_share = self._load_fund_details(
                session, [row["share_id"] for row in row_dicts]
            )
            tags_by_share = self._load_user_tags(
                session, [row["share_id"] for row in row_dicts]
            )
            return [
                self._fund_row(
                    row,
                    fees_by_share.get(row["share_id"], {}),
                    metrics_by_share.get(row["share_id"], {}),
                    tags_by_share.get(row["share_id"], FundTagState()),
                )
                for row in row_dicts
            ]

    def list_tagged_funds(self, tag: FundTagType) -> list[FundComparisonRow]:
        with self._session_factory() as session:
            codes = list(session.scalars(
                select(func.coalesce(FundListing.ticker, FundShareClass.code))
                .select_from(UserFundTag)
                .join(FundShareClass, UserFundTag.fund_share_class_id == FundShareClass.id)
                .outerjoin(FundListing, FundListing.fund_share_class_id == FundShareClass.id)
                .where(
                    UserFundTag.user_id == SINGLE_USER_ID,
                    UserFundTag.tag_type == tag.value,
                )
            ))
        return self.get_funds(list(dict.fromkeys(codes)))

    def get_fund(self, code: str) -> FundComparisonRow | None:
        funds = self.get_funds([code])
        return funds[0] if funds else None

    def get_funds(self, codes: list[str]) -> list[FundComparisonRow]:
        if not codes:
            return []
        with self._session_factory() as session:
            rows = session.execute(
                self._fund_statement().where(
                    or_(FundShareClass.code.in_(codes), FundListing.ticker.in_(codes))
                )
            ).mappings().all()
            row_dicts = [dict(row) for row in rows]
            fees_by_share, metrics_by_share = self._load_fund_details(
                session, [row["share_id"] for row in row_dicts]
            )
            tags_by_share = self._load_user_tags(
                session, [row["share_id"] for row in row_dicts]
            )
            funds_by_code = {
                row["ticker"] or row["code"]: self._fund_row(
                    row,
                    fees_by_share.get(row["share_id"], {}),
                    metrics_by_share.get(row["share_id"], {}),
                    tags_by_share.get(row["share_id"], FundTagState()),
                )
                for row in row_dicts
            }
            return [funds_by_code[code] for code in codes if code in funds_by_code]

    def set_fund_tags(
        self,
        code: str,
        tags: list[FundTagType],
        holding_amount: float | None = None,
        recurring_amount: float | None = None,
        holding_cost: float | None = None,
    ) -> FundTagState | None:
        normalized = sorted(set(tags), key=FUND_TAG_ORDER.__getitem__)
        with self._session_factory() as session:
            share_id = session.scalar(
                select(FundShareClass.id)
                .outerjoin(
                    FundListing,
                    FundListing.fund_share_class_id == FundShareClass.id,
                )
                .where(
                    or_(FundShareClass.code == code, FundListing.ticker == code),
                    FundShareClass.status == "active",
                )
            )
            if share_id is None:
                return None

            session.execute(
                delete(UserFundTag).where(
                    UserFundTag.user_id == SINGLE_USER_ID,
                    UserFundTag.fund_share_class_id == share_id,
                )
            )
            session.add_all(
                UserFundTag(
                    user_id=SINGLE_USER_ID,
                    fund_share_class_id=share_id,
                    tag_type=tag.value,
                    amount=(
                        holding_amount if tag == FundTagType.HOLDING
                        else recurring_amount if tag == FundTagType.RECURRING
                        else None
                    ),
                    cost=holding_cost if tag == FundTagType.HOLDING else None,
                )
                for tag in normalized
            )
            session.commit()
            return FundTagState(
                tags=normalized,
                holding_amount=(
                    holding_amount if FundTagType.HOLDING in normalized else None
                ),
                holding_cost=(
                    holding_cost if FundTagType.HOLDING in normalized else None
                ),
                recurring_amount=(
                    recurring_amount if FundTagType.RECURRING in normalized else None
                ),
            )

    def list_content_options(self, option_type: ContentOptionType) -> list[str]:
        with self._session_factory() as session:
            values = session.scalars(
                select(ContentOption.value)
                .where(
                    ContentOption.user_id == SINGLE_USER_ID,
                    ContentOption.option_type == option_type.value,
                )
                .order_by(ContentOption.sort_order.asc(), ContentOption.id.asc())
            ).all()
            return list(values) if values else list(DEFAULT_CONTENT_OPTIONS[option_type])

    def list_content_option_items(self, option_type: ContentOptionType) -> list[ContentOptionItem]:
        with self._session_factory() as session:
            rows = list(session.scalars(
                select(ContentOption)
                .where(
                    ContentOption.user_id == SINGLE_USER_ID,
                    ContentOption.option_type == option_type.value,
                )
                .order_by(ContentOption.sort_order.asc(), ContentOption.id.asc())
            ))
            in_use_ids = self._content_option_ids_in_use(session, option_type)
            return [
                ContentOptionItem(id=row.id, value=row.value, in_use=row.id in in_use_ids)
                for row in rows
            ]

    @staticmethod
    def _content_option_ids_in_use(
        session: Session, option_type: ContentOptionType
    ) -> set[int]:
        if option_type == ContentOptionType.INVESTMENT_NOTE_SOURCE:
            statement = select(InvestmentNote.source_option_id).where(
                InvestmentNote.user_id == SINGLE_USER_ID,
                InvestmentNote.source_option_id.is_not(None)
            )
        elif option_type == ContentOptionType.KNOWLEDGE_CATEGORY:
            statement = select(KnowledgeArticle.category_option_id).where(
                KnowledgeArticle.user_id == SINGLE_USER_ID
            )
        elif option_type == ContentOptionType.ASSET_CATEGORY:
            has_snapshot = (
                select(AssetSnapshotItem.id)
                .join(
                    AssetPosition,
                    AssetSnapshotItem.asset_position_id == AssetPosition.id,
                )
                .where(AssetPosition.asset_account_id == AssetAccount.id)
                .exists()
            )
            statement = select(AssetAccount.asset_category_option_id).where(
                AssetAccount.user_id == SINGLE_USER_ID,
                has_snapshot,
            )
        elif option_type in {
            ContentOptionType.ASSET_CLASS,
            ContentOptionType.ASSET_PURPOSE,
            ContentOptionType.ASSET_RISK,
        }:
            option_column = {
                ContentOptionType.ASSET_CLASS: AssetPosition.asset_class_option_id,
                ContentOptionType.ASSET_PURPOSE: AssetPosition.purpose_option_id,
                ContentOptionType.ASSET_RISK: AssetPosition.risk_option_id,
            }[option_type]
            has_snapshot = select(AssetSnapshotItem.id).where(
                AssetSnapshotItem.asset_position_id == AssetPosition.id
            ).exists()
            statement = select(option_column).where(
                AssetPosition.user_id == SINGLE_USER_ID,
                has_snapshot,
            )
        else:
            return set()
        return {
            option_id
            for option_id in session.scalars(statement).all()
            if option_id is not None
        }

    def set_content_options(
        self, option_type: ContentOptionType, values: list[str]
    ) -> list[str]:
        normalized = _normalize_content_options(values)
        existing_by_value = {
            item.value: item.id for item in self.list_content_option_items(option_type)
        }
        saved = self.set_content_option_items(
            option_type,
            [
                ContentOptionItem(id=existing_by_value.get(value), value=value)
                for value in normalized
            ],
        )
        return [item.value for item in saved]

    def set_content_option_items(
        self, option_type: ContentOptionType, items: list[ContentOptionItem]
    ) -> list[ContentOptionItem]:
        normalized = _normalize_content_options([item.value for item in items])
        if len(normalized) != len(items):
            raise ValueError("选项不能为空或重复")
        with self._session_factory() as session:
            existing = {
                row.id: row for row in session.scalars(
                    select(ContentOption).where(
                        ContentOption.user_id == SINGLE_USER_ID,
                        ContentOption.option_type == option_type.value,
                    )
                )
            }
            old_values = {row_id: row.value for row_id, row in existing.items()}
            retained_ids: set[int] = set()
            rows: list[ContentOption] = []
            for index, item in enumerate(items):
                row = existing.get(item.id) if item.id is not None else None
                if item.id is not None and row is None:
                    raise ValueError("选项不存在或不属于当前类型")
                if row is None:
                    row = ContentOption(
                        user_id=SINGLE_USER_ID,
                        option_type=option_type.value,
                        value=f"__new_option_{index}__",
                    )
                    session.add(row)
                else:
                    row.value = f"__renaming_option_{row.id}__"
                row.sort_order = index
                rows.append(row)
            session.flush()
            for row, item in zip(rows, items):
                old_value = old_values.get(row.id)
                row.value = item.value.strip()
                session.flush()
                retained_ids.add(row.id)
                if old_value is not None and old_value != row.value:
                    if option_type == ContentOptionType.INVESTMENT_NOTE_SOURCE:
                        session.execute(update(InvestmentNote).where(InvestmentNote.source_option_id == row.id).values(source_name=row.value))
                    elif option_type == ContentOptionType.KNOWLEDGE_CATEGORY:
                        session.execute(update(KnowledgeArticle).where(KnowledgeArticle.category_option_id == row.id).values(category=row.value))
                    elif option_type == ContentOptionType.ASSET_CATEGORY:
                        session.execute(update(AssetAccount).where(AssetAccount.asset_category_option_id == row.id).values(asset_category=row.value))
                    elif option_type == ContentOptionType.ASSET_CLASS:
                        session.execute(update(AssetPosition).where(AssetPosition.asset_class_option_id == row.id).values(asset_class=row.value))
                    elif option_type == ContentOptionType.ASSET_PURPOSE:
                        session.execute(update(AssetPosition).where(AssetPosition.purpose_option_id == row.id).values(purpose=row.value))
                    elif option_type == ContentOptionType.ASSET_RISK:
                        session.execute(update(AssetPosition).where(AssetPosition.risk_option_id == row.id).values(risk_level=row.value))
            removed = set(existing) - retained_ids
            if removed:
                try:
                    position_option_column = {
                        ContentOptionType.ASSET_CLASS: AssetPosition.asset_class_option_id,
                        ContentOptionType.ASSET_PURPOSE: AssetPosition.purpose_option_id,
                        ContentOptionType.ASSET_RISK: AssetPosition.risk_option_id,
                    }.get(option_type)
                    if position_option_column is not None:
                        has_snapshot = select(AssetSnapshotItem.id).where(
                            AssetSnapshotItem.asset_position_id == AssetPosition.id
                        ).exists()
                        session.execute(
                            delete(AssetPosition).where(
                                position_option_column.in_(removed),
                                ~has_snapshot,
                            )
                        )
                        session.flush()
                    elif option_type == ContentOptionType.ASSET_CATEGORY:
                        has_snapshot = (
                            select(AssetSnapshotItem.id)
                            .join(
                                AssetPosition,
                                AssetSnapshotItem.asset_position_id == AssetPosition.id,
                            )
                            .where(AssetPosition.asset_account_id == AssetAccount.id)
                            .exists()
                        )
                        session.execute(
                            delete(AssetAccount).where(
                                AssetAccount.asset_category_option_id.in_(removed),
                                ~has_snapshot,
                            )
                        )
                        session.flush()
                    session.execute(delete(ContentOption).where(ContentOption.id.in_(removed)))
                    session.flush()
                except Exception as exc:
                    session.rollback()
                    raise ValueError("仍被账户或持仓使用的选项不能删除") from exc
            session.commit()
            in_use_ids = self._content_option_ids_in_use(session, option_type)
            return [
                ContentOptionItem(id=row.id, value=row.value, in_use=row.id in in_use_ids)
                for row in rows
            ]

    def list_notes(
        self,
        query: str | None = None,
        category: str | None = None,
        year: int | None = None,
    ) -> list[InvestmentNoteItem]:
        with self._session_factory() as session:
            statement = select(InvestmentNote).where(
                InvestmentNote.user_id == SINGLE_USER_ID
            )
            if category is not None:
                statement = statement.where(InvestmentNote.category == category)
            if year is not None:
                statement = statement.where(
                    func.extract("year", InvestmentNote.note_date) == year
                )
            if query and query.strip():
                pattern = f"%{query.strip()}%"
                statement = statement.where(
                    or_(
                        InvestmentNote.title.ilike(pattern),
                        InvestmentNote.source_name.ilike(pattern),
                        InvestmentNote.source_excerpt.ilike(pattern),
                        InvestmentNote.own_summary.ilike(pattern),
                        InvestmentNote.content_markdown.ilike(pattern),
                    )
                )
            notes = session.scalars(
                statement.order_by(
                    InvestmentNote.is_pinned.desc(),
                    InvestmentNote.note_date.desc(),
                    InvestmentNote.id.desc(),
                )
            ).all()
            return [_note_item(note) for note in notes]

    def create_note(self, payload: InvestmentNoteCreate) -> InvestmentNoteItem:
        with self._session_factory() as session:
            values = _normalized_note_values(payload)
            source = _content_option(
                session,
                ContentOptionType.INVESTMENT_NOTE_SOURCE,
                payload.source_option_id,
                payload.source_name,
            )
            values["source_option_id"] = source.id if source else None
            values["source_name"] = source.value if source else None
            note = InvestmentNote(
                user_id=SINGLE_USER_ID,
                **values,
            )
            session.add(note)
            session.commit()
            session.refresh(note)
            return _note_item(note)

    def update_note(
        self, note_id: int, payload: InvestmentNoteUpdate
    ) -> InvestmentNoteItem | None:
        with self._session_factory() as session:
            note = session.scalar(
                select(InvestmentNote).where(
                    InvestmentNote.id == note_id,
                    InvestmentNote.user_id == SINGLE_USER_ID,
                )
            )
            if note is None:
                return None
            values = _normalized_note_update_values(payload)
            source = _content_option(
                session,
                ContentOptionType.INVESTMENT_NOTE_SOURCE,
                payload.source_option_id,
                payload.source_name,
            )
            values["source_option_id"] = source.id if source else None
            values["source_name"] = source.value if source else None
            for field, value in values.items():
                setattr(note, field, value)
            note.updated_at = datetime.now(UTC)
            session.commit()
            session.refresh(note)
            return _note_item(note)

    def delete_note(self, note_id: int) -> bool:
        with self._session_factory() as session:
            note = session.scalar(
                select(InvestmentNote).where(
                    InvestmentNote.id == note_id,
                    InvestmentNote.user_id == SINGLE_USER_ID,
                )
            )
            if note is None:
                return False
            session.delete(note)
            session.commit()
            return True

    def list_knowledge_articles(
        self,
        query: str | None = None,
        category: str | None = None,
    ) -> list[KnowledgeArticleItem]:
        with self._session_factory() as session:
            statement = select(KnowledgeArticle).where(
                KnowledgeArticle.user_id == SINGLE_USER_ID
            )
            if category is not None:
                statement = statement.where(KnowledgeArticle.category == category)
            if query and query.strip():
                pattern = f"%{query.strip()}%"
                statement = statement.where(
                    or_(
                        KnowledgeArticle.title.ilike(pattern),
                        KnowledgeArticle.category.ilike(pattern),
                        KnowledgeArticle.content_markdown.ilike(pattern),
                        cast(KnowledgeArticle.tags, String).ilike(pattern),
                        cast(KnowledgeArticle.sources, String).ilike(pattern),
                    )
                )
            articles = session.scalars(
                statement.order_by(
                    KnowledgeArticle.category_order.asc(),
                    KnowledgeArticle.article_order.asc(),
                    KnowledgeArticle.id.asc(),
                )
            ).all()
            return [_knowledge_item(article) for article in articles]

    def create_knowledge_article(
        self, payload: KnowledgeArticleCreate
    ) -> KnowledgeArticleItem:
        with self._session_factory() as session:
            option = _content_option(
                session,
                ContentOptionType.KNOWLEDGE_CATEGORY,
                payload.category_option_id,
                payload.category,
            )
            assert option is not None
            category = option.value
            category_order = session.scalar(
                select(func.min(KnowledgeArticle.category_order)).where(
                    KnowledgeArticle.user_id == SINGLE_USER_ID,
                    KnowledgeArticle.category == category,
                )
            )
            if category_order is None:
                maximum_category_order = session.scalar(
                    select(func.max(KnowledgeArticle.category_order)).where(
                        KnowledgeArticle.user_id == SINGLE_USER_ID
                    )
                )
                category_order = (maximum_category_order if maximum_category_order is not None else -1) + 1
            maximum_article_order = session.scalar(
                select(func.max(KnowledgeArticle.article_order)).where(
                    KnowledgeArticle.user_id == SINGLE_USER_ID,
                    KnowledgeArticle.category == category,
                )
            )
            values = _normalized_knowledge_values(payload)
            values["category"] = option.value
            values["category_option_id"] = option.id
            article = KnowledgeArticle(
                user_id=SINGLE_USER_ID,
                category_order=category_order,
                article_order=(maximum_article_order if maximum_article_order is not None else -1) + 1,
                **values,
            )
            session.add(article)
            session.commit()
            session.refresh(article)
            return _knowledge_item(article)

    def update_knowledge_article(
        self, article_id: int, payload: KnowledgeArticleUpdate
    ) -> KnowledgeArticleItem | None:
        with self._session_factory() as session:
            article = session.scalar(
                select(KnowledgeArticle).where(
                    KnowledgeArticle.id == article_id,
                    KnowledgeArticle.user_id == SINGLE_USER_ID,
                )
            )
            if article is None:
                return None
            option = _content_option(
                session,
                ContentOptionType.KNOWLEDGE_CATEGORY,
                payload.category_option_id,
                payload.category,
            )
            assert option is not None
            values = _normalized_knowledge_values(payload)
            values["category"] = option.value
            values["category_option_id"] = option.id
            if option.id != article.category_option_id:
                category_order = session.scalar(
                    select(func.min(KnowledgeArticle.category_order)).where(
                        KnowledgeArticle.user_id == SINGLE_USER_ID,
                        KnowledgeArticle.category == values["category"],
                    )
                )
                if category_order is None:
                    maximum_category_order = session.scalar(
                        select(func.max(KnowledgeArticle.category_order)).where(
                            KnowledgeArticle.user_id == SINGLE_USER_ID
                        )
                    )
                    category_order = (
                        maximum_category_order if maximum_category_order is not None else -1
                    ) + 1
                maximum_article_order = session.scalar(
                    select(func.max(KnowledgeArticle.article_order)).where(
                        KnowledgeArticle.user_id == SINGLE_USER_ID,
                        KnowledgeArticle.category == values["category"],
                    )
                )
                article.category_order = category_order
                article.article_order = (
                    maximum_article_order if maximum_article_order is not None else -1
                ) + 1
            for field, value in values.items():
                setattr(article, field, value)
            article.updated_at = datetime.now(UTC)
            session.commit()
            session.refresh(article)
            return _knowledge_item(article)

    def delete_knowledge_article(self, article_id: int) -> bool:
        with self._session_factory() as session:
            article = session.scalar(
                select(KnowledgeArticle).where(
                    KnowledgeArticle.id == article_id,
                    KnowledgeArticle.user_id == SINGLE_USER_ID,
                )
            )
            if article is None:
                return False
            session.delete(article)
            session.commit()
            return True

    def reorder_knowledge_articles(
        self, payload: KnowledgeReorderRequest
    ) -> list[KnowledgeArticleItem]:
        with self._session_factory() as session:
            articles = session.scalars(
                select(KnowledgeArticle).where(
                    KnowledgeArticle.user_id == SINGLE_USER_ID
                )
            ).all()
            values = _knowledge_reorder_values(
                payload, {article.id for article in articles}
            )
            now = datetime.now(UTC)
            for article in articles:
                category, category_order, article_order = values[article.id]
                option = _content_option(
                    session,
                    ContentOptionType.KNOWLEDGE_CATEGORY,
                    next((group.category_option_id for group in payload.categories if group.category == category), None),
                    category,
                )
                assert option is not None
                article.category = category
                article.category_option_id = option.id
                article.category_order = category_order
                article.article_order = article_order
                article.updated_at = now
            session.commit()
            ordered = sorted(
                articles,
                key=lambda article: (
                    article.category_order,
                    article.article_order,
                    article.id,
                ),
            )
            return [_knowledge_item(article) for article in ordered]

    def get_nav(
        self,
        code: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 1000,
    ) -> list[NavPoint]:
        with self._session_factory() as session:
            share_id = session.scalar(
                select(FundShareClass.id)
                .outerjoin(FundListing, FundListing.fund_share_class_id == FundShareClass.id)
                .where(or_(FundShareClass.code == code, FundListing.ticker == code))
            )
            if share_id is None:
                return []
            statement = select(NavDaily).where(NavDaily.fund_share_class_id == share_id)
            if start_date is not None:
                statement = statement.where(NavDaily.nav_date >= start_date)
            if end_date is not None:
                statement = statement.where(NavDaily.nav_date <= end_date)
            rows = list(
                session.execute(
                    statement.order_by(NavDaily.nav_date.desc()).limit(limit)
                ).scalars()
            )
            return [
                NavPoint(
                    date=row.nav_date,
                    value=float(row.unit_nav),
                    accumulated_value=(
                        float(row.accumulated_nav) if row.accumulated_nav is not None else None
                    ),
                    status=self._status(row.quality_status),
                )
                for row in reversed(rows)
            ]

    def get_deviation_history(
        self, code: str, start_date: date, end_date: date
    ) -> list[DeviationPoint]:
        with self._session_factory() as session:
            share_id = session.scalar(
                select(FundShareClass.id)
                .outerjoin(FundListing, FundListing.fund_share_class_id == FundShareClass.id)
                .where(or_(FundShareClass.code == code, FundListing.ticker == code))
            )
            if share_id is None:
                return []
            rows = session.execute(
                select(CalculatedMetric)
                .where(
                    CalculatedMetric.fund_share_class_id == share_id,
                    CalculatedMetric.metric_code == DAILY_DEVIATION_METRIC_CODE,
                    CalculatedMetric.calculation_version == DAILY_DEVIATION_CALCULATION_VERSION,
                    CalculatedMetric.period_end >= start_date,
                    CalculatedMetric.period_end <= end_date,
                )
                .order_by(CalculatedMetric.period_end)
            ).scalars()
            return [DeviationPoint(
                date=row.period_end,
                value=float(row.value),
                nav_date=date.fromisoformat(row.calculation_inputs["nav_date"]),
                close_price=float(row.calculation_inputs["close_price"]),
                unit_nav=float(row.calculation_inputs["unit_nav"]),
            ) for row in rows if row.value is not None]

    def is_ready(self) -> bool:
        with self._session_factory() as session:
            return session.scalar(select(1)) == 1

    @staticmethod
    def _index_summary(family: IndexFamily, count: int) -> IndexSummary:
        return IndexSummary(
            id=family.id,
            name=family.name,
            short_name=family.short_name,
            region=family.region,
            currency=family.currency,
            exact_benchmark="按各基金合同中的精确跟踪基准分组",
            fund_count=int(count),
            status=PostgresFundRepository._status(family.quality_status),
        )

    @staticmethod
    def _latest_id_subquery(model: Any, owner_column: Any, date_column: Any) -> Select[Any]:
        return (
            select(model.id)
            .where(owner_column == FundShareClass.id)
            .order_by(date_column.desc(), model.id.desc())
            .limit(1)
            .correlate(FundShareClass)
        )

    def _fund_statement(self) -> Select[Any]:
        latest_nav = aliased(NavDaily)
        prior_nav = aliased(NavDaily)
        latest_quote = aliased(MarketQuote)
        same_day_quote = aliased(MarketQuote)
        latest_scale = aliased(FundScale)
        latest_subscription = aliased(SalesLimitHistory)
        next_subscription = aliased(SalesLimitHistory)
        source = aliased(SourceDocument)

        latest_nav_id = self._latest_id_subquery(
            NavDaily, NavDaily.fund_share_class_id, NavDaily.nav_date
        )
        latest_quote_id = (
            select(MarketQuote.id)
            .where(MarketQuote.fund_listing_id == FundListing.id)
            .order_by(MarketQuote.trade_date.desc(), MarketQuote.id.desc())
            .limit(1)
            .correlate(FundListing)
        )
        prior_nav_id = (
            select(NavDaily.id)
            .where(
                NavDaily.fund_share_class_id == FundShareClass.id,
                NavDaily.nav_date < latest_quote.trade_date,
            )
            .order_by(NavDaily.nav_date.desc(), NavDaily.id.desc())
            .limit(1)
            .correlate(FundShareClass, latest_quote)
        )
        same_day_quote_id = (
            select(MarketQuote.id)
            .where(
                MarketQuote.fund_listing_id == FundListing.id,
                MarketQuote.trade_date == latest_nav.nav_date,
            )
            .order_by(MarketQuote.id.desc())
            .limit(1)
            .correlate(FundListing, latest_nav)
        )
        latest_scale_id = (
            select(FundScale.id)
            .where(
                or_(
                    FundScale.fund_share_class_id == FundShareClass.id,
                    and_(
                        FundScale.fund_share_class_id.is_(None),
                        FundScale.fund_product_id == FundProduct.id,
                    ),
                )
            )
            .order_by(FundScale.report_date.desc(), FundScale.id.desc())
            .limit(1)
            .correlate(FundShareClass, FundProduct)
        )
        latest_subscription_id = (
            select(SalesLimitHistory.id)
            .where(
                SalesLimitHistory.fund_share_class_id == FundShareClass.id,
                SalesLimitHistory.business_type == "申购",
                or_(
                    SalesLimitHistory.effective_from.is_(None),
                    SalesLimitHistory.effective_from <= func.now(),
                ),
                or_(
                    SalesLimitHistory.effective_to.is_(None),
                    SalesLimitHistory.effective_to > func.now(),
                ),
            )
            .order_by(
                SalesLimitHistory.effective_from.desc().nullslast(),
                SalesLimitHistory.id.desc(),
            )
            .limit(1)
            .correlate(FundShareClass)
        )
        next_subscription_id = (
            select(SalesLimitHistory.id)
            .where(
                SalesLimitHistory.fund_share_class_id == FundShareClass.id,
                SalesLimitHistory.business_type == "申购",
                SalesLimitHistory.effective_from > func.now(),
            )
            .order_by(
                SalesLimitHistory.effective_from,
                SalesLimitHistory.id.desc(),
            )
            .limit(1)
            .correlate(FundShareClass)
        )

        return (
            select(
                FundShareClass.id.label("share_id"),
                FundShareClass.code,
                FundShareClass.display_name,
                FundShareClass.share_class,
                FundShareClass.currency,
                latest_subscription.limit_status.label("subscription_status"),
                latest_subscription.limit_amount.label("subscription_limit_amount"),
                latest_subscription.currency.label("subscription_limit_currency"),
                next_subscription.limit_status.label("next_subscription_status"),
                next_subscription.limit_amount.label("next_subscription_limit_amount"),
                next_subscription.currency.label("next_subscription_limit_currency"),
                next_subscription.effective_from.label("next_subscription_effective_from"),
                FundShareClass.quality_status.label("share_quality"),
                FundShareClass.source_url.label("share_source_url"),
                FundShareClass.source_time.label("share_source_time"),
                FundProduct.id.label("product_id"),
                FundProduct.fund_company,
                FundProduct.product_structure,
                FundProduct.trading_venue,
                FundProduct.investment_scopes,
                FundProduct.tracking_method,
                FundProduct.benchmark_description,
                FundProduct.source_url.label("product_source_url"),
                FundProduct.source_time.label("product_source_time"),
                IndexDefinition.family_id.label("index_id"),
                FundListing.id.label("listing_id"),
                FundListing.exchange,
                FundListing.ticker,
                latest_nav.unit_nav.label("nav"),
                latest_nav.nav_date,
                prior_nav.unit_nav.label("prior_nav"),
                prior_nav.nav_date.label("prior_nav_date"),
                latest_quote.close_price,
                latest_quote.trade_date.label("close_date"),
                same_day_quote.close_price.label("deviation_close_price"),
                latest_scale.amount_cny.label("scale_cny"),
                latest_scale.report_date.label("scale_date"),
                source.source_name,
                func.coalesce(
                    FundProduct.source_url, FundShareClass.source_url, source.url
                ).label("source_url"),
                func.coalesce(
                    FundShareClass.source_time, FundProduct.source_time, source.published_at
                ).label("source_time"),
            )
            .join(FundProduct, FundShareClass.fund_product_id == FundProduct.id)
            .join(IndexDefinition, FundProduct.exact_benchmark_id == IndexDefinition.id)
            .outerjoin(FundListing, FundListing.fund_share_class_id == FundShareClass.id)
            .outerjoin(latest_nav, latest_nav.id == latest_nav_id.scalar_subquery())
            .outerjoin(latest_quote, latest_quote.id == latest_quote_id.scalar_subquery())
            .outerjoin(prior_nav, prior_nav.id == prior_nav_id.scalar_subquery())
            .outerjoin(
                same_day_quote,
                same_day_quote.id == same_day_quote_id.scalar_subquery(),
            )
            .outerjoin(latest_scale, latest_scale.id == latest_scale_id.scalar_subquery())
            .outerjoin(
                latest_subscription,
                latest_subscription.id == latest_subscription_id.scalar_subquery(),
            )
            .outerjoin(
                next_subscription,
                next_subscription.id == next_subscription_id.scalar_subquery(),
            )
            .outerjoin(
                source,
                source.id
                == func.coalesce(
                    FundShareClass.source_document_id, FundProduct.source_document_id
                ),
            )
            .where(FundProduct.status == "active", FundShareClass.status == "active")
        )

    @staticmethod
    def _load_fund_details(
        session: Session, share_ids: list[int]
    ) -> tuple[dict[int, dict[str, float]], dict[int, dict[str, CalculatedMetric]]]:
        if not share_ids:
            return {}, {}

        fee_rank = func.row_number().over(
            partition_by=(FeeHistory.fund_share_class_id, FeeHistory.fee_type),
            order_by=(
                FeeHistory.effective_from.desc().nullslast(),
                FeeHistory.id.desc(),
            ),
        ).label("rank")
        latest_fees = (
            select(
                FeeHistory.fund_share_class_id.label("share_id"),
                FeeHistory.fee_type,
                FeeHistory.rate,
                fee_rank,
            )
            .where(
                FeeHistory.fund_share_class_id.in_(share_ids),
                or_(FeeHistory.effective_from.is_(None), FeeHistory.effective_from <= func.now()),
                or_(FeeHistory.effective_to.is_(None), FeeHistory.effective_to > func.now()),
            )
            .subquery()
        )
        fees_by_share: dict[int, dict[str, float]] = {}
        for share_id, fee_type, rate in session.execute(
            select(latest_fees.c.share_id, latest_fees.c.fee_type, latest_fees.c.rate)
            .where(latest_fees.c.rank == 1)
        ).all():
            fees_by_share.setdefault(share_id, {})[fee_type] = float(rate)

        metric_rank = func.row_number().over(
            partition_by=(
                CalculatedMetric.fund_share_class_id,
                CalculatedMetric.metric_code,
            ),
            order_by=(CalculatedMetric.period_end.desc(), CalculatedMetric.id.desc()),
        ).label("rank")
        latest_metric_ids = (
            select(CalculatedMetric.id.label("metric_id"), metric_rank)
            .where(
                CalculatedMetric.fund_share_class_id.in_(share_ids),
                CalculatedMetric.metric_code.in_(RETURN_PERIOD_LABELS),
            )
            .subquery()
        )
        metrics_by_share: dict[int, dict[str, CalculatedMetric]] = {}
        metrics = session.execute(
            select(CalculatedMetric)
            .join(latest_metric_ids, latest_metric_ids.c.metric_id == CalculatedMetric.id)
            .where(latest_metric_ids.c.rank == 1)
        ).scalars()
        for metric in metrics:
            metrics_by_share.setdefault(metric.fund_share_class_id, {})[
                metric.metric_code
            ] = metric
        return fees_by_share, metrics_by_share

    @staticmethod
    def _load_user_tags(
        session: Session, share_ids: list[int]
    ) -> dict[int, FundTagState]:
        if not share_ids:
            return {}
        values_by_share: dict[int, dict[str, Any]] = {}
        rows = session.execute(
            select(
                UserFundTag.fund_share_class_id,
                UserFundTag.tag_type,
                UserFundTag.amount,
                UserFundTag.cost,
            ).where(
                UserFundTag.user_id == SINGLE_USER_ID,
                UserFundTag.fund_share_class_id.in_(share_ids),
            )
        )
        for share_id, tag_type, amount, cost in rows:
            try:
                tag = FundTagType(tag_type)
            except ValueError:
                continue
            values = values_by_share.setdefault(
                share_id,
                {"tags": [], "holding_amount": None, "holding_cost": None, "recurring_amount": None},
            )
            values["tags"].append(tag)
            if tag == FundTagType.HOLDING and amount is not None:
                values["holding_amount"] = float(amount)
            if tag == FundTagType.HOLDING and cost is not None:
                values["holding_cost"] = float(cost)
            elif tag == FundTagType.RECURRING and amount is not None:
                values["recurring_amount"] = float(amount)
        result: dict[int, FundTagState] = {}
        for share_id, values in values_by_share.items():
            values["tags"].sort(key=FUND_TAG_ORDER.__getitem__)
            result[share_id] = FundTagState(**values)
        return result

    def _fund_row(
        self,
        row: dict[str, Any],
        fees: dict[str, float],
        latest_metrics: dict[str, CalculatedMetric],
        tag_state: FundTagState,
    ) -> FundComparisonRow:

        management = fees.get("management")
        custody = fees.get("custody")
        sales_service = fees.get("sales_service")
        comprehensive_operating = fees.get("comprehensive_operating")
        expense_rate = calculate_operating_rate(
            management,
            custody,
            sales_service,
            comprehensive_operating,
        )
        nav = float(row["nav"]) if row["nav"] is not None else None
        close = float(row["close_price"]) if row["close_price"] is not None else None
        investment_scopes = row["investment_scopes"] or []
        is_qdii = any("QDII" in str(scope).upper() for scope in investment_scopes)
        deviation_close = close if is_qdii else (
            float(row["deviation_close_price"])
            if row["deviation_close_price"] is not None
            else None
        )
        deviation_close_date = row["close_date"] if is_qdii else row["nav_date"]
        deviation_nav = (
            float(row["prior_nav"]) if row["prior_nav"] is not None else None
        ) if is_qdii else nav
        deviation_nav_date = row["prior_nav_date"] if is_qdii else row["nav_date"]
        estimated_deviation = calculate_estimated_deviation(
            deviation_close,
            deviation_close_date,
            deviation_nav,
            deviation_nav_date,
            allow_lagged_nav=is_qdii,
        )

        returns = [
            MetricValue(
                period=label,
                value=float(metric.value) if metric.value is not None else None,
                start_date=metric.period_start,
                end_date=metric.period_end,
                status=self._status(metric.quality_status),
            )
            for code, label in RETURN_PERIOD_LABELS.items()
            if (metric := latest_metrics.get(code)) is not None
        ]
        return FundComparisonRow(
            id=f"share-{row['share_id']}",
            product_id=f"product-{row['product_id']}",
            code=row["ticker"] or row["code"],
            display_name=row["display_name"],
            fund_company=row["fund_company"],
            index_id=row["index_id"],
            product_structure=row["product_structure"],
            trading_venue="场内" if row["trading_venue"] == "仅场内" else "场外",
            investment_scope=row["investment_scopes"] or [],
            tracking_method=row["tracking_method"],
            exact_benchmark=row["benchmark_description"],
            share_class=row["share_class"],
            currency=row["currency"],
            subscription_status=row["subscription_status"],
            subscription_limit_amount=(
                float(row["subscription_limit_amount"])
                if row["subscription_limit_amount"] is not None
                else None
            ),
            subscription_limit_currency=row["subscription_limit_currency"],
            next_subscription_status=row["next_subscription_status"],
            next_subscription_limit_amount=(
                float(row["next_subscription_limit_amount"])
                if row["next_subscription_limit_amount"] is not None
                else None
            ),
            next_subscription_limit_currency=row["next_subscription_limit_currency"],
            next_subscription_effective_from=row["next_subscription_effective_from"],
            exchange=row["exchange"],
            management_fee=management,
            custody_fee=custody,
            sales_service_fee=sales_service,
            expense_rate=expense_rate,
            close_price=close,
            close_date=row["close_date"],
            nav=nav,
            nav_date=row["nav_date"],
            estimated_deviation=estimated_deviation,
            deviation_nav=deviation_nav if estimated_deviation is not None else None,
            deviation_nav_date=deviation_nav_date if estimated_deviation is not None else None,
            scale_billion_cny=(
                float(row["scale_cny"]) / 100_000_000 if row["scale_cny"] is not None else None
            ),
            scale_date=row["scale_date"],
            returns=returns,
            data_status=self._status(row["share_quality"]),
            source_name=row["source_name"],
            source_url=row["source_url"],
            source_time=row["source_time"],
            tags=tag_state.tags,
            holding_amount=tag_state.holding_amount,
            holding_cost=tag_state.holding_cost,
            recurring_amount=tag_state.recurring_amount,
        )

    @staticmethod
    def _status(value: str | None) -> DataStatus:
        try:
            return DataStatus(value or "unavailable")
        except ValueError:
            return DataStatus.UNAVAILABLE


@lru_cache
def get_repository() -> FundRepository:
    settings = get_settings()
    if settings.data_mode == "database":
        if not settings.database_url:
            raise RuntimeError("DATABASE_URL is required when IFC_DATA_MODE=database")
        return PostgresFundRepository()
    return SampleFundRepository()
