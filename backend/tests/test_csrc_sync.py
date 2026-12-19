from datetime import UTC, date, datetime
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from zoneinfo import ZoneInfo
import json
import sys
from urllib.parse import unquote

from openpyxl import Workbook

from app.sync import csrc_details, csrc_funds
from app.sync.csrc_funds import (
    NavRecord,
    ScaleRecord,
    classify_product,
    current_announcement_shares,
    current_product_share_codes,
    discover_subscription_shares,
    DisclosureDocument,
    disclosure_documents,
    discovery_name,
    extract_index_download_url,
    fetch_nav_records,
    fund_detail_url,
    is_exchange_traded_summary,
    manager_company_identity,
    merge_summary_share,
    nav_query_data,
    parse_fund_detail,
    parse_nav_rows,
    parse_product_index,
    parse_product_summary,
    parse_quarterly_scales,
    parse_subscription_announcement,
    product_summary_documents,
    resolve_subscription_states,
    share_identity,
    should_retire_stale_catalog_products,
    SummaryShare,
    SyncStats,
    snapshot_date_from_url,
    subscription_documents,
    subscription_as_of_date,
    _is_subscription_limit_title,
    SubscriptionState,
    sync_subscription_state,
    sync_nav_records,
)


def test_script_f_nav_only_cli_option(monkeypatch, capsys) -> None:
    received = {}

    def fake_run_details_sync(**kwargs):
        received.update(kwargs)
        return SyncStats(1, 1, 1, 0, 0, 0, return_metrics=5)

    monkeypatch.setattr(csrc_details, "run_details_sync", fake_run_details_sync)
    monkeypatch.setattr(sys, "argv", ["csrc_details", "--nav-only"])
    csrc_details.main()
    assert received["nav_only"] is True
    assert "0 subscription states" in capsys.readouterr().out


def test_evening_nav_write_skips_new_unregistered_shares() -> None:
    statements = []
    session = SimpleNamespace(execute=statements.append)
    records = [
        NavRecord(code, code, None, "人民币", None, date(2026, 11, 10), Decimal("1.2"), None)
        for code in ("017641", "999999")
    ]
    synced = sync_nav_records(
        session, records, {"017641": 42}, datetime(2026, 11, 10, tzinfo=UTC)
    )
    assert synced == 1
    assert len(statements) == 1


def test_merge_summary_share_prefers_the_more_specific_official_name() -> None:
    shares: dict[str, tuple[SummaryShare, str]] = {}
    merge_summary_share(
        shares,
        SummaryShare("017641", "摩根标普500指数发起式(QDII)", None, "人民币", None),
        "https://example.test/summary.pdf",
    )
    merge_summary_share(
        shares,
        SummaryShare("017641", "摩根标普500指数(QDII)人民币A", "A", "人民币", None),
        "https://example.test/announcement.pdf",
    )

    assert shares["017641"] == (
        SummaryShare("017641", "摩根标普500指数(QDII)人民币A", "A", "人民币", None),
        "https://example.test/announcement.pdf",
    )


def test_stale_catalog_retirement_runs_only_for_complete_full_sync() -> None:
    assert should_retire_stale_catalog_products(failures=[], codes=(), limit=None)
    assert not should_retire_stale_catalog_products(
        failures=[], codes=("050025",), limit=None
    )
    assert not should_retire_stale_catalog_products(failures=[], codes=(), limit=1)
    assert not should_retire_stale_catalog_products(
        failures=["download failed"], codes=(), limit=None
    )


def test_current_share_sources_exclude_historical_announcement_only_codes() -> None:
    announcement_shares = {
        code: (
            SummaryShare(code, name, share_class, "人民币", None),
            f"https://example.test/{code}.pdf",
        )
        for code, name, share_class in (
            ("164809", "工银中证500ETF联接A", "A"),
            ("007223", "工银中证500ETF联接C", "C"),
            ("150055", "500A", "A"),
            ("150056", "500B", "B"),
        )
    }

    current_codes = current_product_share_codes(
        "164809",
        {
            code: announcement_shares[code]
            for code in ("164809", "007223")
        },
        {"164809", "007223"},
    )
    filtered = current_announcement_shares(announcement_shares, current_codes)

    assert set(filtered) == {"164809", "007223"}


def test_nav_query_uses_the_endpoint_page_limit() -> None:
    query = {
        item["name"]: item["value"]
        for item in json.loads(
            nav_query_data(
                "博时标普500ETF联接A",
                date(2025, 7, 1),
                date(2026, 8, 1),
            )
        )
    }

    assert query["iDisplayStart"] == 0
    assert query["iDisplayLength"] == 500
    assert query["fundCode"] == ""
    assert unquote(query["fundName"]) == "博时标普500ETF联接"
    assert query["startDate"] == "2025-07-01"
    assert query["endDate"] == "2026-08-01"

    by_code = {
        item["name"]: item["value"]
        for item in json.loads(
            nav_query_data(
                "",
                date(2026, 7, 1),
                date(2026, 8, 1),
                fund_code="050025",
            )
        )
    }
    assert by_code["fundName"] == ""
    assert by_code["fundCode"] == "050025"


def test_nav_fetch_only_reads_recent_fifteen_days() -> None:
    requests: list[dict[str, str]] = []

    class Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {"aaData": []}

    class Client:
        def get(self, _url: str, *, params: dict[str, str]) -> Response:
            query = {
                item["name"]: item["value"]
                for item in json.loads(params["aoData"])
            }
            requests.append(query)
            return Response()

    records = fetch_nav_records(  # type: ignore[arg-type]
        Client(),
        3201,
        "博时标普500ETF联接",
        date(2026, 8, 1),
    )

    assert records == []
    assert len(requests) == 1
    assert requests[0]["startDate"] == "2026-07-17"
    assert requests[0]["endDate"] == "2026-08-01"


def test_classifies_target_off_exchange_funds_and_excludes_variants() -> None:
    assert classify_product("嘉实中证500ETF联接")[0].family_id == "csi-500"
    assert classify_product("南方纳斯达克100指数发起（QDII）")[0].family_id == "nasdaq-100"
    assert classify_product("天弘标普500发起（QDII-FOF）")[0].family_id == "sp-500"
    assert classify_product("大成标普500等权重指数(QDII)")[0].family_id == "other-qdii"
    assert classify_product("易方达恒生科技指数(QDII-LOF)") is None
    assert classify_product("华夏全球股票(QDII)") == (
        csrc_funds.OTHER_QDII, "普通开放式基金"
    )
    assert classify_product("华夏中证500指数增强") is None
    assert classify_product("博时纳斯达克100ETF") is None
    assert classify_product("鹏华中证500指数（LOF）") is None
    assert classify_product("某某全球股票上市开放式证券投资基金（QDII）") is None
    assert is_exchange_traded_summary(
        "上市交易所及上市日期上海证券交易所2023年03月20日"
        "基金类型股票型运作方式交易型开放式开放频率每个开放日"
    )
    assert is_exchange_traded_summary(
        "基金类型股票型运作方式上市开放式开放频率每个开放日"
    )
    assert not is_exchange_traded_summary(
        "上市交易所及上市日期-基金类型基金中基金"
        "运作方式普通开放式开放频率每个开放日"
    )
    assert not is_exchange_traded_summary(
        "基金类型股票型运作方式普通开放式开放频率每个开放日"
    )
    assert not is_exchange_traded_summary(
        "上市交易所及上市日期暂未上市基金类型基金中基金"
        "运作方式开放式(普通开放式）开放频率每个开放日"
    )
    assert not is_exchange_traded_summary(
        "上市交易所及上市日期（若有）-基金类型股票型"
        "运作方式普通开放式开放频率每个开放日"
    )


def test_parses_csrc_product_index() -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["公募基金产品索引（截至20260630）"])
    sheet.append(["序号", "基金代码", "基金简称", "设立日期"])
    sheet.append([1, 8, "嘉实中证500ETF联接", "2013-03-22"])
    sheet.append([2, "510500", "中证500ETF", "2013-02-06"])
    sheet.append([3, "513110", "纳指100", "2022-04-13"])
    sheet.append([4, "160213", "国泰纳斯达克100指数（QDII）", "2010-04-29"])
    sheet.append([5, "164809", "工银中证500ETF联接", "2020-02-18"])
    output = BytesIO()
    workbook.save(output)

    candidates, snapshot_date = parse_product_index(output.getvalue())

    assert snapshot_date == date(2026, 6, 30)
    assert [(item.code, item.product_structure) for item in candidates] == [
        ("000008", "ETF联接基金"),
        ("513110", "普通开放式指数基金"),
        ("160213", "普通开放式指数基金"),
        ("164809", "ETF联接基金"),
    ]


def test_extracts_relative_index_download_url() -> None:
    page = '<a href="1029655/files/public-funds.xlsx">download</a>'
    assert extract_index_download_url(page) == (
        "https://www.csrc.gov.cn/csrc/c101900/c1029655/"
        "1029655/files/public-funds.xlsx"
    )
    assert snapshot_date_from_url(
        "https://example.test/公募基金产品索引（截至20260630）.xlsx"
    ) == date(2026, 6, 30)


def test_parses_eid_detail_page() -> None:
    page = """
    <td class="title_tu">博时标普500ETF联接(050025)</td>
    <td>基金名称</td><td>博时标普500交易型开放式指数证券投资基金联接基金</td>
    <td>基金代码</td><td>050025</td>
    <td>基金管理人</td><td>博时基金管理有限公司</td>
    <td>基金合同生效日期</td><td>2012-06-14</td>
    """
    detail = parse_fund_detail(3201, page)
    assert detail.short_name == "博时标普500ETF联接"
    assert detail.manager == "博时基金管理有限公司"
    assert detail.inception_date == date(2012, 6, 14)
    assert fund_detail_url(detail.fund_id) == (
        "http://eid.csrc.gov.cn/fund/disclose/fund_detail.do?fundId=3201"
    )


