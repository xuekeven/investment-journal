import assert from "node:assert/strict";
import test from "node:test";

import {
  calculateQdiiPurchaseLimits,
  calculateSubscriptionLimitTotals,
  EXCHANGES,
  filterFundRows,
  groupFundRowsByIndex,
  latestTradingDataDate,
  sortFundRows,
  VENUES,
} from "./fund-list.ts";
import type { FundComparisonRow } from "./types.ts";
import {
  calculateHoldingAssetAndPrincipal,
  calculateHoldingProfitLoss,
  calculateHoldingProfitTotal,
  calculateHoldingReturnRate,
  calculateRecurringInvestmentTotals,
  formatFundTagLabel,
  holdingCurrentPrice,
  prepareTaggedFundUpdate,
} from "./fund-tag-values.ts";

function fund(overrides: Partial<FundComparisonRow>): FundComparisonRow {
  return {
    id: "share-1",
    productId: "product-1",
    code: "510500",
    displayName: "中证500ETF",
    fundCompany: "示例基金",
    indexId: "csi-500",
    productStructure: "ETF",
    tradingVenue: "场内",
    investmentScope: ["中国内地"],
    trackingMethod: "被动指数",
    exactBenchmark: "中证500指数",
    shareClass: null,
    currency: "人民币",
    subscriptionStatus: null,
    subscriptionLimitAmount: null,
    subscriptionLimitCurrency: null,
    nextSubscriptionStatus: null,
    nextSubscriptionLimitAmount: null,
    nextSubscriptionLimitCurrency: null,
    nextSubscriptionEffectiveFrom: null,
    exchange: "上交所",
    managementFee: 0.15,
    custodyFee: 0.05,
    salesServiceFee: null,
    expenseRate: 0.2,
    closePrice: 8,
    closeDate: "2026-08-18",
    nav: 8,
    navDate: "2026-08-18",
    estimatedDeviation: 0,
    scaleBillionCny: 100,
    scaleDate: "2026-08-18",
    returns: [],
    dataStatus: "verified",
    sourceName: "示例来源",
    sourceUrl: null,
    sourceTime: null,
    note: null,
    tags: [],
    holdingAmount: null,
    holdingCost: null,
    recurringAmount: null,
    ...overrides,
  };
}

test("filters funds by venue, exchange, and normalized search text", () => {
  const rows = [
    fund({ code: "510500", displayName: "中证500ETF" }),
    fund({
      id: "share-2",
      code: "000478",
      displayName: "中证500指数A",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      exchange: null,
      shareClass: "A",
    }),
  ];

  assert.deepEqual(
    filterFundRows(rows, {
      venue: "场内",
      exchanges: ["上交所"],
      shareClasses: [],
      currencies: [],
      subscriptionStatuses: [],
      taggedOnly: false,
      query: "etf",
    }).map((item) => item.code),
    ["510500"],
  );
});

test("filters off-exchange funds by subscription status", () => {
  const rows = [
    fund({
      code: "000001",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      exchange: null,
      subscriptionStatus: "open",
    }),
    fund({
      id: "share-2",
      code: "000002",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      exchange: null,
      subscriptionStatus: "suspended",
    }),
    fund({
      id: "share-3",
      code: "000003",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      exchange: null,
      subscriptionStatus: "limited",
    }),
  ];

  const filters = {
    venue: "场外" as const,
    exchanges: [],
    shareClasses: [],
    currencies: [],
    subscriptionStatuses: ["开放"],
    taggedOnly: false,
    query: "",
  };

  assert.deepEqual(filterFundRows(rows, filters).map((item) => item.code), [
    "000001", "000003",
  ]);
  assert.deepEqual(
    filterFundRows(rows, { ...filters, subscriptionStatuses: ["暂停"] })
      .map((item) => item.code),
    ["000002"],
  );
});

