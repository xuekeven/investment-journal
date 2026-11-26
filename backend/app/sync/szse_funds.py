import argparse
import html
import logging
import re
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
from app.index_settings import allows, configured_keywords, get_index_settings, matches_keywords
from app.models import IndexCollectionConfig
from app.database_models import FundListing, FundProduct, FundShareClass, IndexDefinition
from app.sync_history import run_tracked_sync
from app.sync.csrc_funds import EID_DETAIL_URL, fetch_fund_detail, validate_fund_code
from app.sync.eid_disclosures import (
    PRODUCT_SUMMARY_LABEL,
    disclosure_documents,
    extract_pdf_text,
    parse_fee_rates as parse_disclosure_fee_rates,
    sync_fee_history,
)
from app.sync.sse_funds import ensure_index_master_data


SZSE_REPORT_URL = "https://www.szse.cn/api/report/ShowReport/data"
SZSE_SOURCE_URL = "https://www.szse.cn/www/market/product/list/etfList/index.html"
SZSE_ETF_CATALOG_ID = "1945"
SZSE_SEARCH_TERMS = ("沪深300", "中证500", "黄金", "上海金", "标普500", "纳指", "纳斯达克", "纳斯达克100", "QDII")
SZSE_SEARCH_TERMS_BY_FAMILY = {
    "csi-300": ("沪深300",),
    "csi-500": ("中证500",),
    "gold": ("黄金", "上海金"),
    "sp-500": ("标普500",),
    "nasdaq-100": ("纳指", "纳斯达克", "纳斯达克100"),
    "other-qdii": ("QDII",),
}


def configured_search_terms(config: IndexCollectionConfig) -> tuple[str, ...]:
    return tuple(dict.fromkeys(
        term
        for item in config.items if item.on_exchange
        for term in (configured_keywords(config, item.id) or SZSE_SEARCH_TERMS_BY_FAMILY.get(item.id, ()))
    ))
ASIA_SHANGHAI = ZoneInfo("Asia/Shanghai")
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SzseTarget:
    family_id: str
    definition_id: str
    benchmark_description: str
    investment_scopes: tuple[str, ...]
    quality_status: str


CSI_300_TARGET = SzseTarget(
    family_id="csi-300",
    definition_id="csi-300-price-cny",
    benchmark_description="沪深300指数（000300/399300）",
    investment_scopes=("境内",),
    quality_status="verified",
)
CSI_500_TARGET = SzseTarget(
    family_id="csi-500",
    definition_id="csi-500-price-cny",
    benchmark_description="中证500价格指数（000905/399905）",
    investment_scopes=("境内",),
    quality_status="verified",
)
SP_500_TARGET = SzseTarget(
    family_id="sp-500",
    definition_id="sp-500-net-return-cny",
    benchmark_description="标普500净总收益指数（SPXNTR，人民币折算口径待基金合同核验）",
    investment_scopes=("QDII",),
    quality_status="unavailable",
)
NASDAQ_100_TARGET = SzseTarget(
    family_id="nasdaq-100",
    definition_id="nasdaq-100-price-cny",
    benchmark_description="纳斯达克100价格指数（NDX，人民币折算口径待基金合同核验）",
    investment_scopes=("QDII",),
    quality_status="unavailable",
)
OTHER_QDII_TARGET = SzseTarget(
    family_id="other-qdii",
    definition_id="other-qdii-benchmark",
    benchmark_description="各基金跟踪指数或业绩比较基准以基金合同为准",
    investment_scopes=("QDII",),
    quality_status="unavailable",
)
GOLD_TARGET = SzseTarget(
    family_id="gold",
    definition_id="gold-spot-cny",
    benchmark_description="黄金现货合约价格（具体合约以基金合同为准）",
    investment_scopes=("境内",),
    quality_status="unavailable",
)

CSI_500_EXCLUDED_TOKENS = (
    "增强",
    "成长",
    "价值",
    "低波",
    "等权",
    "质量",
    "现金流",
    "信息",
)