def test_discovers_share_identity_and_filters_product_level_nav_rows() -> None:
    rows = [
        {
            "code": "050025",
            "shortName": "博时标普500ETF联接A",
            "valuationDate": "2026-08-12",
            "shareNetValue": "5.6433",
            "totalNetValue": "5.7023",
            "fund": {"idStr": 3201},
        },
        {
            "code": "006075",
            "shortName": "博时标普500ETF联接C",
            "valuationDate": "2026-08-12",
            "shareNetValue": "5.1234",
            "totalNetValue": "5.1234",
            "fund": {"idStr": 3201},
        },
        {
            "code": "050025",
            "shortName": "博时标普500ETF联接",
            "valuationDate": "2026-08-12",
            "shareNetValue": "",
            "fund": {"idStr": 3201},
        },
    ]
    records = parse_nav_rows(rows, 3201)
    assert [(item.code, item.share_class) for item in records] == [
        ("006075", "C"),
        ("050025", "A"),
    ]
    assert discovery_name("建信纳斯达克100指数(QDII)A人民币") == (
        "建信纳斯达克100指数(QDII)"
    )
    assert share_identity("某基金美元现汇A") == ("A", "美元", "现汇")
    assert share_identity("鹏华全球中短债债券C类美元现汇（QDII）") == ("C", "美元", "现汇")
    assert share_identity("某基金美元现汇（QDII）") == (None, "美元", "现汇")
    assert share_identity("某基金美汇") == (None, "美元", "现汇")
    assert share_identity("某基金美钞") == (None, "美元", "现钞")


def test_extracts_disclosure_documents_by_type_and_deduplicates() -> None:
    page = """
    <a href="../instance_show_pdf_id.do?instanceid=12">基金产品资料概要更新</a>
    <a href="../instance_show_pdf_id.do?instanceid=12">基金产品资料概要更新</a>
    <a href="../instance_show_pdf_id.do?instanceid=34">2026年第2季度报告</a>
    """

    summaries = disclosure_documents(page, "基金产品资料概要")
    reports = disclosure_documents(page, "季度报告")

    assert len(summaries) == 1
    assert summaries[0].url == (
        "http://eid.csrc.gov.cn/fund/instance_show_pdf_id.do?instanceid=12"
    )
    assert len(reports) == 1
    assert reports[0].title == "2026年第2季度报告"


def test_product_summary_search_includes_file_omitted_by_detail_preview() -> None:
    requested: dict[str, object] = {}

    class Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {
                "aaData": [
                    {
                        "reportName": (
                            "摩根标普500指数(QDII)人民币C份额"
                            "基金产品资料概要更新"
                        ),
                        "uploadInfoId": 1502143,
                    },
                    {
                        "reportName": "摩根标普500指数招募说明书更新",
                        "uploadInfoId": 1502159,
                    },
                ]
            }

    class Client:
        def get(self, url: str, *, params: dict[str, str]) -> Response:
            requested.update(url=url, params=params)
            return Response()

    detail_html = (
        '<a href="instance_show_pdf_id.do?instanceid=1502144">'
        "人民币A基金产品资料概要更新</a>"
    )
    documents = product_summary_documents(  # type: ignore[arg-type]
        Client(), detail_html, "017641", date(2026, 9, 2)
    )

    assert [document.url for document in documents] == [
        (
            "http://eid.csrc.gov.cn/fund/disclose/"
            "instance_show_pdf_id.do?instanceid=1502143"
        ),
        (
            "http://eid.csrc.gov.cn/fund/disclose/"
            "instance_show_pdf_id.do?instanceid=1502144"
        ),
    ]
    query = {
        item["name"]: item["value"]
        for item in json.loads(requested["params"]["aoData"])  # type: ignore[index]
    }
    assert query["fundCode"] == "017641"
    assert query["startUploadDate"] == "2025-07-29"
    assert query["endUploadDate"] == "2026-09-02"


def test_parses_product_summary_fees_codes_and_benchmark() -> None:
    text = """
    基金简称 博时标普500ETF联接 基金代码 050025
    下属基金简称 A C 下属基金代码 050025 013499
    业绩比较基准 标普500指数收益率（经估值汇率调整）×95%+
    银行活期存款利率（税后）×5% 风险收益特征 本基金属于股票型基金
    管理费 固定比例 0.60%
    托管费 固定比例 0.20%
    销售服务费 固定比例 0.35%
    """

    summary = parse_product_summary(text)

    assert summary.share_codes == ("050025", "013499")
    assert summary.rates == {
        "management": Decimal("0.60"),
        "custody": Decimal("0.20"),
        "sales_service": Decimal("0.35"),
    }
    assert summary.benchmark_description == (
        "标普500指数收益率（经估值汇率调整）×95%+"
        "银行活期存款利率（税后）×5%"
    )


def test_product_summary_identifies_050025_as_the_a_share() -> None:
    summary = parse_product_summary(
        "博时标普500ETF联接A基金产品资料概要更新"
        "基金简称博时标普500ETF联接A基金代码050025"
        "管理费0.60%托管费0.20%"
    )

    assert summary.shares == (
        SummaryShare(
            "050025",
            "博时标普500ETF联接A",
            "A",
            "人民币",
            None,
        ),
    )


def test_product_summary_defaults_missing_sales_service_to_zero() -> None:
    summary = parse_product_summary(
        "基金代码000008业绩比较基准中证500指数收益率×95%"
        "+银行活期存款利率×5%风险收益特征较高风险"
        "管理费0.50%托管费0.10%"
    )
    assert summary.rates["sales_service"] == Decimal("0")


def test_product_summary_does_not_confuse_comprehensive_rate_with_sales_service() -> None:
    summary = parse_product_summary(
        "基金简称摩根标普500指数(QDII)人民币A基金代码017641"
        "管理费0.5%基金管理人和销售机构"
        "托管费0.15%基金托管人"
        "销售服务费－销售机构"
        "审计费用60,000.00元会计师事务所"
        "信息披露费120,000.00元规定披露报刊"
        "其他费用按照国家有关规定列支"
        "基金运作综合费用测算"
        "基金运作综合费率（年化）0.66%"
    )

    assert summary.rates == {
        "management": Decimal("0.5"),
        "custody": Decimal("0.15"),
        "sales_service": Decimal("0"),
        "comprehensive_operating": Decimal("0.66"),
    }


def test_combined_product_summary_maps_share_specific_fees() -> None:
    summary = parse_product_summary(
        "基金简称万家纳斯达克100指数发起式(QDII)基金代码019441"
        "下属基金简称万家纳斯达克100指数发起式（QDII）A"
        "下属基金交易代码019441"
        "下属基金简称万家纳斯达克100指数发起式（QDII）C"
        "下属基金交易代码019442"
        "管理费0.50%基金管理人和销售机构"
        "托管费0.15%基金托管人"
        "销售服务费万家纳斯达克100指数发起式（QDII）C0.20%销售机构"
        "注：本基金A类基金份额不收取销售服务费。"
        "万家纳斯达克100指数发起式（QDII）A"
        "基金运作综合费率（年化）持有期间0.71%"
        "万家纳斯达克100指数发起式（QDII）C"
        "基金运作综合费率（年化）持有期间0.91%"
    )

    assert summary.share_codes == ("019441", "019442")
    assert summary.rates_by_code == {
        "019441": {
            "management": Decimal("0.50"),
            "custody": Decimal("0.15"),
            "sales_service": Decimal("0"),
            "comprehensive_operating": Decimal("0.71"),
        },
        "019442": {
            "management": Decimal("0.50"),
            "custody": Decimal("0.15"),
            "sales_service": Decimal("0.20"),
            "comprehensive_operating": Decimal("0.91"),
        },
    }



def test_product_summary_prefers_labeled_share_code_over_primary_code() -> None:
    summary = parse_product_summary(
        "天弘中证500交易型开放式指数证券投资基金联接基金(C类份额)"
        "基金产品资料概要（更新）"
        "基金简称天弘中证500ETF联接基金代码000962"
        "基金简称C天弘中证500ETF联接C基金代码C005919"
        "管理费0.50%基金管理人、销售机构"
        "托管费0.10%基金托管人"
        "销售服务费0.25%销售机构"
        "基金运作综合费用测算"
        "天弘中证500ETF联接C基金运作综合费率（年化）0.86%"
    )

    assert summary.share_codes == ("005919",)
    assert summary.rates_by_code["005919"] == {
        "management": Decimal("0.50"),
        "custody": Decimal("0.10"),
        "sales_service": Decimal("0.25"),
        "comprehensive_operating": Decimal("0.86"),
    }


def test_product_summary_accepts_subordinate_trading_code() -> None:
    summary = parse_product_summary(
        "基金代码016532下属基金交易代码021838"
        "业绩比较基准纳斯达克指数收益率风险收益特征较高风险"
        "管理费0.80%托管费0.20%销售服务费0.10%"
    )

    assert summary.share_codes == ("021838",)
    assert summary.rates["sales_service"] == Decimal("0.10")