test("filters both exchange and off-exchange funds by any user tag", () => {
  const rows = [
    fund({ code: "510490" }),
    fund({ code: "510500", tags: ["favorite"] }),
    fund({ id: "share-2", code: "510510", tags: ["holding"] }),
    fund({ id: "share-3", code: "510520", tags: ["favorite", "holding"] }),
    fund({
      id: "share-4",
      code: "000001",
      tradingVenue: "场外",
      exchange: null,
      tags: ["holding"],
    }),
  ];

  assert.deepEqual(
    filterFundRows(rows, {
      venue: "场内",
      exchanges: [],
      shareClasses: [],
      currencies: [],
      subscriptionStatuses: [],
      taggedOnly: true,
      query: "",
    }).map((item) => item.code),
    ["510500", "510510", "510520"],
  );

  assert.deepEqual(
    filterFundRows(rows, {
      venue: "场外",
      exchanges: [],
      shareClasses: [],
      currencies: [],
      subscriptionStatuses: [],
      taggedOnly: true,
      query: "",
    }).map((item) => item.code),
    ["000001"],
  );
});

test("uses only returned quote and NAV dates for the displayed trade date", () => {
  assert.equal(
    latestTradingDataDate([
      fund({
        closeDate: "2026-08-26",
        navDate: "2026-08-25",
        scaleDate: "2026-08-27",
      }),
    ]),
    "2026-08-26",
  );
  assert.equal(
    latestTradingDataDate([
      fund({
        closeDate: null,
        navDate: null,
        scaleDate: "2026-08-27",
        sourceTime: "2026-08-27T20:00:00+08:00",
      }),
    ]),
    null,
  );
  assert.equal(
    latestTradingDataDate([
      fund({
        code: "off-exchange",
        closeDate: null,
        navDate: "2026-08-25",
        scaleDate: "2026-08-27",
      }),
      fund({
        id: "share-2",
        closeDate: "2026-08-26",
        navDate: "2026-08-24",
      }),
    ]),
    "2026-08-26",
  );
});

test("sums visible off-exchange QDII purchase limits by currency", () => {
  const rows = [
    fund({
      code: "000001",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      investmentScope: ["QDII"],
      exchange: null,
      subscriptionStatus: "limited",
      subscriptionLimitAmount: 120,
      subscriptionLimitCurrency: "人民币",
    }),
    fund({
      code: "000002",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      investmentScope: ["QDII"],
      exchange: null,
      subscriptionStatus: "limited",
      subscriptionLimitAmount: 80,
      subscriptionLimitCurrency: "人民币",
    }),
    fund({
      code: "000003",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      investmentScope: ["QDII"],
      currency: "美元",
      exchange: null,
      subscriptionStatus: "limited",
      subscriptionLimitAmount: 40,
      subscriptionLimitCurrency: "美元",
    }),
    fund({
      code: "000004",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      investmentScope: ["QDII"],
      exchange: null,
      subscriptionStatus: "open",
      subscriptionLimitAmount: null,
    }),
    fund({
      code: "000005",
      tradingVenue: "场外",
      productStructure: "普通开放式指数基金",
      investmentScope: ["中国内地"],
      exchange: null,
      subscriptionStatus: "limited",
      subscriptionLimitAmount: 999,
      subscriptionLimitCurrency: "人民币",
    }),
  ];

  assert.deepEqual(calculateQdiiPurchaseLimits(rows), {
    hasQdii: true,
    cny: 200,
    usd: 40,
  });
});

test("groups tagged funds by index while preserving the displayed order", () => {
  const rows = [
    fund({ id: "sp-1", code: "017641", indexId: "sp-500" }),
    fund({ id: "sp-2", code: "017643", indexId: "sp-500" }),
    fund({ id: "nasdaq-1", code: "019172", indexId: "nasdaq-100" }),
    fund({ id: "sp-3", code: "019305", indexId: "sp-500" }),
  ];

  assert.deepEqual(
    groupFundRowsByIndex(rows).map((group) => ({
      indexId: group.indexId,
      codes: group.funds.map((item) => item.code),
    })),
    [
      { indexId: "sp-500", codes: ["017641", "017643", "019305"] },
      { indexId: "nasdaq-100", codes: ["019172"] },
    ],
  );
});

