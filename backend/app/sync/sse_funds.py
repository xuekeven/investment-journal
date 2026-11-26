import argparse
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.database import get_session_factory
from app.index_settings import allows, get_index_settings, matches_keywords
from app.models import IndexCollectionConfig
from app.database_models import (
    FundListing,
    FundProduct,
    FundShareClass,
    IndexDefinition,
    IndexFamily,
    NavDaily,
)
from app.sync_history import run_tracked_sync
from app.sync.eid_disclosures import (
    fetch_latest_product_summary_rates,
    sync_fee_history,
)


SSE_LIST_URL = "https://query.sse.com.cn/commonQuery.do"
SSE_SOURCE_URL = "https://etf.sse.com.cn/fundlist/"
SSE_FUND_BASE_INFO_SQL_ID = "COMMON_JJZWZ_JJLB_JJXQ_JBXX_C"
SSE_USER_AGENT = "investment-journal/0.1"
ASIA_SHANGHAI = ZoneInfo("Asia/Shanghai")
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TargetIndex:
    family_id: str
    definition_id: str
    official_names: tuple[str, ...]
    excluded_name_tokens: tuple[str, ...] = ()
    investment_scopes: tuple[str, ...] = ("境内",)


@dataclass(frozen=True)
class SseNavRecord:
    code: str
    nav_date: date
    unit_nav: Decimal


TARGETS = (
    TargetIndex(
        family_id="csi-300",
        definition_id="csi-300-price-cny",
        official_names=("沪深300指数",),
        excluded_name_tokens=("增强", "指增", "低波", "等权", "质量", "价值", "成长", "红利", "现金流", "策略"),
    ),
    TargetIndex(
        family_id="csi-500",
        definition_id="csi-500-price-cny",
        official_names=("中证小盘500指数", "中证500指数"),
        excluded_name_tokens=("增强", "低波", "等权", "质量", "价值", "成长", "现金流", "信息"),
    ),
    TargetIndex(
        family_id="sp-500",
        definition_id="sp-500-price-cny",
        official_names=("标准普尔500指数", "标普500指数"),
        investment_scopes=("QDII",),
    ),
    TargetIndex(
        family_id="nasdaq-100",
        definition_id="nasdaq-100-price-cny",
        official_names=("纳斯达克100指数", "纳斯达克-100指数"),
        investment_scopes=("QDII",),
    ),
)

OTHER_QDII = TargetIndex(
    family_id="other-qdii",
    definition_id="other-qdii-benchmark",
    official_names=(),
    investment_scopes=("QDII",),
)


def sse_detail_url(fund_code: str, category: str | None = None) -> str:
    url = (
        "https://etf.sse.com.cn/fundlist/funddetail/index.shtml"
        f"?code={fund_code}"
    )
    return f"{url}&category={category}" if category else url


def fetch_sse_funds() -> list[dict[str, Any]]:
    params = {
        "isPagination": "true",
        "sqlId": "COMMON_JJZWZ_JJLB_L",
        "pageHelp.pageSize": "2000",
        "pageHelp.pageNo": "1",
        "pageHelp.beginPage": "1",
        "pageHelp.endPage": "1",
        "CATEGORY": "F000",
        "type": "inParams",
    }
    with httpx.Client(trust_env=False, timeout=30) as client:
        response = client.get(
            SSE_LIST_URL,
            params=params,
            headers={"Referer": SSE_SOURCE_URL, "User-Agent": SSE_USER_AGENT},
        )
        response.raise_for_status()
        payload = response.json()
    rows = payload.get("result")
    if not isinstance(rows, list):
        raise RuntimeError("SSE response did not contain a fund list")
    return rows