def test_product_summary_discovers_usd_cash_share() -> None:
    summary = parse_product_summary(
        "博时标普500ETF联接A（美元现汇）基金产品资料概要更新"
        "基金简称博时标普500ETF联接基金代码050025"
        "下属基金简称博时标普500ETF联接A（美元现汇）"
        "下属基金交易代码013425"
        "管理费0.60%托管费0.20%"
    )

    assert summary.shares == (
        SummaryShare(
            "013425",
            "博时标普500ETF联接A（美元现汇）",
            "A",
            "美元",
            "现汇",
        ),
    )


def test_parses_subscription_suspension_flags_and_limits() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("013425", "博时标普500ETF联接A（美元现汇）", "A", "美元", "现汇"),
            SummaryShare("050025", "博时标普500ETF联接A", "A", "人民币", None),
            SummaryShare("006075", "博时标普500ETF联接C", "C", "人民币", None),
            SummaryShare("013499", "博时标普500ETF联接C（美元现汇）", "C", "美元", "现汇"),
            SummaryShare("018738", "博时标普500ETF联接E", "E", "人民币", None),
        )
    }
    suspension = parse_subscription_announcement(
        "A、C两类份额暂停申购业务公告",
        "公告送出日期2026年5月8日暂停申购起始日2026年5月11日"
        "下属分级基金的交易代码013425050025006075013499018738"
        "该分级基金是否暂停申购是是是是否2、其他需要提示的事项",
        shares,
        "https://example.test/suspended.pdf",
    )
    assert [(item.code, item.status, item.effective_date) for item in suspension] == [
        ("013425", "suspended", date(2026, 5, 11)),
        ("050025", "suspended", date(2026, 5, 11)),
        ("006075", "suspended", date(2026, 5, 11)),
        ("013499", "suspended", date(2026, 5, 11)),
    ]

    limited = parse_subscription_announcement(
        "调整大额申购业务公告",
        "公告送出日期2026年4月9日暂停大额申购起始日2026年4月10日"
        "下属分级基金的交易代码013425050025006075013499018738"
        "下属分级基金是否暂停大额申购是是是是是2、其他需要提示的事项"
        "申购本基金A类人民币份额单日累计金额应不超过100元人民币，"
        "申购本基金C类人民币份额单日累计金额应不超过100元人民币，"
        "申购本基金E类人民币份额单日累计金额应不超过2000元人民币。"
        "申购本基金A类美元现汇份额单日累计金额应不超过15美元，"
        "申购本基金C类美元现汇份额单日累计金额应不超过15美元。",
        shares,
        "https://example.test/limited.pdf",
    )
    assert {item.code: item.limit_amount for item in limited} == {
        "013425": Decimal("15"),
        "050025": Decimal("100"),
        "006075": Decimal("100"),
        "013499": Decimal("15"),
        "018738": Decimal("2000"),
    }


def test_uses_order_cutoff_date_when_it_precedes_the_named_effective_date() -> None:
    shares = {
        "019737": SummaryShare(
            "019737",
            "宝盈纳斯达克100指数发起（QDII）C人民币",
            "C",
            "人民币",
            None,
        )
    }

    states = parse_subscription_announcement(
        "调整大额申购、定期定额投资业务限制金额的公告",
        """公告送出日期：2026年9月24日
暂停大额申购起始日2026年9月28日
限制申购金额（单位：人民币元）10.00
下属分级基金的交易代码019737
该分级基金是否暂停大额申购是
自2026年9月28日（即2026年9月24日15：00之后）起调整限额。
""",
        shares,
        "https://example.test/1587707.pdf",
    )

    assert [(state.code, state.limit_amount, state.effective_date) for state in states] == [
        ("019737", Decimal("10.00"), date(2026, 9, 24)),
    ]


def test_parses_platform_suspension_when_fund_name_sits_between_keywords() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("018064", "华夏标普500ETF发起式联接A（人民币）", "A", "人民币", None),
            SummaryShare("018065", "华夏标普500ETF发起式联接C（人民币）", "C", "人民币", None),
            SummaryShare("018066", "华夏标普500ETF发起式联接A（美元现汇）", "A", "美元", "现汇"),
        )
    }

    states = parse_subscription_announcement(
        "关于在基金管理人直销电子交易平台暂停华夏标普500ETF发起式联接基金（QDII）人民币申购业务的公告",
        "公告送出日期2026年8月7日，自2026年8月10日起，"
        "涉及基金份额类别的交易代码018064018065"
        "基金管理人直销电子交易平台暂停人民币申购业务。",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1548363",
    )

    assert [(state.code, state.status, state.channel) for state in states] == [
        ("018064", "suspended", "基金管理人直销电子交易平台"),
        ("018065", "suspended", "基金管理人直销电子交易平台"),
    ]


def test_preserves_pdf_table_columns_for_equal_subscription_limits() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("018064", "华夏标普500ETF发起式联接A（人民币）", "A", "人民币", None),
            SummaryShare("018065", "华夏标普500ETF发起式联接C（人民币）", "C", "人民币", None),
        )
    }

    states = parse_subscription_announcement(
        "恢复申购业务并限制申购金额的公告",
        """公告送出日期2026年6月26日，自2026年6月29日起
涉及基金份额类别的交易代
码 018064 018065
该基金份额类别在基金管理
人直销电子交易平台限制申
购金额（单位：人民币元）
100 100
注：其他事项
""",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1513627",
    )

    assert [(state.code, state.limit_amount) for state in states] == [
        ("018064", Decimal("100")),
        ("018065", Decimal("100")),
    ]


def test_parses_per_share_account_daily_limit_for_all_share_classes() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("007721", "天弘标普500发起（QDII-FOF）A", "A", "人民币", None),
            SummaryShare("007722", "天弘标普500发起（QDII-FOF）C", "C", "人民币", None),
            SummaryShare("022523", "天弘标普500发起（QDII-FOF）D", "D", "人民币", None),
        )
    }

    states = parse_subscription_announcement(
        "天弘标普500发起式证券投资基金（QDII-FOF）恢复申购、定期定额投资业务及限制大额申购、定期定额投资业务的公告",
        """公告送出日期：2026 年 9 月 1 日
恢复申购日 2026 年 9 月 2 日
下属分级基金的交易代码 007721 007722 022523
本公司决定自 2026 年 9 月 2 日起恢复办理本基金的申购业务并限制大额申购业务，
且单个基金账户单日累计申购单个基金份额的金额不得超过 100 元。
""",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1573957",
    )

    assert [(state.code, state.limit_amount) for state in states] == [
        ("007721", Decimal("100")),
        ("007722", Decimal("100")),
        ("022523", Decimal("100")),
    ]


def test_parses_scaled_limit_table_and_scopes_listed_share_codes() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("001052", "华夏中证500ETF联接A", "A", "人民币", None),
            SummaryShare("006382", "华夏中证500ETF联接C", "C", "人民币", None),
            SummaryShare("022958", "华夏中证500ETF联接Y", "Y", "人民币", None),
        )
    }

    states = parse_subscription_announcement(
        "华夏中证500ETF联接基金限制申购、定期定额申购及转换转入业务上限的公告",
        """公告送出日期：2024 年 11 月 19 日
限制申购、定期定额申购及转换转入起始日 2024 年 11 月 19 日
各基金份额类别的交易代码 001052 006382
该基金份额类别是否限制申购、定期定额申购及转换转入 是 是
该基金份额类别限制申购（含定期定额申购）及转换转入金额（单位：亿元）
1.25 1.25
2 其他需要提示的事项
""",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1188165",
    )

    assert [(state.code, state.limit_amount) for state in states] == [
        ("001052", Decimal("125000000.00")),
        ("006382", Decimal("125000000.00")),
    ]


def test_parses_product_wide_limit_with_yuan_unit_and_ascii_colon() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("006611", "人保中证500A", "A", "人民币", None),
            SummaryShare("023498", "人保中证500C", "C", "人民币", None),
        )
    }

    states = parse_subscription_announcement(
        "人保中证500指数型证券投资基金暂停大额申购、定期定额投资业务的公告",
        """送出日期：2019年10月29日
暂停大额申购起始日 2019-10-29
限制申购金额（单位:人民币元） 5,000,000.00
""",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=15913",
    )

    assert [(state.code, state.limit_amount) for state in states] == [
        ("006611", Decimal("5000000.00")),
        ("023498", Decimal("5000000.00")),
    ]


def test_parses_plain_yuan_unit_for_single_share_limit() -> None:
    shares = {
        "160213": SummaryShare(
            "160213", "国泰纳斯达克100指数(QDII)", "I", "人民币", None
        )
    }

    states = parse_subscription_announcement(
        "关于国泰纳斯达克100指数证券投资基金调整大额申购及定期定额投资业务金额限制的公告",
        """公告送出日期：2026 年 9 月 1 日
调整大额申购业务金额限制起始日 2026 年 9 月 1 日
限制申购金额（单位：元） 100.00
""",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1573592",
    )

    assert [(state.code, state.limit_amount) for state in states] == [
        ("160213", Decimal("100.00")),
    ]


def test_parses_open_daily_subscription_and_parenthesized_large_resume() -> None:
    pension_shares = {
        share.code: share
        for share in (
            SummaryShare("001052", "华夏中证500ETF联接A", "A", "人民币", None),
            SummaryShare("006382", "华夏中证500ETF联接C", "C", "人民币", None),
            SummaryShare("022958", "华夏中证500ETF联接Y", "Y", "人民币", None),
        )
    }
    opened = parse_subscription_announcement(
        "华夏中证500ETF联接基金Y类基金份额开放日常申购、赎回、转换、定期定额申购业务的公告",
        "公告送出日期：2024年12月13日申购起始日2024年12月13日",
        pension_shares,
        "https://example.test/open.pdf",
    )
    resumed = parse_subscription_announcement(
        "人保中证500基金恢复（大额）申购（转换转入、赎回、转换转出、定期定额投资）公告",
        "送出日期：2020年4月7日恢复大额申购日2020-04-08",
        {
            "006611": SummaryShare(
                "006611", "人保中证500A", "A", "人民币", None
            )
        },
        "https://example.test/resume.pdf",
    )

    assert [(state.code, state.status) for state in opened] == [("022958", "open")]
    assert [
        (state.code, state.status, state.effective_date) for state in resumed
    ] == [("006611", "open", date(2020, 4, 8))]


