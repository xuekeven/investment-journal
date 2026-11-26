from contextlib import nullcontext
from datetime import date
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database_models import IndexCollectionSetting
from app.index_settings import allows, get_index_settings, matches_keywords, save_index_settings
from app.sync import csrc_funds, sse_details, sse_funds, szse_details, szse_funds
from app.sync.csrc_funds import classify_product
from app.sync.sse_funds import classify as classify_sse


def test_default_order_and_collection_ranges() -> None:
    config = get_index_settings()
    assert [item.id for item in config.items] == [
        "csi-300", "csi-500", "gold", "sp-500", "nasdaq-100", "other-qdii",
    ]
    assert allows(config, "gold", "场内")
    assert allows(config, "gold", "场外")


def test_off_exchange_gold_feeder_excludes_gold_stocks() -> None:
    config = get_index_settings()
    assert classify_product("某基金黄金ETF联接A", config)[0].family_id == "gold"
    assert classify_product("某基金黄金股ETF联接A", config) is None
    assert classify_product("某基金沪深300ETF联接A", config)[0].family_id == "csi-300"


def test_collection_switch_and_keyword_filter() -> None:
    config = get_index_settings()
    config.items[0].off_exchange = False
    assert classify_product("某基金沪深300指数A", config) is None
    config.items[0].off_exchange = True
    config.items[0].keywords = "只匹配这个名称"
    assert classify_product("某基金沪深300指数A", config) is None
    assert not matches_keywords(config, "csi-300", "沪深300ETF")
    config.items[0].on_exchange = False
    assert classify_sse({"FUND_CODE": "510300", "FUND_ABBR": "沪深300ETF", "INDEX_NAME": "沪深300指数"}, config=config) is None


def test_settings_are_saved_in_order() -> None:
    engine = create_engine("sqlite://")
    IndexCollectionSetting.__table__.create(engine)
    with Session(engine) as session:
        config = get_index_settings(session)
        config.items[0], config.items[1] = config.items[1], config.items[0]
        config.items[0].off_exchange = False
        config.items[0].keywords = "500ETF"
        saved = save_index_settings(session, config)
        assert [item.id for item in saved.items[:2]] == ["csi-500", "csi-300"]
    with Session(engine) as session:
        reloaded = get_index_settings(session)
        assert not reloaded.items[0].off_exchange
        assert reloaded.items[0].keywords == "500ETF"


def test_unknown_category_is_not_collected() -> None:
    config = get_index_settings()
    assert not allows(config, "not-configured", "场内")
    assert not matches_keywords(config, "not-configured", "任何基金")


def test_szse_search_uses_only_enabled_categories_and_configured_keywords() -> None:
    config = get_index_settings()
    for item in config.items:
        item.on_exchange = item.id == "gold"
    next(item for item in config.items if item.id == "gold").keywords = "黄金ETF，上海金ETF"
    assert szse_funds.configured_search_terms(config) == ("黄金ETF", "上海金ETF")


def test_disabled_venue_skips_external_reads(monkeypatch) -> None:
    config = get_index_settings()
    for item in config.items:
        item.on_exchange = False

    def no_external_read(*args, **kwargs):
        raise AssertionError("Disabled collection must not read an external source")

    for module in (sse_funds, sse_details, szse_funds, szse_details, csrc_funds):
        monkeypatch.setattr(module, "get_session_factory", lambda: lambda: nullcontext(object()))
        monkeypatch.setattr(module, "get_index_settings", lambda session: config)
    monkeypatch.setattr(sse_funds, "fetch_sse_funds", no_external_read)
    monkeypatch.setattr(szse_funds, "fetch_szse_funds", no_external_read)
    monkeypatch.setattr(szse_details, "fetch_szse_funds", no_external_read)
    monkeypatch.setattr(csrc_funds, "fetch_product_index", no_external_read)
    monkeypatch.setattr(csrc_funds, "fetch_max_valuation_date", no_external_read)

    assert sse_funds.run_sync() == 0
    assert sse_details.run_sync() == (0, [])
    assert szse_funds.run_sync()[1] == 0
    assert szse_details.run_sync().funds == 0
    for item in config.items:
        item.on_exchange = True
        item.off_exchange = False
    assert csrc_funds.run_sync().products == 0
    assert csrc_funds.run_details_sync().products == 0


def test_detail_scripts_filter_keywords_before_external_reads(monkeypatch) -> None:
    config = get_index_settings()
    next(item for item in config.items if item.id == "csi-300").keywords = "指定关键词"

    class StoredSession:
        def execute(self, statement):
            return self

        def all(self):
            return [SimpleNamespace(
                family_id="csi-300",
                product_name="沪深300ETF",
                index_name="沪深300价格指数",
            )]

    def no_external_read(*args, **kwargs):
        raise AssertionError("Nonmatching fund must not be fetched")

    for module in (sse_details, szse_details):
        monkeypatch.setattr(module, "get_session_factory", lambda: lambda: nullcontext(StoredSession()))
        monkeypatch.setattr(module, "get_index_settings", lambda session: config)
    monkeypatch.setattr(sse_details, "fetch_detail_info", no_external_read)
    monkeypatch.setattr(szse_details, "fetch_szse_funds", no_external_read)

    assert sse_details.run_sync(family_id="csi-300") == (0, [])
    assert szse_details.run_sync(family_id="csi-300").funds == 0


def test_off_exchange_details_filter_keywords_before_fund_request(monkeypatch) -> None:
    config = get_index_settings()
    next(item for item in config.items if item.id == "csi-300").keywords = "指定关键词"
    product = SimpleNamespace(exact_benchmark_id="csi-300-price-cny", name="沪深300指数基金")

    class StoredSession:
        def scalars(self, statement):
            return [product]

        def execute(self, statement):
            return []

    def no_fund_request(*args, **kwargs):
        raise AssertionError("Nonmatching off-exchange fund must not be fetched")

    monkeypatch.setattr(csrc_funds, "get_session_factory", lambda: lambda: nullcontext(StoredSession()))
    monkeypatch.setattr(csrc_funds, "get_index_settings", lambda session: config)
    monkeypatch.setattr(csrc_funds, "fetch_max_valuation_date", lambda client: date(2026, 11, 26))
    monkeypatch.setattr(csrc_funds, "fetch_fund_detail_document", no_fund_request)

    assert csrc_funds.run_details_sync(nav_only=True).products == 0