def clean_report_value(value: Any) -> str:
    without_tags = re.sub(r"<[^>]+>", "", str(value or ""))
    return html.unescape(without_tags).strip()


def product_summary_url(detail_html: str) -> str | None:
    documents = disclosure_documents(
        detail_html,
        PRODUCT_SUMMARY_LABEL,
        base_url=EID_DETAIL_URL,
    )
    return documents[0].url if documents else None


def parse_fee_rates(pdf_content: bytes) -> dict[str, Decimal]:
    return parse_disclosure_fee_rates(extract_pdf_text(pdf_content))


def fetch_fee_rates(client: httpx.Client, ticker: str) -> tuple[dict[str, Decimal], str]:
    fund_id = validate_fund_code(client, ticker)
    detail_response = client.get(EID_DETAIL_URL, params={"fundId": fund_id})
    detail_response.raise_for_status()
    summary_url = product_summary_url(detail_response.text)
    if summary_url is None:
        raise RuntimeError(f"No fund product summary found for {ticker}")
    summary_response = client.get(summary_url)
    summary_response.raise_for_status()
    return parse_fee_rates(summary_response.content), summary_url


def sync_target_fees(
    session: Session,
    client: httpx.Client,
    tickers: list[str],
    collected_at: datetime,
) -> tuple[int, list[str]]:
    share_ids = dict(
        session.execute(
            select(FundShareClass.code, FundShareClass.id).where(
                FundShareClass.code.in_(tickers),
                FundShareClass.status == "active",
            )
        ).all()
    )
    synced = 0
    failures: list[str] = []
    for ticker in tickers:
        share_id = share_ids.get(ticker)
        if share_id is None:
            failures.append(f"{ticker}: active share class was not found after master-data sync")
            continue
        try:
            rates, source_url = fetch_fee_rates(client, ticker)
            with session.begin_nested():
                sync_fee_history(session, share_id, rates, collected_at, source_url)
            synced += 1
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            failures.append(f"{ticker}: {exc}")
    return synced, failures


def report_params(*, page: int, search_term: str) -> dict[str, str]:
    return {
        "SHOWTYPE": "JSON",
        "CATALOGID": SZSE_ETF_CATALOG_ID,
        "TABKEY": "tab1",
        "PAGENO": str(page),
        "txtQueryKeyAndJC": search_term,
    }


def fetch_report_page(
    client: httpx.Client, *, page: int, search_term: str
) -> dict[str, Any]:
    response = client.get(SZSE_REPORT_URL, params=report_params(page=page, search_term=search_term))
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list) or not payload:
        raise RuntimeError("SZSE ETF report returned an unexpected payload")
    report = payload[0]
    if report.get("error"):
        raise RuntimeError(f"SZSE ETF report error: {report['error']}")
    return report