def test_parses_wanjia_multiline_subscription_limit_table() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("019441", "万家纳斯达克100指数发起式（QDII）A", "A", "人民币", None),
            SummaryShare("019442", "万家纳斯达克100指数发起式（QDII）C", "C", "人民币", None),
        )
    }

    states = parse_subscription_announcement(
        "关于万家纳斯达克100指数型发起式证券投资基金（QDII）调整大额申购（含定期定额投资）业务金额限制并调整总规模上限的公告",
        """公告送出日期：2026 年 7 月 9 日
基金主代码 019441
限制申购（含定期
定额投资） 金额 （单
位：人民币元）
10
下属分级基金的交易代码 019441 019442
该分级基金是否暂停大额申购
（含定期定额投资） 是 是
下属分级基金的限制申购 （含定
期定额投资）金额（单位：人民
币元）
10 10
本基金A类份额和本基金C类份额单日累计金额限制调整为10元（A类、C类份额分别计算）。
""",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1521812",
    )

    assert [(state.code, state.limit_amount) for state in states] == [
        ("019441", Decimal("10")),
        ("019442", Decimal("10")),
    ]


def test_repeated_class_labels_select_every_named_share_class() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("016055", "博时纳斯达克100联接A人民币", "A", "人民币", None),
            SummaryShare("016056", "博时纳斯达克100联接A美元现汇", "A", "美元", "现汇"),
            SummaryShare("016057", "博时纳斯达克100联接C人民币", "C", "人民币", None),
            SummaryShare("016058", "博时纳斯达克100联接C美元现汇", "C", "美元", "现汇"),
            SummaryShare("024237", "博时纳斯达克100联接I人民币", "I", "人民币", None),
        )
    }

    states = parse_subscription_announcement(
        "博时纳斯达克100ETF联接（QDII）A类、C类份额暂停申购业务的公告",
        "公告送出日期2025年9月27日，自2025年9月29日起暂停申购",
        shares,
        "https://example.test/ac-suspended.pdf",
    )

    assert [(state.code, state.status) for state in states] == [
        ("016055", "suspended"),
        ("016056", "suspended"),
        ("016057", "suspended"),
        ("016058", "suspended"),
    ]


def test_currency_scoped_announcement_does_not_override_usd_share() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("018064", "华夏标普500ETF发起式联接A（人民币）", "A", "人民币", None),
            SummaryShare("018065", "华夏标普500ETF发起式联接C（人民币）", "C", "人民币", None),
            SummaryShare("018066", "华夏标普500ETF发起式联接A（美元现汇）", "A", "美元", "现汇"),
        )
    }

    states = parse_subscription_announcement(
        "关于调整华夏标普500ETF发起式联接（QDII）人民币申购业务上限的公告",
        "公告送出日期2026年8月1日，自2026年8月3日起，"
        "涉及基金份额类别的交易代码018064018065018066，"
        "调整人民币申购业务上限。",
        shares,
        "https://example.test/rmb-limit.pdf",
    )

    assert [(state.code, state.status) for state in states] == [
        ("018064", "limited"),
        ("018065", "limited"),
    ]


def test_annotated_share_code_row_includes_usd_share_in_suspension() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("018064", "华夏标普500ETF发起式联接A（人民币）", "A", "人民币", None),
            SummaryShare("018065", "华夏标普500ETF发起式联接C（人民币）", "C", "人民币", None),
            SummaryShare("018066", "华夏标普500ETF发起式联接A（美元现汇）", "A", "美元", "现汇"),
        )
    }

    states = parse_subscription_announcement(
        "华夏标普500ETF发起式联接（QDII）暂停申购及定期定额申购业务的公告",
        "公告送出日期2025年11月22日，暂停申购起始日2025年11月24日，"
        "各基金份额类别的交易代码018064（人民币）、018066（美元现汇）018065，"
        "该基金份额类别是否暂停申购及定期定额申购业务是是，2、其他需要提示的事项",
        shares,
        "https://example.test/suspended.pdf",
    )

    assert [(state.code, state.status) for state in states] == [
        ("018064", "suspended"),
        ("018066", "suspended"),
        ("018065", "suspended"),
    ]


def test_discover_subscription_share_uses_currency_annotation_after_code() -> None:
    document = DisclosureDocument(
        "暂停申购及定期定额申购业务的公告",
        "https://example.test/suspended.pdf",
    )
    shares = discover_subscription_shares(
        [(
            document,
            "各基金份额类别的简称华夏标普500ETF发起式联接（QDII）A"
            "华夏标普500ETF发起式联接（QDII）C"
            "各基金份额类别的交易代码018064（人民币）、"
            "018066（美元现汇）018065该基金份额类别是否暂停申购是是",
        )],
        "华夏标普500ETF发起式联接（QDII）",
    )

    assert shares["018066"][0].currency == "美元"
    assert shares["018066"][0].currency_form == "现汇"
    assert "美元现汇" in shares["018066"][0].display_name


def test_authoritative_subscription_sync_reopens_correct_older_state() -> None:
    correct_state = SimpleNamespace(
        id=1,
        channel="全部渠道",
        effective_from=datetime(2025, 11, 24, tzinfo=ZoneInfo("Asia/Shanghai")),
        effective_to=datetime(2026, 8, 3, tzinfo=ZoneInfo("Asia/Shanghai")),
        limit_status="suspended",
        limit_amount=None,
        currency="美元",
        source_url="https://example.test/pause.pdf",
        source_time=None,
        collected_at=datetime(2026, 8, 1, tzinfo=UTC),
        quality_status="verified",
    )
    incorrect_state = SimpleNamespace(
        id=2,
        channel="基金管理人直销电子交易平台",
        effective_from=datetime(2026, 8, 3, tzinfo=ZoneInfo("Asia/Shanghai")),
        effective_to=None,
        limit_status="limited",
        limit_amount=None,
        currency="美元",
        source_url="https://example.test/rmb-limit.pdf",
        source_time=None,
        collected_at=datetime(2026, 8, 3, tzinfo=UTC),
        quality_status="verified",
    )

    class StubSession:
        def __init__(self) -> None:
            self.added: list[object] = []

        def scalars(self, _statement: object) -> list[SimpleNamespace]:
            return [incorrect_state, correct_state]

        def add(self, record: object) -> None:
            self.added.append(record)

    session = StubSession()
    collected_at = datetime(2026, 8, 31, tzinfo=UTC)
    sync_subscription_state(
        session, 123,
        SubscriptionState(
            code="018066",
            status="suspended",
            limit_amount=None,
            currency="美元",
            effective_date=date(2025, 11, 24),
            source_url="https://example.test/pause.pdf",
        ),
        collected_at,
        authoritative=True,
    )

    assert correct_state.effective_to is None
    assert correct_state.collected_at == collected_at
    assert incorrect_state.effective_to == incorrect_state.effective_from
    assert session.added == []


def test_authoritative_subscription_sync_does_not_replace_known_amount_with_null() -> None:
    effective_from = datetime(2026, 7, 9, tzinfo=ZoneInfo("Asia/Shanghai"))
    source_url = (
        "http://eid.csrc.gov.cn/fund/disclose/"
        "instance_show_pdf_id.do?instanceid=1521812"
    )
    correct_state = SimpleNamespace(
        id=1,
        channel="全部渠道",
        effective_from=effective_from,
        effective_to=effective_from,
        limit_status="limited",
        limit_amount=Decimal("10"),
        currency="人民币",
        source_url=source_url,
        source_time=effective_from,
        collected_at=datetime(2026, 8, 28, tzinfo=UTC),
        quality_status="verified",
    )
    downgraded_state = SimpleNamespace(
        id=2,
        channel="全部渠道",
        effective_from=effective_from,
        effective_to=None,
        limit_status="limited",
        limit_amount=None,
        currency="人民币",
        source_url=source_url,
        source_time=effective_from,
        collected_at=datetime(2026, 8, 31, tzinfo=UTC),
        quality_status="verified",
    )

    class StubSession:
        def __init__(self) -> None:
            self.added: list[object] = []

        def scalars(self, _statement: object) -> list[SimpleNamespace]:
            return [downgraded_state, correct_state]

        def add(self, record: object) -> None:
            self.added.append(record)

    session = StubSession()
    collected_at = datetime(2026, 9, 1, tzinfo=UTC)
    sync_subscription_state(
        session,
        123,
        SubscriptionState(
            code="019441",
            status="limited",
            limit_amount=None,
            currency="人民币",
            effective_date=date(2026, 7, 9),
            source_url=source_url,
        ),
        collected_at,
        authoritative=True,
    )

    assert correct_state.effective_to is None
    assert correct_state.collected_at == collected_at
    assert downgraded_state.effective_to == effective_from
    assert session.added == []


def test_subscription_date_uses_collection_day_not_lagging_nav_day() -> None:
    collected_at = datetime(2026, 9, 1, 16, 30, tzinfo=UTC)

    assert subscription_as_of_date(collected_at) == date(2026, 9, 2)