test("sums recurring subscription limits by currency", () => {
  const rows = [
    fund({
      id: "cny-a",
      tradingVenue: "场外",
      subscriptionStatus: "limited",
      subscriptionLimitAmount: 10,
      subscriptionLimitCurrency: "人民币",
    }),
    fund({
      id: "usd",
      tradingVenue: "场外",
      currency: "美元",
      subscriptionStatus: "limited",
      subscriptionLimitAmount: 1,
      subscriptionLimitCurrency: "美元",
    }),
    fund({
      id: "cny-c",
      tradingVenue: "场外",
      subscriptionStatus: "limited",
      subscriptionLimitAmount: 10,
      subscriptionLimitCurrency: "人民币",
    }),
    fund({
      id: "open",
      tradingVenue: "场外",
      subscriptionStatus: "open",
      subscriptionLimitAmount: null,
    }),
  ];

  assert.deepEqual(calculateSubscriptionLimitTotals(rows), { cny: 20, usd: 1 });
});

test("sorts numeric values while keeping missing values last", () => {
  const rows = [
    fund({ code: "3", expenseRate: null }),
    fund({ id: "share-2", code: "2", expenseRate: 0.5 }),
    fund({ id: "share-3", code: "1", expenseRate: 0.2 }),
  ];

  assert.deepEqual(
    sortFundRows(rows, "expenseRate", "asc").map((item) => item.code),
    ["1", "2", "3"],
  );
  assert.deepEqual(
    sortFundRows(rows, "expenseRate", "desc").map((item) => item.code),
    ["2", "1", "3"],
  );
});

test("formats holding and recurring values while preserving explicit zero", () => {
  const cnyFund = fund({ holdingAmount: 0, recurringAmount: 0 });
  const usdFund = fund({
    id: "share-usd",
    code: "017643",
    currency: "美元",
    recurringAmount: 3,
  });

  assert.equal(formatFundTagLabel(cnyFund, "holding"), "持有0份额");
  assert.equal(formatFundTagLabel(fund({ holdingAmount: 1031.81, holdingCost: 1.25 }), "holding"), "持有1,031.81份额，成本1.25");
  assert.equal(formatFundTagLabel(cnyFund, "recurring"), "定投0人民币");
  assert.equal(formatFundTagLabel(usdFund, "recurring"), "定投3美元");
  assert.equal(formatFundTagLabel(fund({}), "holding"), "持有");
  assert.deepEqual(calculateRecurringInvestmentTotals([cnyFund, usdFund]), {
    cny: 0,
    usd: 3,
    hasCny: true,
    hasUsd: true,
  });
});

test("holding profit uses the venue's current price and needs complete data", () => {
  const exchangeFund = fund({ closePrice: 1.02, nav: 0.99, holdingAmount: 2250, holdingCost: 1 });
  const offExchangeFund = fund({ tradingVenue: "场外", closePrice: 1.02, nav: 0.89, holdingAmount: 400, holdingCost: 1 });
  assert.equal(holdingCurrentPrice(exchangeFund), 1.02);
  assert.equal(calculateHoldingProfitLoss(exchangeFund), 45);
  assert.equal(calculateHoldingReturnRate(exchangeFund), 2);
  assert.equal(holdingCurrentPrice(offExchangeFund), 0.89);
  assert.equal(calculateHoldingProfitLoss(offExchangeFund), -44);
  assert.equal(calculateHoldingReturnRate(offExchangeFund), -11);
  assert.equal(calculateHoldingProfitLoss(fund({ nav: null, tradingVenue: "场外", holdingAmount: 1, holdingCost: 1 })), null);
  assert.equal(calculateHoldingProfitLoss(fund({ holdingAmount: 1, holdingCost: null })), null);
  assert.equal(calculateHoldingReturnRate(fund({ holdingAmount: 1, holdingCost: 0 })), null);
  assert.equal(calculateHoldingReturnRate(fund({ holdingAmount: 0, holdingCost: 1 })), null);
});