def fetch_szse_funds(
    qdii_catalog: dict[str, str] | None = None,
    *, existing_tickers: set[str] | None = None,
    catalog_snapshot_date: date | None = None,
    catalog_source_url: str | None = None,
    config: IndexCollectionConfig | None = None,
) -> tuple[list[dict[str, str]], date]:
    rows_by_ticker: dict[str, dict[str, str]] = {}
    snapshot_dates: list[date] = []
    szse_available = True
    headers = {"Referer": SZSE_SOURCE_URL, "User-Agent": "investment-journal/0.1"}
    transport = httpx.HTTPTransport(retries=3)
    with httpx.Client(
        trust_env=False, timeout=30, headers=headers, transport=transport
    ) as client:
        search_terms = SZSE_SEARCH_TERMS if config is None else configured_search_terms(config)
        for search_term in search_terms:
            try:
                first = fetch_report_page(client, page=1, search_term=search_term)
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                if catalog_snapshot_date is None:
                    raise
                logger.warning("SZSE ETF search unavailable for %s: %s", search_term, exc)
                szse_available = False
                break
            metadata = first["metadata"]
            if metadata.get("subname"):
                snapshot_dates.append(date.fromisoformat(metadata["subname"]))
            page_count = int(metadata.get("pagecount") or 1)
            for page in range(1, page_count + 1):
                report = first if page == 1 else fetch_report_page(
                    client, page=page, search_term=search_term
                )
                scale_date_match = re.search(
                    r"(\d{4}-\d{2}-\d{2})",
                    str((report.get("metadata") or {}).get("cols", {}).get("dqgm", "")),
                )
                for raw_row in report.get("data") or []:
                    row = {
                        key: clean_report_value(raw_row.get(key))
                        for key in ("sys_key", "kzjcurl", "nhzs", "dqgm", "glrmc")
                    }
                    row["scale_date"] = scale_date_match.group(1) if scale_date_match else ""
                    if row["sys_key"]:
                        rows_by_ticker[row["sys_key"]] = row
        for code, name in sorted((qdii_catalog or {}).items()) if szse_available else ():
            if not code.startswith("159") or "ETF" not in name.upper() or code in rows_by_ticker:
                continue
            if config is not None and classify(
                {"sys_key": code, "kzjcurl": name, "nhzs": "", "source_date": "catalog"},
                qdii_catalog, config,
            ) is None:
                continue
            try:
                report = fetch_report_page(client, page=1, search_term=code)
            except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                logger.warning("SZSE QDII code lookup skipped %s: %s", code, exc)
                continue
            for raw_row in report.get("data") or []:
                row = {
                    key: clean_report_value(raw_row.get(key))
                    for key in ("sys_key", "kzjcurl", "nhzs", "dqgm", "glrmc")
                }
                row["scale_date"] = ""
                if row["sys_key"] == code:
                    rows_by_ticker[code] = row
        if catalog_snapshot_date is not None:
            for code, name in sorted((qdii_catalog or {}).items()):
                if (not code.startswith("159") or "ETF" not in name.upper()
                    or code in rows_by_ticker or code in (existing_tickers or set())):
                    continue
                if config is not None and classify(
                    {"sys_key": code, "kzjcurl": name, "nhzs": "", "source_date": "catalog"},
                    qdii_catalog, config,
                ) is None:
                    continue
                try:
                    fund_id = validate_fund_code(client, code)
                    detail = fetch_fund_detail(client, fund_id)
                    if detail.code != code:
                        raise ValueError(f"EID returned code {detail.code} for {code}")
                except (httpx.HTTPError, RuntimeError, ValueError) as exc:
                    logger.warning("CSRC QDII ETF fallback skipped %s: %s", code, exc)
                    continue
                rows_by_ticker[code] = {
                    "sys_key": code, "kzjcurl": detail.short_name,
                    "nhzs": "", "dqgm": "", "glrmc": detail.manager,
                    "scale_date": "", "source_url": catalog_source_url or EID_DETAIL_URL,
                    "source_date": catalog_snapshot_date.isoformat(),
                    "listing_quality": "unavailable",
                }
    if not snapshot_dates:
        if catalog_snapshot_date is None:
            raise RuntimeError("Neither SZSE ETF report nor CSRC QDII catalogue provided a snapshot date")
        return list(rows_by_ticker.values()), catalog_snapshot_date
    return list(rows_by_ticker.values()), max(snapshot_dates)


def classify(
    row: dict[str, str], qdii_catalog: dict[str, str] | None = None,
    config: IndexCollectionConfig | None = None,
) -> SzseTarget | None:
    target = _classify_unfiltered(row, qdii_catalog)
    if target is None or config is None:
        return target
    name = f"{row['kzjcurl']} {(qdii_catalog or {}).get(row['sys_key'], '')}"
    return target if allows(config, target.family_id, "场内") and matches_keywords(config, target.family_id, name) else None