def test_resolves_subscription_state_by_effective_date_not_document_order() -> None:
    shares = {
        "018064": SummaryShare(
            "018064", "华夏标普500ETF发起式联接A（人民币）", "A", "人民币", None
        )
    }
    announcements = [
        (
            DisclosureDocument("恢复申购并限制金额公告", "https://example.test/old.pdf"),
            "自2026年6月29日起限制申购金额（单位：人民币元）100元",
        ),
        (
            DisclosureDocument(
                "暂停华夏标普500ETF发起式联接基金人民币申购业务的公告",
                "https://example.test/new.pdf",
            ),
            "自2026年8月10日起暂停人民币申购业务",
        ),
    ]

    states, warnings = resolve_subscription_states(
        announcements, shares, date(2026, 8, 30), "https://example.test/detail"
    )

    assert warnings == []
    assert [(state.status, state.effective_date) for state in states] == [
        ("suspended", date(2026, 8, 10)),
    ]


def test_resolves_current_state_and_announced_future_state() -> None:
    shares = {
        "270042": SummaryShare(
            "270042", "广发纳指100ETF联接人民币A", "A", "人民币", None
        )
    }
    announcements = [
        (
            DisclosureDocument("暂停申购公告", "https://example.test/pause.pdf"),
            "自2026年9月21日起暂停本基金A类人民币份额申购业务",
        ),
        (
            DisclosureDocument(
                "恢复申购并调整限额公告",
                "https://example.test/resume.pdf",
            ),
            "自2026年10月13日起恢复本基金A类人民币份额申购业务。"
            "本基金A类人民币份额申购业务限额为10元。",
        ),
    ]

    states, warnings = resolve_subscription_states(
        announcements, shares, date(2026, 10, 12), "https://example.test/detail"
    )

    assert warnings == []
    assert [
        (state.status, state.limit_amount, state.effective_date) for state in states
    ] == [
        ("suspended", None, date(2026, 9, 21)),
        ("limited", Decimal("10"), date(2026, 10, 13)),
    ]


def test_future_subscription_change_is_enqueued_on_every_sync(monkeypatch) -> None:
    future_from = datetime(2026, 10, 13, tzinfo=ZoneInfo("Asia/Shanghai"))
    current = SimpleNamespace(
        id=1,
        channel="全部渠道",
        effective_from=datetime(2026, 9, 21, tzinfo=ZoneInfo("Asia/Shanghai")),
        effective_to=future_from,
        limit_status="suspended",
        limit_amount=None,
        currency="人民币",
        source_url="https://example.test/pause.pdf",
        source_time=None,
        collected_at=datetime(2026, 10, 11, tzinfo=UTC),
        quality_status="verified",
    )
    future = SimpleNamespace(
        id=2,
        channel="全部渠道",
        effective_from=future_from,
        effective_to=None,
        limit_status="limited",
        limit_amount=Decimal("10"),
        currency="人民币",
        source_url="https://example.test/resume.pdf",
        source_time=future_from,
        collected_at=datetime(2026, 10, 11, tzinfo=UTC),
        quality_status="verified",
    )

    class StubSession:
        def scalars(self, _statement: object) -> list[SimpleNamespace]:
            return [future, current]

        def add(self, _record: object) -> None:
            raise AssertionError("existing future state should be updated")

    calls: list[dict[str, object]] = []
    monkeypatch.setattr(
        csrc_funds,
        "enqueue_limit_change",
        lambda _session, **kwargs: calls.append(kwargs),
    )
    state = SubscriptionState(
        code="270042",
        status="limited",
        limit_amount=Decimal("10"),
        currency="人民币",
        effective_date=date(2026, 10, 13),
        source_url="https://example.test/resume.pdf",
    )

    sync_subscription_state(
        StubSession(), 123, state, datetime(2026, 10, 12, 2, tzinfo=UTC)
    )
    sync_subscription_state(
        StubSession(), 123, state, datetime(2026, 10, 12, 3, tzinfo=UTC)
    )

    assert len(calls) == 2
    assert all(call["previous_record"] is current for call in calls)
    assert all(call["repeat"] is True for call in calls)
    assert calls[0]["detected_at"] != calls[1]["detected_at"]


def test_parses_combined_share_limit_in_yuan_and_ignores_dash_flag() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("270042", "某基金A", "A", "人民币", None),
            SummaryShare("006479", "某基金C", "C", "人民币", None),
            SummaryShare("021778", "某基金F", "F", "人民币", None),
            SummaryShare("000055", "某基金A美元", "A", "美元", None),
            SummaryShare("006480", "某基金C美元", "C", "美元", None),
        )
    }

    states = parse_subscription_announcement(
        "暂停大额申购业务公告",
        "暂停大额申购起始日2026年6月1日"
        "下属基金份额的交易代码270042006479021778000055006480"
        "下属分级基金是否暂停大额申购是是-是是2、其他需要提示的事项"
        "申购本基金A类及C类人民币份额业务限额为5.00元，"
        "申购本基金A类及C类美元份额业务限额为20.00美元。",
        shares,
        "https://example.test/limited.pdf",
    )

    assert [(item.code, item.limit_amount) for item in states] == [
        ("270042", Decimal("5.00")),
        ("006479", Decimal("5.00")),
        ("000055", Decimal("20.00")),
        ("006480", Decimal("20.00")),
    ]


def test_parses_amount_limit_announcements_by_share_class() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("016452", "南方纳指100A", "A", "人民币", None),
            SummaryShare("016453", "南方纳指100C", "C", "人民币", None),
            SummaryShare("021000", "南方纳指100I", "I", "人民币", None),
        )
    }
    announcements = [
        (
            DisclosureDocument(
                "关于调整南方纳斯达克100指数发起式证券投资基金（QDII）I类基金份额申购、定投及转换转入业务金额限制的公告",
                "https://example.test/i.pdf",
            ),
            "公告送出日期：2026年7月20日本公司自2026年7月21日起调整"
            "下属基金份额的交易代码016452016453021000"
            "该基金份额的限制金额200元本次调整不涉及本基金A类、C类基金份额。",
        ),
        (
            DisclosureDocument(
                "关于调整南方纳斯达克100指数发起式证券投资基金（QDII）申购、定投及转换转入业务金额限制的公告",
                "https://example.test/ac.pdf",
            ),
            "公告送出日期：2026年7月8日本公司自2026年7月9日起调整"
            "下属基金份额的交易代码016452016453021000"
            "调整后本基金A类、C类基金份额限额10元，I类基金份额仍保持1000元限额不变。",
        ),
    ]

    states, warnings = resolve_subscription_states(
        announcements,
        shares,
        date(2026, 8, 28),
        "https://example.test/detail",
    )

    assert warnings == []
    assert {
        state.code: (state.status, state.limit_amount, state.effective_date)
        for state in states
    } == {
        "016452": ("limited", Decimal("10"), date(2026, 7, 9)),
        "016453": ("limited", Decimal("10"), date(2026, 7, 9)),
        "021000": ("limited", Decimal("200"), date(2026, 7, 21)),
    }


def test_restore_subscription_with_large_limit_stays_limited() -> None:
    shares = {
        "160213": SummaryShare(
            "160213",
            "国泰纳斯达克100指数（QDII）",
            None,
            "人民币",
            None,
        )
    }

    states = parse_subscription_announcement(
        "关于国泰纳斯达克100指数证券投资基金恢复申购及定期定额投资业务（限制大额）的公告",
        "公告送出日期2026年8月18日本基金管理人决定自2026年8月19日起"
        "恢复本基金的申购及定期定额投资业务（限制大额）。"
        "单个基金账户对本基金单日累计金额50.00元以下（含50.00元）的"
        "申购及定期定额投资业务申请，如累计金额超过50.00元，"
        "本基金管理人有权部分或全部确认失败。",
        shares,
        "https://example.test/160213.pdf",
    )

    assert [
        (state.code, state.status, state.limit_amount, state.effective_date)
        for state in states
    ] == [("160213", "limited", Decimal("50.00"), date(2026, 8, 19))]


def test_restore_subscription_with_new_limits_stays_limited_by_share_class() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("270042", "广发纳指100ETF联接人民币A", "A", "人民币", None),
            SummaryShare("006479", "广发纳指100ETF联接人民币C", "C", "人民币", None),
            SummaryShare("021778", "广发纳指100ETF联接人民币F", "F", "人民币", None),
        )
    }

    states = parse_subscription_announcement(
        "广发纳指100ETF联接（QDII）人民币份额恢复申购业务的公告",
        """公告送出日期：2026年10月13日
恢复申购日2026年10月13日
下属分级基金的交易代码270042006479021778
该分级基金是否恢复申购是是是
本基金A类人民币份额、C类人民币份额调整投资者单日单个基金账户
申购（含定期定额和不定额投资）及转换转入本基金该类份额的业务限额为10.00元。
即如投资者申购本基金该类份额的申请金额大于10.00元，超过部分有权确认失败。
本基金F类人民币份额调整投资者单日单个基金账户申购（含定期定额和不定额投资）
及转换转入本基金该类份额的业务限额为100.00元，申请确认规则同上。
""",
        shares,
        "https://example.test/1592653.pdf",
    )

    assert [(state.code, state.status, state.limit_amount) for state in states] == [
        ("270042", "limited", Decimal("10.00")),
        ("006479", "limited", Decimal("10.00")),
        ("021778", "limited", Decimal("100.00")),
    ]


