from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.exchange_rates import ExchangeRateUnavailableError, get_usd_cny_rate
from app.blacklist import get_fund_blacklist, save_fund_blacklist
from app.index_settings import get_index_settings, save_index_settings
from app.assets import get_asset_config, get_asset_dashboard, save_asset_config, save_asset_snapshot
from app.database import get_db_session
from app.models import (
    AssetConfigPayload,
    AssetDashboard,
    AssetSnapshotPayload,
    ComparisonResponse,
    ContentOptionList,
    ContentOptionType,
    ContentOptionUpdate,
    DeviationSeriesResponse,
    FundListResponse,
    FundComparisonRow,
    FundBlacklist,
    FundTagType,
    FundTagResponse,
    FundTagUpdate,
    HealthResponse,
    IndexSummary,
    IndexCollectionConfig,
    InvestmentNoteCreate,
    InvestmentNoteItem,
    InvestmentNoteUpdate,
    KnowledgeArticleCreate,
    KnowledgeArticleItem,
    KnowledgeReorderRequest,
    KnowledgeArticleUpdate,
    NavSeriesResponse,
    LimitNotificationConfig,
    LimitNotificationConfigUpdate,
    LimitNotificationTestRequest,
    TodayNotification,
    UsdCnyRate,
)
from app.limit_notifications import (
    get_limit_notification_config,
    list_limit_notification_configs,
    list_today_notifications,
    save_limit_notification_config,
    save_limit_notification_configs,
    send_test_limit_notification,
)
from app.repository import FundRepository, get_repository
from app.sync_jobs import SyncJobBusyError, SyncTaskKey, sync_job_runner


settings = get_settings()
app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="为投资研究、知识沉淀与资产复盘提供数据服务。",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1024)

RepositoryDep = Annotated[FundRepository, Depends(get_repository)]
SessionDep = Annotated[Session, Depends(get_db_session)]
FRONTEND_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
DISABLED_DOCUMENTATION_PATHS = {"docs", "redoc", "openapi.json"}