def _classify_unfiltered(
    row: dict[str, str], qdii_catalog: dict[str, str] | None = None,
) -> SzseTarget | None:
    name = row["kzjcurl"]
    index_code = row["nhzs"].replace(" ", "").upper()
    if index_code.startswith(("000300", "399300")):
        if any(token in name for token in ("增强", "指增", "低波", "等权", "质量", "价值", "成长", "红利", "现金流", "策略")):
            return None
        return CSI_300_TARGET
    if index_code.startswith(("000905", "399905")):
        if any(token in name for token in CSI_500_EXCLUDED_TOKENS):
            return None
        return CSI_500_TARGET
    if (
        any(token in name for token in ("黄金ETF", "上海金ETF"))
        and not any(token in name for token in ("黄金股", "黄金股票", "黄金产业", "黄金矿", "黄金主题", "黄金基金"))
        and any(token in index_code for token in ("AU99", "AU999", "SHAU", "上海金", "黄金现货"))
    ):
        return GOLD_TARGET
    if index_code.startswith("SPXNTR"):
        return SP_500_TARGET
    if index_code == "NDX":
        return NASDAQ_100_TARGET
    if not index_code and row.get("source_date"):
        normalized_name = re.sub(r"[\s（）()]", "", (qdii_catalog or {}).get(row["sys_key"], name))
        if "纳斯达克100" in normalized_name:
            return NASDAQ_100_TARGET
        if "标普500" in normalized_name:
            return SP_500_TARGET
    if "QDII" in name.upper() or row["sys_key"] in (qdii_catalog or {}):
        return OTHER_QDII_TARGET
    return None


def ensure_szse_index_definitions(session: Session, source_time: datetime) -> None:
    ensure_index_master_data(session, source_time, source_url=SZSE_SOURCE_URL)
    values = {
        "id": "sp-500-net-return-cny",
        "family_id": "sp-500",
        "name": "标普500净总收益指数人民币折算口径",
        "short_name": "标普500净收益",
        "provider": "S&P Dow Jones Indices",
        "region": "美国",
        "currency": "人民币",
        "index_code": "SPXNTR",
        "benchmark_type": "净收益指数",
        "fx_adjustment": "人民币折算；具体基金合同口径仍需逐只核验",
        "exact_benchmark": "标普500净总收益指数（SPXNTR，人民币折算口径待逐只合同核验）",
        "source_url": SZSE_SOURCE_URL,
        "source_time": source_time,
        "effective_from": source_time,
        "collected_at": datetime.now(UTC),
        "quality_status": "unavailable",
    }
    statement = insert(IndexDefinition).values(**values)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[IndexDefinition.id],
            set_={
                key: value
                for key, value in values.items()
                if key not in {"id", "collected_at"}
            },
        )
    )


def sync_rows(
    session: Session, rows: list[dict[str, str]], source_time: datetime,
    qdii_catalog: dict[str, str] | None = None,
    config: IndexCollectionConfig | None = None,
) -> int:
    config = config or get_index_settings(session)
    collected_at = datetime.now(UTC)
    synced = 0
    for row in rows:
        target = classify(row, qdii_catalog, config)
        if target is None:
            continue
        ticker = row["sys_key"]
        row_source_time = (
            datetime.combine(date.fromisoformat(row["source_date"]), time.min, tzinfo=ASIA_SHANGHAI)
            if row.get("source_date") else source_time
        )
        row_source_url = row.get("source_url", SZSE_SOURCE_URL)
        canonical_code = f"szse:{ticker}"
        product_values = {
            "name": row["kzjcurl"],
            "fund_company": row["glrmc"] or "待核验",
            "product_structure": "ETF",
            "trading_venue": "仅场内",
            "investment_scopes": list(target.investment_scopes),
            "tracking_method": "被动指数",
            "exact_benchmark_id": target.definition_id,
            "benchmark_description": target.benchmark_description,
            "source_url": row_source_url,
            "source_time": row_source_time,
            "effective_from": row_source_time,
            "collected_at": collected_at,
            "quality_status": target.quality_status,
        }
        product_statement = insert(FundProduct).values(
            canonical_code=canonical_code, **product_values
        )
        session.execute(
            product_statement.on_conflict_do_update(
                constraint="uq_fund_product_canonical_code",
                set_={**product_values, "updated_at": collected_at},
            )
        )
        product_id = session.scalar(
            select(FundProduct.id).where(FundProduct.canonical_code == canonical_code)
        )
        if product_id is None:
            raise RuntimeError(f"Product upsert failed for {ticker}")

        share_values = {
            "fund_product_id": product_id,
            "display_name": row["kzjcurl"],
            "currency": "人民币",
            "source_url": row_source_url,
            "source_time": row_source_time,
            "effective_from": row_source_time,
            "collected_at": collected_at,
            "quality_status": target.quality_status,
        }
        share_statement = insert(FundShareClass).values(code=ticker, **share_values)
        session.execute(
            share_statement.on_conflict_do_update(
                index_elements=[FundShareClass.code],
                set_={**share_values, "updated_at": collected_at},
            )
        )
        share_id = session.scalar(
            select(FundShareClass.id).where(FundShareClass.code == ticker)
        )
        if share_id is None:
            raise RuntimeError(f"Share upsert failed for {ticker}")

        listing_values = {
            "fund_share_class_id": share_id,
            "listing_name": row["kzjcurl"],
            "source_url": row_source_url,
            "source_time": row_source_time,
            "effective_from": row_source_time,
            "collected_at": collected_at,
            "quality_status": row.get("listing_quality", "verified"),
        }
        listing_statement = insert(FundListing).values(
            exchange="深交所", ticker=ticker, **listing_values
        )
        session.execute(
            listing_statement.on_conflict_do_update(
                constraint="uq_fund_listing_exchange_ticker",
                set_={**listing_values, "updated_at": collected_at},
            )
        )
        synced += 1
    return synced