def classify(
    row: dict[str, Any], qdii_catalog: dict[str, str] | None = None,
    config: IndexCollectionConfig | None = None,
) -> TargetIndex | None:
    index_name = str(row.get("INDEX_NAME") or "").strip()
    display_name = " ".join(
        str(row.get(key) or "")
        for key in ("FUND_ABBR", "FUND_EXPANSION_ABBR", "INDEX_NAME")
    )
    for target in TARGETS:
        if index_name not in target.official_names:
            continue
        if any(token in display_name for token in target.excluded_name_tokens):
            continue
        if config is None or (allows(config, target.family_id, "场内") and matches_keywords(config, target.family_id, display_name)):
            return target
        return None
    code = str(row.get("FUND_CODE") or "").strip()
    normalized_name = display_name.replace(" ", "").upper()
    if (
        code.startswith("518")
        and "ETF" in normalized_name
        and not any(token in normalized_name for token in ("黄金股", "黄金股票", "黄金产业", "黄金矿", "黄金主题"))
        and any(token in normalized_name for token in ("黄金", "上海金", "金ETF"))
    ):
        return GOLD_TARGET if config is None or (allows(config, "gold", "场内") and matches_keywords(config, "gold", display_name)) else None
    catalog_name = (qdii_catalog or {}).get(code, "")
    if (
        "QDII" in display_name.upper() or catalog_name
    ) and "ETF" in f"{display_name} {catalog_name}".upper() and "LOF" not in catalog_name.upper():
        return OTHER_QDII if config is None or (allows(config, "other-qdii", "场内") and matches_keywords(config, "other-qdii", f"{display_name} {catalog_name}")) else None
    return None


GOLD_TARGET = TargetIndex(
    family_id="gold",
    definition_id="gold-spot-cny",
    official_names=(),
)


def ensure_index_master_data(
    session: Session, collected_at: datetime, *, source_url: str = SSE_SOURCE_URL
) -> None:
    families = (
        {
            "id": "csi-300", "name": "沪深300指数", "short_name": "沪深300",
            "region": "中国内地", "currency": "人民币",
        },
        {
            "id": "csi-500", "name": "中证500指数", "short_name": "中证500",
            "region": "中国内地", "currency": "人民币",
        },
        {
            "id": "gold", "name": "黄金现货", "short_name": "黄金",
            "region": "中国内地", "currency": "人民币",
        },
        {
            "id": "sp-500", "name": "S&P 500 Index", "short_name": "标普500",
            "region": "美国", "currency": "美元",
        },
        {
            "id": "nasdaq-100", "name": "Nasdaq-100 Index", "short_name": "纳斯达克100",
            "region": "美国", "currency": "美元",
        },
        {
            "id": "other-qdii", "name": "其他QDII基金", "short_name": "其他QDII",
            "region": "境外", "currency": "多币种",
        },
    )
    for item in families:
        statement = insert(IndexFamily).values(
            **item,
            quality_status="verified",
            source_url=source_url,
            source_time=collected_at,
            collected_at=collected_at,
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[IndexFamily.id],
                set_={**item, "updated_at": collected_at},
            )
        )

    definitions = (
        {
            "id": "csi-300-price-cny", "family_id": "csi-300", "name": "沪深300价格指数",
            "short_name": "沪深300", "provider": "中证指数有限公司", "region": "中国内地",
            "currency": "人民币", "index_code": "000300/399300", "benchmark_type": "价格指数",
            "exact_benchmark": "沪深300指数（000300/399300）",
        },
        {
            "id": "csi-500-price-cny", "family_id": "csi-500", "name": "中证500价格指数",
            "short_name": "中证500", "provider": "中证指数有限公司", "region": "中国内地",
            "currency": "人民币", "index_code": "000905/399905", "benchmark_type": "价格指数",
            "exact_benchmark": "中证500价格指数（000905/399905）",
        },
        {
            "id": "gold-spot-cny", "family_id": "gold", "name": "黄金现货合约价格",
            "short_name": "黄金", "provider": "上海黄金交易所", "region": "中国内地",
            "currency": "人民币", "index_code": None, "benchmark_type": "自定义业绩基准",
            "exact_benchmark": "黄金现货合约价格（具体合约以基金合同为准）",
        },
        {
            "id": "sp-500-price-cny", "family_id": "sp-500", "name": "标普500价格指数人民币折算口径",
            "short_name": "标普500", "provider": "S&P Dow Jones Indices", "region": "美国",
            "currency": "人民币", "index_code": "SPX", "benchmark_type": "价格指数",
            "fx_adjustment": "人民币折算；具体基金合同口径仍需逐只核验",
            "exact_benchmark": "标普500价格指数（人民币折算，待逐只合同核验）",
        },
        {
            "id": "nasdaq-100-price-cny", "family_id": "nasdaq-100", "name": "纳斯达克100价格指数人民币折算口径",
            "short_name": "纳斯达克100", "provider": "Nasdaq", "region": "美国",
            "currency": "人民币", "index_code": "NDX", "benchmark_type": "价格指数",
            "fx_adjustment": "人民币折算；具体基金合同口径仍需逐只核验",
            "exact_benchmark": "纳斯达克100价格指数（人民币折算，待逐只合同核验）",
        },
        {
            "id": "other-qdii-benchmark", "family_id": "other-qdii", "name": "其他QDII基金业绩比较基准",
            "short_name": "其他QDII", "provider": None, "region": "境外",
            "currency": "多币种", "index_code": None, "benchmark_type": "自定义业绩基准",
            "exact_benchmark": "各基金跟踪指数或业绩比较基准以基金合同为准",
        },
    )
    for item in definitions:
        statement = insert(IndexDefinition).values(
            **item,
            quality_status="verified" if item["family_id"] in {"csi-300", "csi-500"} else "unavailable",
            source_url=source_url,
            source_time=collected_at,
            collected_at=collected_at,
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[IndexDefinition.id],
                set_={**item, "updated_at": collected_at},
            )
        )