test("holding asset and principal use shares, venue price, and cost independently", () => {
  const exchangeFund = fund({ closePrice: 2, nav: 9, holdingAmount: 10, holdingCost: 1.5 });
  assert.deepEqual(calculateHoldingAssetAndPrincipal(exchangeFund), { asset: 20, principal: 15 });
  assert.deepEqual(calculateHoldingAssetAndPrincipal(exchangeFund, 4, 3), { asset: 8, principal: 12 });
  assert.deepEqual(calculateHoldingAssetAndPrincipal(fund({ tradingVenue: "场外", nav: null, holdingAmount: 10, holdingCost: 1.5 })), {
    asset: null, principal: 15,
  });
  assert.deepEqual(calculateHoldingAssetAndPrincipal(fund({ holdingAmount: null, holdingCost: 1.5 })), {
    asset: null, principal: null,
  });
});

test("holding total converts USD profit to CNY and excludes incomplete positions", () => {
  const cny = fund({ code: "000001", closePrice: 2, holdingCost: 1, holdingAmount: 10 });
  const usd = fund({ code: "000002", currency: "美元", tradingVenue: "场外", nav: 0.8, holdingCost: 1, holdingAmount: 5 });
  const missing = fund({ code: "000003", holdingCost: null, holdingAmount: 10 });
  assert.deepEqual(calculateHoldingProfitTotal([cny, usd, missing], 7), {
    total: 3, included: 2, omitted: 1, needsRate: true,
  });
  assert.equal(calculateHoldingProfitTotal([cny, usd], null).total, null);
});

test("removing one fund tag preserves the other tags and their values", () => {
  const tagged = fund({
    tags: ["favorite", "holding", "recurring"],
    holdingAmount: 1031.81,
    holdingCost: 1.25,
    recurringAmount: 200,
  });
  assert.deepEqual(prepareTaggedFundUpdate(tagged, "favorite", { amount: null, remove: true }), {
    tags: ["holding", "recurring"], holdingAmount: 1031.81, holdingCost: 1.25, recurringAmount: 200,
  });
  assert.deepEqual(prepareTaggedFundUpdate(tagged, "holding", { amount: null, remove: true }), {
    tags: ["favorite", "recurring"], holdingAmount: null, holdingCost: null, recurringAmount: 200,
  });
  assert.deepEqual(prepareTaggedFundUpdate(tagged, "recurring", { amount: null, remove: true }), {
    tags: ["favorite", "holding"], holdingAmount: 1031.81, holdingCost: 1.25, recurringAmount: null,
  });
  assert.deepEqual(prepareTaggedFundUpdate(tagged, "holding", { amount: 1000, cost: 1.4 }), {
    tags: ["favorite", "holding", "recurring"], holdingAmount: 1000, holdingCost: 1.4, recurringAmount: 200,
  });
});

test("sorts fund shares by display name in both directions", () => {
  const rows = [
    fund({ code: "3", displayName: "华夏中证500ETF联接A" }),
    fund({ id: "share-2", code: "2", displayName: "嘉实中证500ETF联接A" }),
    fund({ id: "share-3", code: "1", displayName: "天弘中证500ETF联接A" }),
  ];

  assert.deepEqual(
    sortFundRows(rows, "name", "asc").map((item) => item.code),
    ["3", "2", "1"],
  );
  assert.deepEqual(
    sortFundRows(rows, "name", "desc").map((item) => item.code),
    ["1", "2", "3"],
  );
});

test("offers only explicit trading venue filters", () => {
  assert.deepEqual(VENUES, ["场内", "场外"]);
  assert.deepEqual(EXCHANGES, ["上交所", "深交所"]);
});