def test_channel_limits_use_direct_amount_and_actual_start_date() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("000834", "大成纳斯达克100ETF联接A", "A", "人民币", None),
            SummaryShare("008971", "大成纳斯达克100ETF联接C", "C", "人民币", None),
        )
    }
    states = parse_subscription_announcement(
        "大成纳斯达克100ETF联接（QDII）调整大额申购公告",
        """公告送出日期：2026年06月03日
调整大额申购起始日 2026年6月4日
限制申购金额（单位：人民币元） 100.00
下属基金份额的交易代码 000834 008971
下属基金份额的限制金额（单位：人民币元） 100.00 100.00
2026年06月04日起，投资人通过本公司直销渠道申购本基金A类或C类份额
单日单个基金账户的申购及定期定额投资累计金额应不超过100元人民币；
2026年06月04日起，投资人通过各代销机构申购本基金A类或C类份额
单日单个基金账户的申购及定期定额投资累计金额应不超过10元人民币。
""",
        shares,
        "https://example.test/notice.pdf",
    )

    assert [
        (state.code, state.limit_amount, state.effective_date, state.channel)
        for state in states
    ] == [
        ("000834", Decimal("100"), date(2026, 6, 4), "全部渠道"),
        ("008971", Decimal("100"), date(2026, 6, 4), "全部渠道"),
    ]


def test_wanjia_channel_limits_use_direct_amount_across_pdf_page_break() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("019441", "万家纳斯达克100指数发起式A", "A", "人民币", None),
            SummaryShare("019442", "万家纳斯达克100指数发起式C", "C", "人民币", None),
        )
    }
    states = parse_subscription_announcement(
        "万家纳斯达克100指数发起式（QDII）调整申购限额公告",
        """调整大额申购起始日 2026年10月21日
下属分级基金的交易代码 019441 019442
下属分级基金的限制申购金额（单位：人民币元） 5.00 5.00
自2026年10月21日起，万家纳斯达克100指数发起式（QDII）A类份额和C类
份额代销渠道单日单个基金账户单笔或多笔申购（含定期定额投资）累计金额限

制调整为5元（不含5元）（A类、C类份额不合并计算）；直销渠道单日单个基金
账户单笔或多笔申购（含定期定额投资）累计金额限制仍为100元（不含100元）
（A类、C类份额不合并计算）。
""",
        shares,
        "https://example.test/1595894.pdf",
    )

    assert [(state.code, state.limit_amount) for state in states] == [
        ("019441", Decimal("100")),
        ("019442", Decimal("100")),
    ]


def test_changxin_notice_reads_separate_rmb_and_usd_prose_limits() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("519981", "长信标普100等权重指数人民币份额", None, "人民币", None),
            SummaryShare("011706", "长信标普100等权重指数美元份额", None, "美元", None),
        )
    }
    states = parse_subscription_announcement(
        "长信标普100等权重指数（QDII）暂停大额申购（含定期定额投资）业务的公告",
        """公告送出日期：2026 年9 月10 日
暂停大额申购起始日 2026 年9 月 11 日
下属分级基金的交易代码 519981 011706
自2026年9月11日起对长信标普100等权重指数（QDII）人民币份额和美元份额
的大额申购（含定期定额投资）业务进行限制，即单日单个基金账户累计申购
（含定期定额投资）长信标普100等权重指数（QDII）人民币份额的金额不超过人民币100元、
长信标普100等权重指数（QDII）美元份额的金额不超过100美元。
""",
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1577140",
    )

    assert [(state.code, state.status, state.limit_amount, state.currency, state.effective_date)
            for state in states] == [
        ("519981", "limited", Decimal("100"), "人民币", date(2026, 9, 11)),
        ("011706", "limited", Decimal("100"), "美元", date(2026, 9, 11)),
    ]


def test_changxin_one_day_pause_restores_previous_limits() -> None:
    shares = {
        share.code: share
        for share in (
            SummaryShare("519981", "长信标普100等权重指数人民币份额", None, "人民币", None),
            SummaryShare("011706", "长信标普100等权重指数美元份额", None, "美元", None),
        )
    }
    pause_url = "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1623444"
    announcements = [
        (
            DisclosureDocument("长信标普100等权重指数暂停申购、赎回、定期定额投资等业务的公告", pause_url),
            "公告送出日期2026年11月24日暂停申购起始日2026年11月26日"
            "恢复申购起始日2026年11月27日"
            "下属分级基金的交易代码519981011706"
            "该分级基金是否暂停/恢复申购是是"
            "本基金自2026年11月27日起恢复申购，届时不再另行公告。",
        ),
        (
            DisclosureDocument("长信标普100等权重指数暂停大额申购公告", "https://example.test/limit.pdf"),
            "暂停大额申购起始日2026年10月28日"
            "下属分级基金的交易代码519981011706"
            "长信标普100等权重指数人民币份额的金额不超过人民币500元、"
            "美元份额的金额不超过100美元。",
        ),
    ]

    parsed = parse_subscription_announcement(
        announcements[0][0].title, announcements[0][1], shares, pause_url
    )
    assert [(state.code, state.status, state.effective_date) for state in parsed] == [
        ("519981", "suspended", date(2026, 11, 26)),
        ("011706", "suspended", date(2026, 11, 26)),
        ("519981", "open", date(2026, 11, 27)),
        ("011706", "open", date(2026, 11, 27)),
    ]

    on_pause_day, warnings = resolve_subscription_states(
        announcements, shares, date(2026, 11, 26), "https://example.test/detail"
    )
    assert warnings == []
    assert [(state.code, state.status, state.limit_amount, state.effective_date)
            for state in on_pause_day] == [
        ("011706", "suspended", None, date(2026, 11, 26)),
        ("519981", "suspended", None, date(2026, 11, 26)),
        ("011706", "limited", Decimal("100"), date(2026, 11, 27)),
        ("519981", "limited", Decimal("500"), date(2026, 11, 27)),
    ]

    after_recovery, warnings = resolve_subscription_states(
        announcements, shares, date(2026, 11, 28), "https://example.test/detail"
    )
    assert warnings == []
    assert [(state.code, state.status, state.limit_amount, state.effective_date)
            for state in after_recovery] == [
        ("011706", "limited", Decimal("100"), date(2026, 11, 27)),
        ("519981", "limited", Decimal("500"), date(2026, 11, 27)),
    ]


def test_subscription_documents_include_amount_limit_titles() -> None:
    html = """
    <a href="instance_show_pdf_id.do?instanceid=1">申购、定投业务金额限制公告</a>
    <a href="instance_show_pdf_id.do?instanceid=2">恢复大额申购公告</a>
    <a href="instance_show_pdf_id.do?instanceid=3">境外节假日申购安排公告</a>
    <a href="instance_show_pdf_id.do?instanceid=4">基金产品资料概要</a>
    """

    assert [document.title for document in subscription_documents(html)] == [
        "申购、定投业务金额限制公告",
        "恢复大额申购公告",
    ]


def test_subscription_documents_exclude_fund_manager_announcements() -> None:
    html = """
    <a name="section6"></a>
    <div>募集信息</div>
    <a href="instance_show_pdf_id.do?instanceid=1">本基金暂停申购公告</a>
    <a name="section7"></a>
    <div>基金管理人公告</div>
    <a href="instance_show_pdf_id.do?instanceid=2">
      关于旗下部分货币基金恢复申购业务的公告
    </a>
    """

    assert [document.title for document in subscription_documents(html)] == [
        "本基金暂停申购公告"
    ]


def test_unknown_subscription_state_is_not_assumed_open() -> None:
    shares = {
        "016452": SummaryShare("016452", "南方纳指100A", "A", "人民币", None)
    }

    states, warnings = resolve_subscription_states(
        [],
        shares,
        date(2026, 8, 28),
        "https://example.test/detail",
    )

    assert states == []
    assert warnings == []


def test_discovers_usd_cash_share_from_subscription_announcement() -> None:
    document = DisclosureDocument("暂停大额申购公告", "https://example.test/a.pdf")
    shares = discover_subscription_shares(
        [
            (
                document,
                "下属分级基金的交易代码040046040047014978040048"
                "分别为A类人民币基金份额（基金代码：040046），"
                "A类美元现钞基金份额（基金代码：040047），"
                "C类人民币基金份额（基金代码：014978），"
                "A类美元现汇基金份额（基金代码：040048）。",
            )
        ],
        "华安纳斯达克100ETF联接（QDII）",
    )

    assert shares["040048"][0] == SummaryShare(
        "040048",
        "华安纳斯达克100ETF联接（QDII）A（美元现汇）",
        "A",
        "美元",
        "现汇",
    )


def test_discovers_exact_share_names_from_subscription_announcement() -> None:
    document = DisclosureDocument("暂停申购公告", "https://example.test/a.pdf")
    shares = discover_subscription_shares(
        [
            (
                document,
                "下属分级基金的基金简称"
                "博时标普500ETF联接A（人民币）"
                "博时标普500ETF联接A（美元现汇）"
                "下属分级基金的交易代码050025013425"
                "金额单位人民币元美元下属基金份额的限制申购金额",
            )
        ],
        "博时标普500ETF联接",
    )

    assert shares["050025"][0].display_name == "博时标普500ETF联接A（人民币）"
    assert shares["013425"][0].display_name == "博时标普500ETF联接A（美元现汇）"