def sync_nav_daily(
    session: Session,
    share_id: int,
    record: SseNavRecord,
    collected_at: datetime,
    source_url: str,
) -> None:
    business_time = datetime.combine(
        record.nav_date, time.min, tzinfo=ASIA_SHANGHAI
    )
    values = {
        "unit_nav": record.unit_nav,
        "accumulated_nav": None,
        "source_url": source_url,
        "source_time": business_time,
        "effective_from": business_time,
        "collected_at": collected_at,
        "quality_status": "verified",
    }
    statement = insert(NavDaily).values(
        fund_share_class_id=share_id,
        nav_date=record.nav_date,
        **values,
    )
    session.execute(
        statement.on_conflict_do_update(
            constraint="uq_nav_daily_share_date",
            set_=values,
        )
    )


def sync_rows(
    session: Session,
    rows: list[dict[str, Any]],
    collected_at: datetime,
    qdii_catalog: dict[str, str] | None = None,
    config: IndexCollectionConfig | None = None,
) -> int:
    config = config or get_index_settings(session)
    synced = 0
    for row in rows:
        target = classify(row, qdii_catalog, config)
        if target is None:
            continue
        ticker = str(row["FUND_CODE"])
        display_name = str(row.get("FUND_EXPANSION_ABBR") or row.get("FUND_ABBR") or ticker)
        company = str(row.get("COMPANY_NAME") or "待核验")
        listing_date = date.fromisoformat(str(row["LISTING_DATE"])) if row.get("LISTING_DATE") else None
        quality = "verified" if target.family_id in {"csi-300", "csi-500"} else "unavailable"
        detail_url = sse_detail_url(ticker, str(row.get("CATEGORY") or ""))

        product_statement = insert(FundProduct).values(
            canonical_code=f"sse:{ticker}",
            name=display_name,
            fund_company=company,
            product_structure="ETF",
            trading_venue="仅场内",
            investment_scopes=list(target.investment_scopes),
            tracking_method="被动指数",
            exact_benchmark_id=target.definition_id,
            benchmark_description=(
                target.official_names[0] if target.family_id in {"csi-300", "csi-500"}
                else "黄金现货合约价格（具体合约以基金合同为准）" if target.family_id == "gold"
                else f"{row.get('INDEX_NAME')}（人民币折算口径待基金合同核验）"
            ),
            source_url=SSE_SOURCE_URL,
            source_time=collected_at,
            collected_at=collected_at,
            quality_status=quality,
        )
        session.execute(
            product_statement.on_conflict_do_update(
                constraint="uq_fund_product_canonical_code",
                set_={
                    "name": display_name,
                    "fund_company": company,
                    "exact_benchmark_id": target.definition_id,
                    "source_url": SSE_SOURCE_URL,
                    "source_time": collected_at,
                    "collected_at": collected_at,
                    "updated_at": collected_at,
                },
            )
        )
        product_id = session.scalar(
            select(FundProduct.id).where(FundProduct.canonical_code == f"sse:{ticker}")
        )
        if product_id is None:
            raise RuntimeError(f"Product upsert failed for {ticker}")

        share_statement = insert(FundShareClass).values(
            fund_product_id=product_id,
            code=ticker,
            display_name=display_name,
            currency="人民币",
            inception_date=listing_date,
            source_url=SSE_SOURCE_URL,
            source_time=collected_at,
            collected_at=collected_at,
            quality_status=quality,
        )
        session.execute(
            share_statement.on_conflict_do_update(
                index_elements=[FundShareClass.code],
                set_={
                    "fund_product_id": product_id,
                    "display_name": display_name,
                    "source_url": SSE_SOURCE_URL,
                    "source_time": collected_at,
                    "collected_at": collected_at,
                    "updated_at": collected_at,
                },
            )
        )
        share_id = session.scalar(
            select(FundShareClass.id).where(FundShareClass.code == ticker)
        )
        if share_id is None:
            raise RuntimeError(f"Share upsert failed for {ticker}")

        listing_statement = insert(FundListing).values(
            fund_share_class_id=share_id,
            exchange="上交所",
            ticker=ticker,
            listing_name=str(row.get("FUND_ABBR") or display_name),
            listing_date=listing_date,
            source_url=detail_url,
            source_time=collected_at,
            collected_at=collected_at,
            quality_status="verified",
        )
        session.execute(
            listing_statement.on_conflict_do_update(
                constraint="uq_fund_listing_exchange_ticker",
                set_={
                    "fund_share_class_id": share_id,
                    "listing_name": str(row.get("FUND_ABBR") or display_name),
                    "listing_date": listing_date,
                    "source_url": detail_url,
                    "source_time": collected_at,
                    "collected_at": collected_at,
                    "updated_at": collected_at,
                },
            )
        )

        synced += 1
    return synced