def run_sync(*, dry_run: bool = False) -> tuple[date, int]:
    from app.sync.qdii_catalog import fetch_qdii_catalog

    with get_session_factory()() as lookup_session:
        config = get_index_settings(lookup_session)
    if not any(item.on_exchange for item in config.items):
        return datetime.now(ASIA_SHANGHAI).date(), 0
    catalog = None
    if any(allows(config, family_id, "场内") for family_id in ("sp-500", "nasdaq-100", "other-qdii")):
        try:
            catalog = fetch_qdii_catalog()
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            logger.warning("CSRC QDII identity lookup unavailable: %s", exc)
    qdii_catalog = catalog.names if catalog else {}
    with get_session_factory()() as lookup_session:
        existing_tickers = set(lookup_session.scalars(
            select(FundShareClass.code).where(FundShareClass.code.in_(qdii_catalog))
        ))
    rows, snapshot_date = fetch_szse_funds(
        qdii_catalog,
        existing_tickers=existing_tickers,
        catalog_snapshot_date=catalog.snapshot_date if catalog else None,
        catalog_source_url=catalog.source_url if catalog else None,
        config=config,
    )
    source_time = datetime.combine(snapshot_date, time.min, tzinfo=ASIA_SHANGHAI)
    target_tickers = [row["sys_key"] for row in rows if classify(row, qdii_catalog, config) is not None]
    headers = {"User-Agent": "investment-journal/0.1"}
    transport = httpx.HTTPTransport(retries=2)
    with get_session_factory()() as session, httpx.Client(
        timeout=httpx.Timeout(30, connect=10),
        headers=headers,
        transport=transport,
    ) as client:
        ensure_szse_index_definitions(session, source_time)
        count = sync_rows(session, rows, source_time, qdii_catalog, config)
        fee_count, fee_failures = sync_target_fees(
            session, client, target_tickers, datetime.now(UTC)
        )
        for failure in fee_failures:
            logger.warning("SZSE script C fee sync warning: %s", failure)
        if dry_run:
            session.rollback()
        else:
            session.commit()
    logger.info("SZSE script C fee sync completed for %s funds", fee_count)
    return snapshot_date, count


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync target ETFs from the SZSE official list")
    parser.add_argument("--dry-run", action="store_true", help="validate without committing")
    args = parser.parse_args()
    snapshot_date, count = run_sync(dry_run=args.dry_run)
    action = "validated" if args.dry_run else "synced"
    print(f"SZSE target ETF rows {action}: {count} for {snapshot_date.isoformat()}")


if __name__ == "__main__":
    run_tracked_sync("C", main)