def test_discovers_share_names_when_catalog_short_name_uses_combined_classes() -> None:
    document = DisclosureDocument("调整大额申购公告", "https://example.test/a.pdf")
    product_name = "华泰柏瑞纳斯达克100ETF发起式联接（QDII）"
    shares = discover_subscription_shares(
        [
            (
                document,
                "基金简称"
                f"{product_name}基金主代码019524"
                "下属分级基金的基金简称"
                f"{product_name}A{product_name}C{product_name}I"
                "下属分级基金的交易代码019524019525022664"
                "该分级基金是否限制大额申购是是是",
            )
        ],
        f"{product_name}A/C",
    )

    assert [shares[code][0] for code in ("019524", "019525", "022664")] == [
        SummaryShare("019524", f"{product_name}A", "A", "人民币", None),
        SummaryShare("019525", f"{product_name}C", "C", "人民币", None),
        SummaryShare("022664", f"{product_name}I", "I", "人民币", None),
    ]


def test_discovers_names_from_pdf_table_with_row_major_suffixes() -> None:
    document = DisclosureDocument("调整大额申购公告", "https://example.test/a.pdf")
    product_name = "汇添富纳斯达克100ETF发起式联接（QDII）"
    shares = discover_subscription_shares(
        [
            (
                document,
                "下属基金份额的基金简称"
                f"{product_name}{product_name}{product_name}{product_name}{product_name}"
                "人民币A人民币C美元现钞美元现汇人民币E"
                "下属基金份额的交易代码018966018967018969018968021773"
                "金额单位人民币元人民币元美元美元人民币元"
                "下属基金份额的限制申购金额100010001501501000",
            )
        ],
        product_name,
    )

    assert [shares[code][0].display_name for code in shares] == [
        f"{product_name}人民币A",
        f"{product_name}人民币C",
        f"{product_name}美元现钞",
        f"{product_name}美元现汇",
        f"{product_name}人民币E",
    ]
    assert shares["021773"][0] == SummaryShare(
        "021773",
        f"{product_name}人民币E",
        "E",
        "人民币",
        None,
    )


def test_discovers_richer_names_after_a_less_specific_announcement() -> None:
    generic = DisclosureDocument("暂停申购公告", "https://example.test/old.pdf")
    exact = DisclosureDocument("调整大额申购公告", "https://example.test/new.pdf")
    shares = discover_subscription_shares(
        [
            (
                generic,
                "下属分级基金的简称摩根标普500指数(QDII)"
                "下属分级基金的交易代码017641019305",
            ),
            (
                exact,
                "下属分级基金的基金简称"
                "摩根标普500指数(QDII)人民币A"
                "摩根标普500指数(QDII)人民币C"
                "下属分级基金的交易代码017641019305",
            ),
        ],
        "摩根标普500指数发起式(QDII)",
    )

    assert shares["017641"][0] == SummaryShare(
        "017641", "摩根标普500指数(QDII)人民币A", "A", "人民币", None
    )
    assert shares["019305"][0] == SummaryShare(
        "019305", "摩根标普500指数(QDII)人民币C", "C", "人民币", None
    )


def test_parses_quarterly_share_scales() -> None:
    text = """
    博时标普500ETF联接2026年第2季度报告
    下属分级基金的交易代码 050025 006075 018738
    4.期末基金资产净值
    6,466,845,879.52 1,285,578,443.52 2,304,202,372.31
    5.期末基金份额净值 5.1 4.9 1.2
    """

    scales = parse_quarterly_scales(text)

    assert [item.share_code for item in scales] == [
        "050025",
        "006075",
        "018738",
    ]
    assert {item.report_date for item in scales} == {date(2026, 6, 30)}
    assert scales[0].amount_cny == Decimal("6466845879.52")


def test_parses_fees_after_long_etf_deduction_description() -> None:
    summary = parse_product_summary(
        "基金代码001052业绩比较基准中证500指数收益率风险收益特征较高风险"
        "管理费按前一日基金资产净值扣除基金资产中目标ETF份额所对应资产"
        "净值后剩余部分的年费率计提，并按基金合同约定每日计算和支付。0.15%"
        "托管费按前一日基金资产净值扣除目标ETF对应资产后计提。0.05%"
    )

    assert summary.rates["management"] == Decimal("0.15")
    assert summary.rates["custody"] == Decimal("0.05")


def test_parses_single_share_report_with_main_code_and_chinese_year() -> None:
    scales = parse_quarterly_scales(
        "某基金二0二六年第2季度报告基金主代码001241"
        "4.期末基金资产净值133,322,757.45"
        "5.期末基金份额净值0.9895"
    )

    assert scales == [
        ScaleRecord("001241", date(2026, 6, 30), Decimal("133322757.45"))
    ]


def test_parses_scale_when_next_heading_is_split_by_page_text() -> None:
    scales = parse_quarterly_scales(
        "某基金2026年第2季度报告"
        "下属分级基金的交易代码016532016533021838"
        "4.期末基金资产净值"
        "2,076,998,722.981,640,123,827.7824,300,350.52"
        "5.期末基金份2.23332.20902.2139额净值"
    )

    assert [item.amount_cny for item in scales] == [
        Decimal("2076998722.98"),
        Decimal("1640123827.78"),
        Decimal("24300350.52"),
    ]


def _morgan_sp500_shares() -> dict[str, SummaryShare]:
    return {
        share.code: share
        for share in (
            SummaryShare(
                "017641", "摩根标普500指数(QDII)人民币A", "A", "人民币", None
            ),
            SummaryShare(
                "017642", "摩根标普500指数(QDII)美钞", "A", "美元", "现钞"
            ),
            SummaryShare(
                "017643", "摩根标普500指数(QDII)美汇", "A", "美元", "现汇"
            ),
            SummaryShare(
                "019305", "摩根标普500指数(QDII)人民币C", "C", "人民币", None
            ),
        )
    }


def test_manager_rule_table_parses_per_share_statuses() -> None:
    text = """摩根基金管理（中国）有限公司关于旗下部分基金调整申购、定期定额投资及
转换转入业务限制规则的公告
为保护基金份额持有人利益， 保障基金平稳运作， 摩根基金管理（中国）有
限公司自 2026 年 12 月 18 日起， 调整旗下部分基金申购（含定期定额投资及转
换转入，下同）业务规则。具体情况如下：
一、适用基金及限制规则
序号 份额代码 份额简称 限制规则
1
017641 摩根标普500 指数(QDII)人民币A
代销机构：限额1 元
直销机构：暂停申购
019305 摩根标普500 指数(QDII)人民币C 暂停申购
017642 摩根标普500 指数(QDII)美钞 暂停申购
017643 摩根标普500 指数(QDII)美汇 暂停申购
2
019172 摩根纳斯达克 100 指数(QDII) 人民币 A
代销机构：限额1 元
直销机构：暂停申购
二、特别提示
1、上述各基金自 2026 年 12 月 18 日起，按照上表规则对申购、
定期定额投资及转换转入业务进行限制。
"""

    states = parse_subscription_announcement(
        "摩根基金管理（中国）有限公司关于旗下部分基金调整申购、"
        "定期定额投资及转换转入业务限制规则的公告",
        text,
        _morgan_sp500_shares(),
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1648219",
    )

    assert [
        (state.code, state.status, state.limit_amount, state.currency, state.effective_date)
        for state in states
    ] == [
        ("017641", "suspended", None, "人民币", date(2026, 12, 18)),
        ("019305", "suspended", None, "人民币", date(2026, 12, 18)),
        ("017642", "suspended", None, "美元", date(2026, 12, 18)),
        ("017643", "suspended", None, "美元", date(2026, 12, 18)),
    ]


def test_manager_rule_table_keeps_numeric_limit_when_only_distributor_limits() -> None:
    shares = _morgan_sp500_shares()
    text = """关于旗下部分基金调整申购业务限制规则的公告
自 2026 年 12 月 18 日起，对旗下部分基金申购业务进行限制：
一、适用基金及限制规则
序号 份额代码 份额简称 限制规则
1
017641 摩根标普500 指数(QDII)人民币A
代销机构：限额1 元
019305 摩根标普500 指数(QDII)人民币C 暂停申购
二、特别提示
"""
    states = parse_subscription_announcement(
        "关于旗下部分基金调整申购业务限制规则的公告",
        text,
        shares,
        "https://example.test/manager-notice.pdf",
    )

    assert [
        (state.code, state.status, state.limit_amount) for state in states
    ] == [
        ("017641", "limited", Decimal("1")),
        ("019305", "suspended", None),
    ]


def test_manager_announcement_requires_named_share_code() -> None:
    shares = _morgan_sp500_shares()
    text = """摩根基金管理（中国）有限公司
关于旗下部分基金暂停申购、赎回、转换及定期定额投资业务的公告
因香港恶劣天气原因， 香港证券及衍生产品市场2024年9月6日全日暂停交易。
适用基金列表如下：
序号 基金名称
1 摩根香港精选港股通混合型证券投资基金
2 摩根标普港股通低波红利指数型证券投资基金
摩根基金管理（中国）有限公司 2024 年 9 月 6 日
"""
    states = parse_subscription_announcement(
        "关于旗下部分基金暂停申购、赎回、转换及定期定额投资业务的公告",
        text,
        shares,
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1155843",
        require_share_code=True,
    )
    assert states == []

    document = DisclosureDocument(
        "关于旗下部分基金暂停申购、赎回、转换及定期定额投资业务的公告",
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1155843",
        manager_level=True,
    )
    resolved, warnings = resolve_subscription_states(
        [(document, text)],
        shares,
        date(2026, 12, 18),
        "http://eid.csrc.gov.cn/fund/disclose/fund_detail.do?fundId=12471",
    )
    assert resolved == []
    assert warnings == []


