from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import app.sync.sse_funds as sse_funds

from app.sync.sse_funds import (
    classify,
    sse_detail_url,
    sync_target_fees,
)


def row(index_name: str, display_name: str) -> dict[str, str]:
    return {
        "INDEX_NAME": index_name,
        "FUND_ABBR": display_name,
        "FUND_EXPANSION_ABBR": display_name,
    }


def test_classifies_exact_csi_500_etf() -> None:
    target = classify(row("中证小盘500指数", "中证500ETF南方"))
    assert target is not None
    assert target.family_id == "csi-500"


def test_classifies_csi_300_etf_without_variants() -> None:
    assert classify(row("沪深300指数", "沪深300ETF华泰柏瑞")).family_id == "csi-300"
    assert classify(row("沪深300低波动指数", "沪深300低波ETF")) is None


def test_classifies_physical_gold_but_not_gold_stocks() -> None:
    assert classify({**row("-", "黄金ETF华安"), "FUND_CODE": "518880"}).family_id == "gold"
    assert classify({**row("-", "上海金ETF建信"), "FUND_CODE": "518860"}).family_id == "gold"
    assert classify({**row("-", "金ETF富国"), "FUND_CODE": "518680"}).family_id == "gold"
    assert classify({**row("中证沪深港黄金产业股票指数", "黄金股ETF华夏"), "FUND_CODE": "517520"}) is None


def test_excludes_csi_500_enhanced_and_variant_indices() -> None:
    assert classify(row("中证小盘500指数", "中证500增强ETF南方")) is None
    assert classify(row("中证500等权重指数", "500等权ETF前海开源")) is None


def test_classifies_us_index_etfs() -> None:
    assert classify(row("标准普尔500指数", "标普500ETF博时")).family_id == "sp-500"
    assert classify(row("纳斯达克100指数", "纳指ETF国泰")).family_id == "nasdaq-100"


def test_classifies_other_qdii_etf() -> None:
    assert classify(row("恒生科技指数", "恒生科技ETF(QDII)")).family_id == "other-qdii"
    unlabeled = {**row("恒生科技指数", "恒生科技ETF"), "FUND_CODE": "513010"}
    assert classify(unlabeled, {"513010": "易方达恒生科技ETF（QDII）"}).family_id == "other-qdii"
    lof = {**row("全球半导体指数", "全球半导体基金"), "FUND_CODE": "501225"}
    assert classify(lof, {"501225": "全球半导体股票（QDII-LOF）"}) is None


def test_builds_sse_detail_url_with_category() -> None:
    assert sse_detail_url("510500", "F112") == (
        "https://etf.sse.com.cn/fundlist/funddetail/index.shtml"
        "?code=510500&category=F112"
    )


def test_weekly_sse_sync_reads_fee_rates_from_product_summary(monkeypatch) -> None:
    session = MagicMock()
    session.scalar.return_value = 42
    client = MagicMock()
    collected_at = datetime(2026, 9, 1, tzinfo=UTC)
    rates = {
        "management": Decimal("0.60"),
        "custody": Decimal("0.20"),
        "comprehensive_operating": Decimal("0.80"),
    }
    fetch_rates = MagicMock(
        return_value=(rates, "https://example.test/product-summary.pdf")
    )
    sync_rates = MagicMock()
    monkeypatch.setattr(
        sse_funds,
        "fetch_latest_product_summary_rates",
        fetch_rates,
    )
    monkeypatch.setattr(sse_funds, "sync_fee_history", sync_rates)

    count, failures = sync_target_fees(
        session,
        client,
        [
            {
                **row("标准普尔500指数", "标普500ETF博时"),
                "FUND_CODE": "513500",
            }
        ],
        collected_at,
    )

    assert count == 1
    assert failures == []
    fetch_rates.assert_called_once_with(client, "513500")
    sync_rates.assert_called_once_with(
        session,
        42,
        rates,
        collected_at,
        "https://example.test/product-summary.pdf",
    )