def sync_target_fees(
    session: Session,
    client: httpx.Client,
    rows: list[dict[str, Any]],
    collected_at: datetime,
    qdii_catalog: dict[str, str] | None = None,
    config: IndexCollectionConfig | None = None,
) -> tuple[int, list[str]]:
    config = config or get_index_settings(session)
    synced = 0
    failures: list[str] = []
    for row in rows:
        if classify(row, qdii_catalog, config) is None or not row.get("FUND_CODE"):
            continue
        code = str(row["FUND_CODE"])
        share_id = session.scalar(
            select(FundShareClass.id).where(FundShareClass.code == code)
        )
        if share_id is None:
            failures.append(f"{code}: active share class was not found")
            continue
        try:
            rates, source_url = fetch_latest_product_summary_rates(client, code)
            with session.begin_nested():
                sync_fee_history(
                    session,
                    share_id,
                    rates,
                    collected_at,
                    source_url,
                )
            synced += 1
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            failures.append(f"{code}: {exc}")
    return synced, failures


def run_sync(*, dry_run: bool = False) -> int:
    collected_at = datetime.now(UTC)
    with get_session_factory()() as settings_session:
        config = get_index_settings(settings_session)
    if not any(item.on_exchange for item in config.items):
        return 0
    rows = fetch_sse_funds()
    from app.sync.qdii_catalog import fetch_qdii_catalog_names

    qdii_catalog = {}
    if allows(config, "other-qdii", "场内"):
        try:
            qdii_catalog = fetch_qdii_catalog_names()
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            logger.warning("CSRC QDII identity lookup unavailable: %s", exc)
    with get_session_factory()() as session, httpx.Client(
        trust_env=False,
        timeout=httpx.Timeout(30, connect=10),
        headers={"User-Agent": SSE_USER_AGENT},
    ) as client:
        ensure_index_master_data(session, collected_at)
        count = sync_rows(session, rows, collected_at, qdii_catalog, config)
        fee_count, fee_failures = sync_target_fees(
            session,
            client,
            rows,
            collected_at,
            qdii_catalog,
            config,
        )
        logger.info("SSE weekly fee sync updated %s shares", fee_count)
        for failure in fee_failures:
            logger.warning("SSE weekly fee sync skipped %s", failure)
        if dry_run:
            session.rollback()
        else:
            session.commit()
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync target ETFs from the SSE official fund list")
    parser.add_argument("--dry-run", action="store_true", help="validate without committing")
    args = parser.parse_args()
    count = run_sync(dry_run=args.dry_run)
    print(f"SSE target ETF rows {'validated' if args.dry_run else 'synced'}: {count}")


if __name__ == "__main__":
    run_tracked_sync("A", main)