def test_resolve_scopes_manager_rule_table_to_listed_shares() -> None:
    shares = _morgan_sp500_shares()
    document = DisclosureDocument(
        "摩根基金管理（中国）有限公司关于旗下部分基金调整申购、"
        "定期定额投资及转换转入业务限制规则的公告",
        "http://eid.csrc.gov.cn/fund/disclose/instance_show_pdf_id.do?instanceid=1648219",
        manager_level=True,
    )
    text = """自 2026 年 12 月 18 日起调整申购业务规则。
一、适用基金及限制规则
序号 份额代码 份额简称 限制规则
1
017641 摩根标普500 指数(QDII)人民币A
代销机构：限额1 元
直销机构：暂停申购
019305 摩根标普500 指数(QDII)人民币C 暂停申购
017642 摩根标普500 指数(QDII)美钞 暂停申购
017643 摩根标普500 指数(QDII)美汇 暂停申购
二、特别提示
"""
    resolved, warnings = resolve_subscription_states(
        [(document, text)],
        shares,
        date(2026, 12, 18),
        "http://eid.csrc.gov.cn/fund/disclose/fund_detail.do?fundId=12471",
    )

    assert [
        (state.code, state.status, state.effective_date)
        for state in resolved
    ] == [
        ("017641", "suspended", date(2026, 12, 18)),
        ("017642", "suspended", date(2026, 12, 18)),
        ("017643", "suspended", date(2026, 12, 18)),
        ("019305", "suspended", date(2026, 12, 18)),
    ]
    assert warnings == []


def test_manager_announcement_title_filter_skips_non_trading_and_fee_discounts() -> None:
    assert _is_subscription_limit_title(
        "摩根基金管理（中国）有限公司关于旗下部分基金调整申购、"
        "定期定额投资及转换转入业务限制规则的公告"
    )
    assert _is_subscription_limit_title("本基金暂停申购公告")
    assert not _is_subscription_limit_title(
        "关于旗下部分基金2026年非港股通交易日暂停申购、赎回等业务的公告"
    )
    assert not _is_subscription_limit_title(
        "关于旗下部分基金暂停参加各代销机构申购费率优惠活动的公告"
    )
    assert not _is_subscription_limit_title(
        "关于新增金融街证券股份有限公司为旗下交易型开放式指数基金"
        "申购赎回代理券商的公告"
    )


class _FakeManagerAnnouncementStore:
    def __init__(self) -> None:
        self.companies: dict[str, dict] = {}

    def load(self, company_code: str):
        entry = self.companies.get(company_code)
        if entry is None:
            return None
        return (
            entry["name"],
            entry["fetchedThrough"],
            [dict(document) for document in entry["documents"]],
        )

    def save(
        self,
        company_code: str,
        company_name: str,
        fetched_through,
        documents: list[dict],
    ) -> None:
        self.companies[company_code] = {
            "name": company_name,
            "fetchedThrough": fetched_through,
            "documents": [dict(document) for document in documents],
        }


class _FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self.payload


class _FakeClient:
    def __init__(self, pages: list[dict]) -> None:
        self.pages = list(pages)
        self.calls: list[dict] = []

    def get(self, url: str, params: dict) -> _FakeResponse:
        self.calls.append({"url": url, "params": params})
        return _FakeResponse(self.pages.pop(0))


def _window_start(client: _FakeClient) -> str:
    query = json.loads(client.calls[0]["params"]["aoData"])
    return next(
        item["value"] for item in query if item["name"] == "startUploadDate"
    )


def test_manager_company_identity_and_document_fetch_pagination(monkeypatch) -> None:
    detail_html = (
        '<a href="advanced_search_comp.html?queryType=1&code=50380000'
        '&compShortName=%E6%91%A9%E6%A0%B9">更多</a>'
    )
    assert manager_company_identity(detail_html) == ("50380000", "摩根")

    relevant_title = (
        "摩根基金管理（中国）有限公司关于旗下部分基金调整申购、"
        "定期定额投资及转换转入业务限制规则的公告"
    )
    other_relevant = "本基金暂停申购公告"
    ignored = "关于旗下部分基金2026年非港股通交易日暂停申购、赎回等业务的公告"
    page_one = {
        "iTotalRecords": 21,
        "aaData": [
            {"reportName": relevant_title, "uploadInfoId": 1648219},
            *[
                {"reportName": ignored, "uploadInfoId": 1000 + index}
                for index in range(19)
            ],
        ],
    }
    page_two = {
        "iTotalRecords": 21,
        "aaData": [{"reportName": other_relevant, "uploadInfoId": 1155843}],
    }

    monkeypatch.setattr(
        csrc_funds,
        "fetch_disclosure_text",
        lambda client, document: f"text:{document.title}",
    )
    store = _FakeManagerAnnouncementStore()
    cache: dict = {}
    client = _FakeClient([page_one, page_two])
    documents, warnings = csrc_funds._manager_subscription_documents(
        client,
        detail_html,
        date(2026, 12, 18),
        store=store,
        cache=cache,
    )
    assert _window_start(client) == "2025-12-18"

    assert warnings == []
    assert [document.title for document, _ in documents] == [
        relevant_title,
        other_relevant,
    ]
    assert all(document.manager_level for document, _ in documents)
    assert [text for _, text in documents] == [
        f"text:{relevant_title}",
        f"text:{other_relevant}",
    ]
    assert "50380000:摩根" in cache
    assert store.companies["50380000"]["fetchedThrough"] == date(2026, 12, 18)

    cached, cached_warnings = csrc_funds._manager_subscription_documents(
        _FakeClient([]),
        detail_html,
        date(2026, 12, 18),
        store=store,
        cache=cache,
    )
    assert cached == documents
    assert cached_warnings == warnings


def test_manager_announcement_cache_is_incremental_and_backfills(
    monkeypatch,
) -> None:
    detail_html = (
        '<a href="advanced_search_comp.html?queryType=1&code=50380000'
        '&compShortName=%E6%91%A9%E6%A0%B9">更多</a>'
    )
    old_title = "本基金暂停申购公告"
    new_title = "本基金恢复申购公告"
    fetched_titles: list[str] = []

    def fake_fetch(client, document):
        fetched_titles.append(document.title)
        return f"text:{document.title}"

    monkeypatch.setattr(csrc_funds, "fetch_disclosure_text", fake_fetch)

    def page(rows: list[dict]) -> _FakeClient:
        return _FakeClient([{"iTotalRecords": len(rows), "aaData": rows}])

    store = _FakeManagerAnnouncementStore()
    first = page([
        {
            "reportName": old_title,
            "uploadInfoId": 1,
            "reportSendDate": "2026-12-18",
        }
    ])
    documents, warnings = csrc_funds._manager_subscription_documents(
        first, detail_html, date(2026, 12, 18), store=store, cache={}
    )
    assert warnings == []
    assert _window_start(first) == "2025-12-18"
    assert [document.title for document, _ in documents] == [old_title]
    assert fetched_titles == [old_title]

    second = page([
        {
            "reportName": new_title,
            "uploadInfoId": 2,
            "reportSendDate": "2026-12-19",
        },
        {
            "reportName": old_title,
            "uploadInfoId": 1,
            "reportSendDate": "2026-12-18",
        },
    ])
    documents, warnings = csrc_funds._manager_subscription_documents(
        second, detail_html, date(2026, 12, 19), store=store, cache={}
    )
    assert warnings == []
    assert _window_start(second) == "2026-12-13"
    # The cached PDF is not downloaded again; only the new one is fetched.
    assert fetched_titles == [old_title, new_title]
    assert [document.title for document, _ in documents] == [
        new_title,
        old_title,
    ]
    assert store.companies["50380000"]["fetchedThrough"] == date(2026, 12, 19)

    # After a long gap the incremental window starts at the cached
    # watermark so no announcement is skipped.
    third = page([])
    documents, warnings = csrc_funds._manager_subscription_documents(
        third, detail_html, date(2026, 12, 30), store=store, cache={}
    )
    assert warnings == []
    assert _window_start(third) == "2026-12-19"
    assert fetched_titles == [old_title, new_title]
    assert [document.title for document, _ in documents] == [
        new_title,
        old_title,
    ]
    assert store.companies["50380000"]["fetchedThrough"] == date(2026, 12, 30)


def test_manager_announcement_cache_does_not_advance_on_pdf_failure(
    monkeypatch,
) -> None:
    detail_html = (
        '<a href="advanced_search_comp.html?queryType=1&code=50380000'
        '&compShortName=%E6%91%A9%E6%A0%B9">更多</a>'
    )
    title = "本基金暂停申购公告"
    payload = {
        "iTotalRecords": 1,
        "aaData": [
            {
                "reportName": title,
                "uploadInfoId": 1,
                "reportSendDate": "2026-12-18",
            }
        ],
    }
    attempts = 0

    def failing_fetch(client, document):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("PDF download failed")
        return "text:ok"

    monkeypatch.setattr(csrc_funds, "fetch_disclosure_text", failing_fetch)

    store = _FakeManagerAnnouncementStore()
    documents, warnings = csrc_funds._manager_subscription_documents(
        _FakeClient([payload]),
        detail_html,
        date(2026, 12, 18),
        store=store,
        cache={},
    )
    assert documents == []
    assert warnings and "PDF download failed" in warnings[0]
    assert store.companies["50380000"]["fetchedThrough"] is None

    documents, warnings = csrc_funds._manager_subscription_documents(
        _FakeClient([payload]),
        detail_html,
        date(2026, 12, 19),
        store=store,
        cache={},
    )
    assert warnings == []
    assert [document.title for document, _ in documents] == [title]
    assert store.companies["50380000"]["fetchedThrough"] == date(2026, 12, 19)