@app.get(f"{settings.api_prefix}/health", response_model=HealthResponse)
def health(current_settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    return HealthResponse(
        status="ok",
        version=current_settings.app_version,
        data_mode=current_settings.data_mode,
        checked_at=datetime.now(UTC),
    )


@app.get(f"{settings.api_prefix}/health/ready", response_model=HealthResponse)
def readiness(
    repository: RepositoryDep,
    current_settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    try:
        ready = repository.is_ready()
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="Data service is unavailable") from exc
    if not ready:
        raise HTTPException(status_code=503, detail="Data service is unavailable")
    return HealthResponse(
        status="ok",
        version=current_settings.app_version,
        data_mode=current_settings.data_mode,
        checked_at=datetime.now(UTC),
    )


@app.get(f"{settings.api_prefix}/fund-blacklist", response_model=FundBlacklist)
def list_fund_blacklist(session: SessionDep) -> FundBlacklist:
    return get_fund_blacklist(session)


@app.put(f"{settings.api_prefix}/fund-blacklist", response_model=FundBlacklist)
def update_fund_blacklist(payload: FundBlacklist, session: SessionDep) -> FundBlacklist:
    try:
        return save_fund_blacklist(session, payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get(f"{settings.api_prefix}/indices", response_model=list[IndexSummary])
def list_indices(repository: RepositoryDep) -> list[IndexSummary]:
    return repository.list_indices()


@app.get(f"{settings.api_prefix}/index-settings", response_model=IndexCollectionConfig)
def read_index_settings(session: SessionDep) -> IndexCollectionConfig:
    return get_index_settings(session if settings.data_mode != "sample" else None)


@app.put(f"{settings.api_prefix}/index-settings", response_model=IndexCollectionConfig)
def update_index_settings(payload: IndexCollectionConfig, session: SessionDep) -> IndexCollectionConfig:
    try:
        return save_index_settings(session, payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get(f"{settings.api_prefix}/indices/{{index_id}}/funds", response_model=FundListResponse)
def list_index_funds(
    index_id: str,
    repository: RepositoryDep,
    venue: Literal["场内", "场外"] | None = None,
    exchange: Annotated[
        list[Literal["上交所", "深交所"]] | None,
        Query(),
    ] = None,
    structure: str | None = None,
) -> FundListResponse:
    index = repository.get_index(index_id)
    if index is None:
        raise HTTPException(status_code=404, detail="Index not found")

    funds = repository.list_funds(index_id, venue)
    if exchange:
        funds = [fund for fund in funds if fund.exchange in exchange]
    if structure:
        funds = [fund for fund in funds if fund.product_structure.value == structure]

    freshness = repository.get_data_freshness(
        index_id,
        venue=venue,
        exchanges=tuple(exchange or ()),
    )
    return FundListResponse(
        index=index,
        items=funds,
        total=len(funds),
        last_synced_at=freshness.latest_at,
        data_freshness=freshness,
        generated_at=datetime.now(UTC),
        data_mode=settings.data_mode,
    )


@app.get(f"{settings.api_prefix}/tagged-funds/{{tag}}", response_model=list[FundComparisonRow])
def list_tagged_funds(tag: FundTagType, repository: RepositoryDep) -> list[FundComparisonRow]:
    return repository.list_tagged_funds(tag)


@app.get(f"{settings.api_prefix}/exchange-rates/usd-cny", response_model=UsdCnyRate)
def read_usd_cny_rate() -> UsdCnyRate:
    try:
        return get_usd_cny_rate()
    except ExchangeRateUnavailableError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get(f"{settings.api_prefix}/comparisons", response_model=ComparisonResponse)
def compare_funds(
    repository: RepositoryDep,
    fund_codes: Annotated[
        list[str], Query(alias="fundCodes", min_length=2, max_length=4)
    ],
) -> ComparisonResponse:
    unique_codes = list(dict.fromkeys(fund_codes))
    if len(unique_codes) < 2:
        raise HTTPException(status_code=422, detail="At least two distinct fund codes are required")

    items = repository.get_funds(unique_codes)
    if len(items) < 2:
        raise HTTPException(status_code=404, detail="Fewer than two matching funds")

    missing = sorted(set(unique_codes) - {item.code for item in items})
    index_ids = {item.index_id for item in items}
    exact_benchmarks = {item.exact_benchmark for item in items}
    warnings: list[str] = []
    if missing:
        warnings.append(f"未找到基金代码：{', '.join(missing)}")
    if len(index_ids) > 1:
        warnings.append("所选基金不属于同一指数，不建议直接比较跟踪表现。")
    elif len(exact_benchmarks) > 1:
        warnings.append("所选基金的精确跟踪基准不同，请结合各基金合同口径比较。")

    return ComparisonResponse(
        items=items,
        generated_at=datetime.now(UTC),
        warnings=warnings,
        metadata={"dataMode": settings.data_mode, "rowGranularity": "fund_share_class"},
    )


@app.get(f"{settings.api_prefix}/funds/{{fund_code}}/nav", response_model=NavSeriesResponse)
def get_fund_nav(
    fund_code: str,
    repository: RepositoryDep,
    start_date: Annotated[date | None, Query(alias="startDate")] = None,
    end_date: Annotated[date | None, Query(alias="endDate")] = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
) -> NavSeriesResponse:
    if start_date is not None and end_date is not None and start_date > end_date:
        raise HTTPException(status_code=422, detail="startDate must not be after endDate")
    fund = repository.get_fund(fund_code)
    if fund is None:
        raise HTTPException(status_code=404, detail="Fund not found")
    return NavSeriesResponse(
        fund_code=fund_code,
        items=repository.get_nav(fund_code, start_date, end_date, limit),
        source_name=fund.source_name,
        generated_at=datetime.now(UTC),
    )


@app.get(
    f"{settings.api_prefix}/funds/{{fund_code}}/deviations",
    response_model=DeviationSeriesResponse,
)
def get_fund_deviations(fund_code: str, repository: RepositoryDep) -> DeviationSeriesResponse:
    fund = repository.get_fund(fund_code)
    if fund is None:
        raise HTTPException(status_code=404, detail="Fund not found")
    end_date = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    start_date = end_date - timedelta(days=365)
    return DeviationSeriesResponse(
        fund_code=fund_code,
        start_date=start_date,
        end_date=end_date,
        items=(
            repository.get_deviation_history(fund_code, start_date, end_date)
            if fund.trading_venue == "场内" else []
        ),
        generated_at=datetime.now(UTC),
    )


@app.put(
    f"{settings.api_prefix}/funds/{{fund_code}}/tags",
    response_model=FundTagResponse,
)
def update_fund_tags(
    fund_code: str,
    payload: FundTagUpdate,
    repository: RepositoryDep,
) -> FundTagResponse:
    tag_state = repository.set_fund_tags(
        fund_code,
        payload.tags,
        payload.holding_amount,
        payload.recurring_amount,
        payload.holding_cost,
    )
    if tag_state is None:
        raise HTTPException(status_code=404, detail="Fund not found")
    return FundTagResponse(fund_code=fund_code, **tag_state.model_dump())


@app.get(
    f"{settings.api_prefix}/content-options/{{option_type}}",
    response_model=ContentOptionList,
)
def list_content_options(
    option_type: ContentOptionType,
    repository: RepositoryDep,
) -> ContentOptionList:
    items = repository.list_content_option_items(option_type)
    return ContentOptionList(
        option_type=option_type,
        values=repository.list_content_options(option_type),
        items=items,
    )


@app.put(
    f"{settings.api_prefix}/content-options/{{option_type}}",
    response_model=ContentOptionList,
)
def update_content_options(
    option_type: ContentOptionType,
    payload: ContentOptionUpdate,
    repository: RepositoryDep,
) -> ContentOptionList:
    try:
        if payload.items is not None:
            items = repository.set_content_option_items(option_type, payload.items)
            values = [item.value for item in items]
        else:
            values = repository.set_content_options(option_type, payload.values or [])
            items = repository.list_content_option_items(option_type)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ContentOptionList(option_type=option_type, values=values, items=items)


@app.get(
    f"{settings.api_prefix}/notes",
    response_model=list[InvestmentNoteItem],
)
def list_investment_notes(
    repository: RepositoryDep,
    q: str | None = None,
    category: Literal["长期", "实时"] | None = None,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
) -> list[InvestmentNoteItem]:
    return repository.list_notes(query=q, category=category, year=year)


@app.post(
    f"{settings.api_prefix}/notes",
    response_model=InvestmentNoteItem,
    status_code=201,
)
def create_investment_note(
    payload: InvestmentNoteCreate,
    repository: RepositoryDep,
) -> InvestmentNoteItem:
    return repository.create_note(payload)


@app.put(
    f"{settings.api_prefix}/notes/{{note_id}}",
    response_model=InvestmentNoteItem,
)
def update_investment_note(
    note_id: int,
    payload: InvestmentNoteUpdate,
    repository: RepositoryDep,
) -> InvestmentNoteItem:
    note = repository.update_note(note_id, payload)
    if note is None:
        raise HTTPException(status_code=404, detail="Investment note not found")
    return note


@app.delete(f"{settings.api_prefix}/notes/{{note_id}}")
def delete_investment_note(
    note_id: int,
    repository: RepositoryDep,
) -> dict[str, bool]:
    if not repository.delete_note(note_id):
        raise HTTPException(status_code=404, detail="Investment note not found")
    return {"deleted": True}


@app.get(
    f"{settings.api_prefix}/knowledge",
    response_model=list[KnowledgeArticleItem],
)
def list_knowledge_articles(
    repository: RepositoryDep,
    q: str | None = None,
    category: str | None = None,
) -> list[KnowledgeArticleItem]:
    return repository.list_knowledge_articles(query=q, category=category)


@app.post(
    f"{settings.api_prefix}/knowledge",
    response_model=KnowledgeArticleItem,
    status_code=201,
)
def create_knowledge_article(
    payload: KnowledgeArticleCreate,
    repository: RepositoryDep,
) -> KnowledgeArticleItem:
    try:
        return repository.create_knowledge_article(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.put(
    f"{settings.api_prefix}/knowledge/order",
    response_model=list[KnowledgeArticleItem],
)
def reorder_knowledge_articles(
    payload: KnowledgeReorderRequest,
    repository: RepositoryDep,
) -> list[KnowledgeArticleItem]:
    try:
        return repository.reorder_knowledge_articles(payload)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.put(
    f"{settings.api_prefix}/knowledge/{{article_id}}",
    response_model=KnowledgeArticleItem,
)
def update_knowledge_article(
    article_id: int,
    payload: KnowledgeArticleUpdate,
    repository: RepositoryDep,
) -> KnowledgeArticleItem:
    try:
        article = repository.update_knowledge_article(article_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if article is None:
        raise HTTPException(status_code=404, detail="Knowledge article not found")
    return article


@app.delete(f"{settings.api_prefix}/knowledge/{{article_id}}")
def delete_knowledge_article(
    article_id: int,
    repository: RepositoryDep,
) -> dict[str, bool]:
    if not repository.delete_knowledge_article(article_id):
        raise HTTPException(status_code=404, detail="Knowledge article not found")
    return {"deleted": True}


@app.get(f"{settings.api_prefix}/assets", response_model=AssetDashboard)
def asset_dashboard(session: SessionDep, snapshot_id: int | None = None) -> AssetDashboard:
    try:
        return get_asset_dashboard(session, snapshot_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get(f"{settings.api_prefix}/assets/config", response_model=AssetConfigPayload)
def asset_config(session: SessionDep) -> AssetConfigPayload:
    return get_asset_config(session)


@app.put(f"{settings.api_prefix}/assets/config", response_model=AssetConfigPayload)
def update_asset_config(
    payload: AssetConfigPayload,
    session: SessionDep,
    preserve_missing: bool = False,
) -> AssetConfigPayload:
    try:
        return save_asset_config(session, payload, preserve_missing=preserve_missing)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail="账户或持仓名称不能重复") from exc


@app.post(f"{settings.api_prefix}/assets/snapshots", response_model=AssetDashboard)
def update_asset_snapshot(payload: AssetSnapshotPayload, session: SessionDep) -> AssetDashboard:
    try:
        return save_asset_snapshot(session, payload)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except IntegrityError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail="同一持仓不能重复添加") from exc


@app.get(f"{settings.api_prefix}/sync-tasks")
def get_sync_tasks() -> dict[str, object]:
    return sync_job_runner.snapshot()


@app.get(f"{settings.api_prefix}/sync-tasks/{{task}}/history")
def get_sync_task_history(task: SyncTaskKey) -> dict[str, object]:
    return {"items": sync_job_runner.history(task)}


@app.post(f"{settings.api_prefix}/sync-tasks/{{task}}", status_code=202)
def start_sync_task(task: SyncTaskKey) -> dict[str, object]:
    try:
        return sync_job_runner.start(task)
    except SyncJobBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get(
    f"{settings.api_prefix}/limit-notifications/settings",
    response_model=list[LimitNotificationConfig],
)
def all_limit_notification_configs(session: SessionDep) -> list[LimitNotificationConfig]:
    return list_limit_notification_configs(session)


@app.get(
    f"{settings.api_prefix}/limit-notifications/today",
    response_model=list[TodayNotification],
)
def today_limit_notifications(session: SessionDep) -> list[TodayNotification]:
    return list_today_notifications(session)


@app.put(
    f"{settings.api_prefix}/limit-notifications/settings",
    response_model=list[LimitNotificationConfig],
)
def update_all_limit_notification_configs(
    payload: list[LimitNotificationConfigUpdate],
    session: SessionDep,
) -> list[LimitNotificationConfig]:
    try:
        return save_limit_notification_configs(session, payload)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get(
    f"{settings.api_prefix}/limit-notifications",
    response_model=LimitNotificationConfig,
)
def limit_notification_config(
    session: SessionDep,
    scope: str | None = None,
) -> LimitNotificationConfig:
    try:
        return get_limit_notification_config(session, scope)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.put(
    f"{settings.api_prefix}/limit-notifications",
    response_model=LimitNotificationConfig,
)
def update_limit_notification_config(
    payload: LimitNotificationConfigUpdate,
    session: SessionDep,
) -> LimitNotificationConfig:
    try:
        return save_limit_notification_config(session, payload)
    except ValueError as exc:
        session.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post(f"{settings.api_prefix}/limit-notifications/test")
def test_limit_notification(payload: LimitNotificationTestRequest) -> dict[str, bool]:
    if not payload.wework_user_id.strip():
        raise HTTPException(status_code=422, detail="必须填写企业微信 userid")
    try:
        send_test_limit_notification(payload)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"测试消息发送失败：{exc}") from exc
    return {"sent": True}


@app.get("/{requested_path:path}", include_in_schema=False)
def frontend(requested_path: str) -> FileResponse:
    """Serve the production frontend and fall back to index.html for SPA routes."""
    if requested_path in DISABLED_DOCUMENTATION_PATHS:
        raise HTTPException(status_code=404, detail="Not found")
    if requested_path == settings.api_prefix.lstrip("/") or requested_path.startswith(
        f"{settings.api_prefix.lstrip('/')}/"
    ):
        raise HTTPException(status_code=404, detail="API route not found")

    dist_dir = FRONTEND_DIST_DIR.resolve()
    requested_file = (dist_dir / requested_path).resolve()
    if requested_path and requested_file.is_relative_to(dist_dir) and requested_file.is_file():
        response = FileResponse(requested_file)
        if requested_path.startswith("assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    index_file = dist_dir / "index.html"
    if index_file.is_file():
        return FileResponse(
            index_file,
            headers={"Cache-Control": "no-store, no-cache, must-revalidate"},
        )

    raise HTTPException(
        status_code=503,
        detail="Frontend build is missing; run `pnpm build` in frontend/.",
    )
