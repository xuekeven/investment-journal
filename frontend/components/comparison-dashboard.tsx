"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { getComparison, getFunds, getIndices, getIndexSettings, getTaggedFunds, updateFundTags } from "@/lib/api";
import {
  keepAvailable,
  readFilterPreferences,
  writeFilterPreferences,
} from "@/lib/filter-preferences";
import { useModalScrollLock } from "@/lib/use-modal-scroll-lock";
import {
  calculateQdiiPurchaseLimits,
  EXCHANGES,
  filterFundRows,
  sortFundRows,
  SUBSCRIPTION_STATUS_OPTIONS,
  VENUES,
} from "@/lib/fund-list";
import type { FundSortKey, SortDirection, VenueFilter } from "@/lib/fund-list";
import { calculateRecurringInvestmentTotals, prepareTaggedFundUpdate } from "@/lib/fund-tag-values";
import type {
  DataFreshness,
  FundComparisonRow,
  FundTag,
  FundTagState,
  IndexSummary,
  IndexCollectionConfig,
} from "@/lib/types";
import { CloseIcon, MarkIcon, SearchIcon, SettingsIcon } from "./icons";
import { ComparisonView } from "./comparison-view";
import { FundCards, FundTable } from "./fund-table";
import { FundBlacklistDialog } from "./fund-blacklist-dialog";
import { ShareClassHelpDialog } from "./share-class-help-dialog";
import { SyncInfoDialog } from "./sync-info-dialog";
import { IndexSettingsDialog } from "./index-settings-dialog";
import { FUND_TAG_META } from "./fund-tag-meta";
import { InvestmentNotes } from "./investment-notes";
import { LimitNotificationDialog } from "./limit-notification-dialog";
import { KnowledgeBase } from "./knowledge-base";
import { TaggedFundsDialog } from "./tagged-funds-dialog";
import { ThemeSelect } from "./theme-select";
import { AssetManagement } from "./asset-management";

type CachedFunds = {
  items: FundComparisonRow[];
  dataFreshness: DataFreshness;
};

const EMPTY_FRESHNESS: DataFreshness = {
  master: null,
  nav: null,
  quote: null,
  fee: null,
  scale: null,
  metric: null,
  subscription: null,
};

const INDEX_ORDER: Record<string, number> = {
  "csi-300": 0,
  "csi-500": 1,
  "gold": 2,
  "sp-500": 3,
  "nasdaq-100": 4,
  "other-qdii": 5,
};
const FUND_TAG_ORDER: FundTag[] = ["favorite", "holding", "recurring"];
const FUNDS_PER_PAGE = 50;
const MOBILE_SORT_OPTIONS: Array<{ key: FundSortKey; label: string }> = [
  { key: "code", label: "代码" },
  { key: "name", label: "份额" },
  { key: "expenseRate", label: "运作费率" },
  { key: "scale", label: "规模" },
  { key: "return1m", label: "近1月" },
  { key: "return3m", label: "近3月" },
  { key: "return6m", label: "近6月" },
  { key: "returnYtd", label: "今年来" },
  { key: "return1y", label: "近1年" },
];

function replaceFundTags(
  rows: FundComparisonRow[],
  code: string,
  state: FundTagState,
) {
  return rows.map((fund) => fund.code === code ? { ...fund, ...state } : fund);
}

function fundCacheKey(
  indexId: string,
  venue: VenueFilter,
  exchanges: string[],
) {
  const exchangeKey = venue === "场内" ? [...exchanges].sort().join(",") : "";
  return `${indexId}|${venue}|${exchangeKey}`;
}

function formatSyncTime(value: string | null) {
  if (!value) return "尚未同步";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(new Date(value));
}

function formatPurchaseLimit(value: number) {
  return new Intl.NumberFormat("zh-CN", {
    maximumFractionDigits: 2,
  }).format(value);
}

interface SingleSelectFilterProps {
  filterId: string;
  label: string;
  options: string[];
  selected: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSelect: (value: string | null) => void;
}

function SingleSelectFilter({
  filterId,
  label,
  options,
  selected,
  open,
  onOpenChange,
  onSelect,
}: SingleSelectFilterProps) {
  const selectionLabel = selected ?? "全部";

  return (
    <div className={`multi-filter ${open ? "open" : ""}`}>
      <button
        className="multi-filter-trigger"
        type="button"
        aria-expanded={open}
        aria-controls={`${filterId}-menu`}
        onClick={() => onOpenChange(!open)}
      >
        <span>{label}</span>
        <strong>{selectionLabel}</strong>
      </button>
      {open && (
        <div className="multi-filter-menu" id={`${filterId}-menu`}>
          <button
            type="button"
            className={selected === null ? "active" : ""}
            onClick={() => {
              onSelect(null);
              onOpenChange(false);
            }}
          >
            全部
          </button>
          {options.map((option) => (
            <button
              key={option}
              type="button"
              className={selected === option ? "active" : ""}
              onClick={() => {
                onSelect(option);
                onOpenChange(false);
              }}
            >
              {option}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function ComparisonDashboard() {
  useModalScrollLock();

  const [initialFilters] = useState(readFilterPreferences);
  const [activePage, setActivePage] = useState<"funds" | "notes" | "knowledge" | "assets">(
    () => window.location.hash === "#notes"
      ? "notes"
      : window.location.hash === "#assets"
        ? "assets"
      : window.location.hash.startsWith("#knowledge")
        ? "knowledge"
        : "funds",
  );
  const [indices, setIndices] = useState<IndexSummary[]>([]);
  const [indexSettings, setIndexSettings] = useState<IndexCollectionConfig | null>(null);
  const [activeIndex, setActiveIndex] = useState(initialFilters.activeIndex);
  const [venue, setVenue] = useState<VenueFilter>(initialFilters.venue);
  const [exchanges, setExchanges] = useState<string[]>(initialFilters.exchanges);
  const [shareClasses, setShareClasses] = useState<string[]>(initialFilters.shareClasses);
  const [currencies, setCurrencies] = useState<string[]>(initialFilters.currencies);
  const [subscriptionStatuses, setSubscriptionStatuses] = useState<string[]>(
    initialFilters.subscriptionStatuses,
  );
  const [taggedOnly, setTaggedOnly] = useState(initialFilters.taggedOnly);
  const [openFilter, setOpenFilter] = useState<string | null>(null);
  const [sortKey, setSortKey] = useState<FundSortKey | null>("return1y");
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [page, setPage] = useState(1);
  const [funds, setFunds] = useState<FundComparisonRow[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dataFreshness, setDataFreshness] = useState<DataFreshness>(EMPTY_FRESHNESS);
  const [comparisonOpen, setComparisonOpen] = useState(false);
  const [comparisonFunds, setComparisonFunds] = useState<FundComparisonRow[]>([]);
  const [comparisonWarnings, setComparisonWarnings] = useState<string[]>([]);
  const [comparisonLoading, setComparisonLoading] = useState(false);
  const [comparisonError, setComparisonError] = useState<string | null>(null);
  const [syncInfoOpen, setSyncInfoOpen] = useState(false);
  const [indexSettingsOpen, setIndexSettingsOpen] = useState(false);
  const [limitNotificationOpen, setLimitNotificationOpen] = useState(false);
  const [blacklistOpen, setBlacklistOpen] = useState(false);
  const [shareClassHelpOpen, setShareClassHelpOpen] = useState(false);
  const [tagSavingCodes, setTagSavingCodes] = useState<string[]>([]);
  const [tagError, setTagError] = useState<string | null>(null);
  const [taggedDialogTag, setTaggedDialogTag] = useState<FundTag | null>(null);
  const [taggedFunds, setTaggedFunds] = useState<FundComparisonRow[]>([]);
  const [taggedFundsLoading, setTaggedFundsLoading] = useState(false);
  const [taggedFundsError, setTaggedFundsError] = useState<string | null>(null);
  const fundCache = useRef(new Map<string, CachedFunds>());
  const resultsTop = useRef<HTMLDivElement | null>(null);
  const fundController = useRef<AbortController | null>(null);
  const fundRequestId = useRef(0);
  const comparisonController = useRef<AbortController | null>(null);
  const taggedFundsController = useRef<AbortController | null>(null);

  useEffect(() => {
    function syncPageFromUrl() {
      setActivePage(
        window.location.hash === "#notes"
          ? "notes"
          : window.location.hash === "#assets"
            ? "assets"
          : window.location.hash.startsWith("#knowledge")
            ? "knowledge"
            : "funds",
      );
    }
    window.addEventListener("hashchange", syncPageFromUrl);
    return () => window.removeEventListener("hashchange", syncPageFromUrl);
  }, []);

  const loadIndices = useCallback(async (signal?: AbortSignal) => {
    const [items, config] = await Promise.all([
      getIndices(signal),
      getIndexSettings(signal).catch(() => null),
    ]);
    setIndexSettings(config);
    const order = config ? Object.fromEntries(config.items.map((item, position) => [item.id, position])) : INDEX_ORDER;
    const orderedItems = [...items].sort(
      (left, right) => (order[left.id] ?? 99) - (order[right.id] ?? 99),
    );
    setIndices(orderedItems);
    if (orderedItems.length) {
      setActiveIndex((current) =>
        orderedItems.some((item) => item.id === current) ? current : orderedItems[0].id,
      );
    }
  }, []);

  function applyIndexSettings(config: IndexCollectionConfig) {
    const order = Object.fromEntries(config.items.map((item, position) => [item.id, position]));
    setIndexSettings(config);
    setIndices((current) => [...current].sort((left, right) => (order[left.id] ?? 99) - (order[right.id] ?? 99)));
    const currentSetting = config.items.find((item) => item.id === activeIndex);
    if (!currentSetting || !(venue === "场内" ? currentSetting.onExchange : currentSetting.offExchange)) {
      setSelected([]);
    }
  }

  const loadFunds = useCallback(async (
    indexId: string,
    selectedVenue: VenueFilter,
    selectedExchanges: string[],
    signal?: AbortSignal,
    force = false,
  ) => {
    const requestId = ++fundRequestId.current;
    const cacheKey = fundCacheKey(indexId, selectedVenue, selectedExchanges);
    const cached = fundCache.current.get(cacheKey);
    if (cached && !force) {
      if (fundRequestId.current === requestId) {
        setFunds(cached.items);
        setDataFreshness(cached.dataFreshness);
        setError(null);
        setLoading(false);
      }
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const response = await getFunds(
        indexId,
        selectedVenue,
        selectedVenue === "场内" ? selectedExchanges : [],
        signal,
      );
      fundCache.current.set(cacheKey, {
        items: response.items,
        dataFreshness: response.dataFreshness,
      });
      if (fundRequestId.current === requestId) {
        setFunds(response.items);
        setDataFreshness(response.dataFreshness);
      }
    } catch (requestError) {
      if (requestError instanceof DOMException && requestError.name === "AbortError") return;
      if (fundRequestId.current === requestId) {
        setError("暂时无法连接数据服务，请稍后重试。");
      }
    } finally {
      if (!signal?.aborted && fundRequestId.current === requestId) setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    queueMicrotask(() => {
      loadIndices(controller.signal).catch((requestError) => {
        if (
          controller.signal.aborted ||
          (requestError instanceof DOMException && requestError.name === "AbortError")
        ) {
          return;
        }
        setError("指数列表加载失败，请稍后重试。");
        setLoading(false);
      });
    });
    return () => controller.abort();
  }, [loadIndices]);

  useEffect(() => {
    const controller = new AbortController();
    fundController.current?.abort();
    fundController.current = controller;
    queueMicrotask(() => loadFunds(activeIndex, venue, exchanges, controller.signal));
    return () => {
      controller.abort();
      if (fundController.current === controller) fundController.current = null;
    };
  }, [activeIndex, exchanges, loadFunds, venue]);
  useEffect(() => {
    writeFilterPreferences({
      activeIndex,
      venue,
      exchanges,
      shareClasses,
      currencies,
      subscriptionStatuses,
      taggedOnly,
    });
  }, [activeIndex, currencies, exchanges, shareClasses, subscriptionStatuses, taggedOnly, venue]);


  useEffect(() => () => {
    fundController.current?.abort();
    comparisonController.current?.abort();
    taggedFundsController.current?.abort();
  }, []);

  useEffect(() => {
    if (!openFilter) return;

    function closeOnOutsideClick(event: PointerEvent) {
      const target = event.target;
      if (
        target instanceof Element
        && target.closest(".multi-filter, .mobile-sort")
      ) return;
      setOpenFilter(null);
    }

    function closeOnEscape(event: KeyboardEvent) {
      if (event.key === "Escape") setOpenFilter(null);
    }

    document.addEventListener("pointerdown", closeOnOutsideClick);
    document.addEventListener("keydown", closeOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeOnOutsideClick);
      document.removeEventListener("keydown", closeOnEscape);
    };
  }, [openFilter]);


  const shareClassOptions = useMemo(
    () => Array.from(
      new Set(funds.flatMap((fund) => fund.shareClass ? [fund.shareClass] : [])),
    ).sort((left, right) => left.localeCompare(right, "zh-CN")),
    [funds],
  );
  const currencyOptions = useMemo(
    () => Array.from(new Set(funds.map((fund) => fund.currency)))
      .sort((left, right) => left.localeCompare(right, "zh-CN")),
    [funds],
  );
  const indexNames = useMemo(
    () => Object.fromEntries(indices.map((index) => [index.id, index.shortName])),
    [indices],
  );
  const currentCollectionSetting = indexSettings?.items.find((item) => item.id === activeIndex);
  const venueCollectionDisabled = indexSettings !== null && (
    !currentCollectionSetting
    || !(venue === "场内" ? currentCollectionSetting.onExchange : currentCollectionSetting.offExchange)
  );
  const currentIndexName = currentCollectionSetting?.name ?? indexNames[activeIndex] ?? activeIndex;
  useEffect(() => {
    if (venue !== "场外" || funds.length === 0) return;
    queueMicrotask(() => {
      setShareClasses((current) => keepAvailable(current, shareClassOptions));
      setCurrencies((current) => keepAvailable(current, currencyOptions));
    });
  }, [currencyOptions, funds.length, shareClassOptions, venue]);

  const visibleFunds = useMemo(
    () => venueCollectionDisabled ? [] : filterFundRows(funds, {
      venue,
      exchanges,
      shareClasses,
      currencies,
      subscriptionStatuses,
      taggedOnly,
      query,
    }),
    [currencies, exchanges, funds, query, shareClasses, subscriptionStatuses, taggedOnly, venue, venueCollectionDisabled],
  );

  const qdiiPurchaseLimits = useMemo(
    () => calculateQdiiPurchaseLimits(visibleFunds),
    [visibleFunds],
  );
  const recurringInvestmentTotals = useMemo(
    () => calculateRecurringInvestmentTotals(visibleFunds),
    [visibleFunds],
  );
  const primaryFreshness = venue === "场内"
    ? dataFreshness.quote
    : dataFreshness.nav;
  const primaryFreshnessLabel = venue === "场内" ? "行情采集" : "净值采集";

  const sortedFunds = useMemo(
    () => sortFundRows(visibleFunds, sortKey, sortDirection),
    [sortDirection, sortKey, visibleFunds],
  );
  const pageCount = Math.max(1, Math.ceil(sortedFunds.length / FUNDS_PER_PAGE));
  const currentPage = Math.min(page, pageCount);
  const pagedFunds = useMemo(
    () => sortedFunds.slice((currentPage - 1) * FUNDS_PER_PAGE, currentPage * FUNDS_PER_PAGE),
    [currentPage, sortedFunds],
  );
  const pageNumbers = Array.from(
    { length: Math.min(5, pageCount) },
    (_, offset) => Math.min(Math.max(currentPage - 2, 1), Math.max(pageCount - 4, 1)) + offset,
  );

  function goToPage(nextPage: number) {
    setPage(nextPage);
    requestAnimationFrame(() => resultsTop.current?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }

  useEffect(() => {
    queueMicrotask(() => setPage(1));
  }, [activeIndex, venue, exchanges, shareClasses, currencies, subscriptionStatuses, taggedOnly, query, sortKey, sortDirection]);

  const selectedFunds = useMemo(
    () => funds.filter((fund) => selected.includes(fund.code)),
    [funds, selected],
  );

  function changeIndex(indexId: string) {
    if (indexId === activeIndex) return;
    const nextVenue = indexId === "other-qdii" ? "场外" : "场内";
    const cached = fundCache.current.get(
      fundCacheKey(indexId, nextVenue, []),
    );
    setLoading(!cached);
    if (cached) {
      setFunds(cached.items);
      setDataFreshness(cached.dataFreshness);
    }
    setActiveIndex(indexId);
    setVenue(nextVenue);
    setExchanges([]);
    setShareClasses([]);
    setCurrencies([]);
    setSubscriptionStatuses([]);
    setTaggedOnly(false);
    setOpenFilter(null);
    setSelected([]);
    setQuery("");
  }

  function changeVenue(nextVenue: VenueFilter) {
    setVenue(nextVenue);
    setOpenFilter(null);
    setExchanges([]);
    if (nextVenue !== "场外") {
      setShareClasses([]);
      setCurrencies([]);
      setSubscriptionStatuses([]);
    }
  }

  function changeSort(key: FundSortKey) {
    if (sortKey === key) {
      setSortDirection((current) => current === "asc" ? "desc" : "asc");
      return;
    }
    setSortKey(key);
    setSortDirection("asc");
  }

  function toggleFund(code: string) {
    setSelected((current) => {
      if (current.includes(code)) return current.filter((item) => item !== code);
      if (current.length >= 4) return current;
      return [...current, code];
    });
  }

  function applyFundTags(code: string, state: FundTagState) {
    setFunds((current) => replaceFundTags(current, code, state));
    setComparisonFunds((current) => replaceFundTags(current, code, state));
    fundCache.current.forEach((cached, key) => {
      fundCache.current.set(key, {
        ...cached,
        items: replaceFundTags(cached.items, code, state),
      });
    });
  }

  async function saveFundTags(
    code: string,
    tags: FundTag[],
    holdingAmount: number | null,
    recurringAmount: number | null,
    holdingCost: number | null,
  ) {
    const fund = funds.find((item) => item.code === code);
    if (!fund || tagSavingCodes.includes(code)) return false;

    const previousState: FundTagState = {
      tags: fund.tags,
      holdingAmount: fund.holdingAmount,
      holdingCost: fund.holdingCost,
      recurringAmount: fund.recurringAmount,
    };
    const nextTags = FUND_TAG_ORDER.filter((item) => tags.includes(item));
    const nextState: FundTagState = {
      tags: nextTags,
      holdingAmount: nextTags.includes("holding") ? holdingAmount : null,
      holdingCost: nextTags.includes("holding") ? holdingCost : null,
      recurringAmount: nextTags.includes("recurring") ? recurringAmount : null,
    };
    setTagError(null);
    setTagSavingCodes((current) => [...current, code]);
    applyFundTags(code, nextState);
    try {
      const response = await updateFundTags(
        code,
        nextTags,
        nextState.holdingAmount,
        nextState.recurringAmount,
        nextState.holdingCost,
      );
      applyFundTags(code, response);
      return true;
    } catch {
      applyFundTags(code, previousState);
      setTagError(`${code} 的标签保存失败，请稍后重试。`);
      return false;
    } finally {
      setTagSavingCodes((current) => current.filter((item) => item !== code));
    }
  }

  async function saveTaggedFundChanges(
    tag: FundTag,
    updates: Array<{ fundCode: string; amount: number | null; cost?: number | null; remove?: boolean }>,
  ) {
    const fundsByCode = new Map(taggedFunds.map((fund) => [fund.code, fund]));
    const codes = updates.map((update) => update.fundCode);
    setTagError(null);
    setTagSavingCodes((current) => [...new Set([...current, ...codes])]);

    const results = await Promise.allSettled(updates.map((update) => {
      const { fundCode } = update;
      const fund = fundsByCode.get(fundCode);
      if (!fund) return Promise.reject(new Error(`Fund ${fundCode} not found`));
      const next = prepareTaggedFundUpdate(fund, tag, update);
      return updateFundTags(
        fundCode,
        next.tags,
        next.holdingAmount,
        next.recurringAmount,
        next.holdingCost,
      );
    }));

    const savedStates = new Map<string, FundTagState>();
    results.forEach((result) => {
      if (result.status !== "fulfilled") return;
      savedStates.set(result.value.fundCode, result.value);
      applyFundTags(result.value.fundCode, result.value);
    });
    setTaggedFunds((current) => current.map((fund) => {
      const state = savedStates.get(fund.code);
      return state ? { ...fund, ...state } : fund;
    }).filter((fund) => fund.tags.includes(tag)));
    setTagSavingCodes((current) => current.filter((code) => !codes.includes(code)));

    const saved = savedStates.size === updates.length;
    if (!saved) setTagError("部分基金标签数据保存失败，请重试。");
    return saved;
  }

  async function openTaggedFunds(tag: FundTag) {
    taggedFundsController.current?.abort();
    const controller = new AbortController();
    taggedFundsController.current = controller;
    setTaggedDialogTag(tag);
    setTaggedFunds([]);
    setTaggedFundsError(null);
    setTaggedFundsLoading(true);
    try {
      const items = await getTaggedFunds(tag, controller.signal);
      if (taggedFundsController.current !== controller) return;
      const order = indexSettings
        ? Object.fromEntries(indexSettings.items.map((item, position) => [item.id, position]))
        : INDEX_ORDER;
      const taggedItems = items.sort((left, right) => (
        (order[left.indexId] ?? 99) - (order[right.indexId] ?? 99)
        || left.tradingVenue.localeCompare(right.tradingVenue, "zh-CN")
        || left.displayName.localeCompare(right.displayName, "zh-CN")
        || left.code.localeCompare(right.code)
      ));
      setTaggedFunds(taggedItems);
    } catch (requestError) {
      if (requestError instanceof DOMException && requestError.name === "AbortError") return;
      if (taggedFundsController.current === controller) {
        setTaggedFundsError("暂时无法获取标签基金，请稍后重试。");
      }
    } finally {
      if (taggedFundsController.current === controller) {
        taggedFundsController.current = null;
        setTaggedFundsLoading(false);
      }
    }
  }

  async function refresh() {
    setLoading(true);
    fundCache.current.delete(fundCacheKey(activeIndex, venue, exchanges));
    fundController.current?.abort();
    const controller = new AbortController();
    fundController.current = controller;
    try {
      await Promise.all([
        loadIndices(controller.signal),
        loadFunds(activeIndex, venue, exchanges, controller.signal, true),
      ]);
    } catch (requestError) {
      if (requestError instanceof DOMException && requestError.name === "AbortError") return;
      setError("刷新失败，请检查后端服务。");
    } finally {
      if (fundController.current === controller) fundController.current = null;
    }
  }

  async function startComparison() {
    if (selected.length < 2) return;
    comparisonController.current?.abort();
    const controller = new AbortController();
    comparisonController.current = controller;
    setComparisonOpen(true);
    setComparisonLoading(true);
    setComparisonError(null);
    setComparisonFunds([]);
    setComparisonWarnings([]);
    try {
      const response = await getComparison(selected, controller.signal);
      setComparisonFunds(response.items);
      setComparisonWarnings(response.warnings);
    } catch (requestError) {
      if (requestError instanceof DOMException && requestError.name === "AbortError") return;
      setComparisonError("暂时无法获取比较结果，请检查后端服务后重试。");
    } finally {
      if (!controller.signal.aborted) setComparisonLoading(false);
    }
  }

  const closeComparison = useCallback(() => {
    comparisonController.current?.abort();
    comparisonController.current = null;
    setComparisonOpen(false);
  }, []);

  const closeSyncInfo = useCallback(() => setSyncInfoOpen(false), []);
  const closeShareClassHelp = useCallback(() => setShareClassHelpOpen(false), []);
  const closeTaggedFunds = useCallback(() => {
    taggedFundsController.current?.abort();
    taggedFundsController.current = null;
    setTaggedDialogTag(null);
  }, []);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-start">
          <a
            className="brand"
            href="#funds"
            aria-label="投资札记首页"
            onClick={() => setActivePage("funds")}
          >
            <MarkIcon className="brand-mark" />
            <span>
              <strong>投资札记</strong>
              <small>研究、沉淀、复盘</small>
            </span>
          </a>
          <nav className="primary-nav" aria-label="主要功能">
            <button
              className={activePage === "funds" ? "active" : ""}
              type="button"
              onClick={() => {
                window.location.hash = "funds";
                setActivePage("funds");
              }}
            >
              指数基金
            </button>
            <button
              className={activePage === "notes" ? "active" : ""}
              type="button"
              onClick={() => {
                window.location.hash = "notes";
                setActivePage("notes");
              }}
            >
              投资笔记
            </button>
            <button
              className={activePage === "knowledge" ? "active" : ""}
              type="button"
              onClick={() => {
                window.location.hash = "knowledge";
                setActivePage("knowledge");
              }}
            >
              投资手册
            </button>
            <button
              className={activePage === "assets" ? "active" : ""}
              type="button"
              onClick={() => {
                window.location.hash = "assets";
                setActivePage("assets");
              }}
            >
              资产管理
            </button>
          </nav>
        </div>
        <div className="topbar-actions"><ThemeSelect /></div>
      </header>

      {activePage === "notes" ? (
        <InvestmentNotes />
      ) : activePage === "knowledge" ? (
        <KnowledgeBase />
      ) : activePage === "assets" ? (
        <AssetManagement />
      ) : (
        <>
      <main id="top">
        <section className="workspace page-width" aria-labelledby="workspace-title">
          <header className="workspace-head">
            <div>
              <span className="section-kicker">选择基准</span>
              <h2 id="workspace-title">指数基金</h2>
            </div>
            <div className="workspace-actions">
              <nav className="tag-shortcuts" aria-label="我的基金标签">
                {FUND_TAG_ORDER.map((tag) => (
                  <button
                    key={tag}
                    className={`tag-shortcut ${tag}`}
                    type="button"
                    onClick={() => void openTaggedFunds(tag)}
                  >
                    {FUND_TAG_META[tag].title}
                  </button>
                ))}
              </nav>
              <div className="workspace-info-actions">
                <button
                  className="topbar-info-button"
                  type="button"
                  onClick={() => setBlacklistOpen(true)}
                  aria-label="查看基金黑名单"
                >
                  黑名单
                </button>
                <button
                  className="topbar-info-button"
                  type="button"
                  onClick={() => setLimitNotificationOpen(true)}
                  aria-label="打开消息提醒"
                >
                  消息提醒
                </button>
                <button
                  className="topbar-info-button"
                  type="button"
                  onClick={() => setSyncInfoOpen(true)}
                  aria-label="查看数据同步"
                  title="数据同步"
                >
                  数据同步
                </button>
                <button className="icon-button index-settings-trigger" type="button" onClick={() => setIndexSettingsOpen(true)} aria-label="打开基金种类设置" title="基金种类设置"><SettingsIcon /></button>
              </div>
            </div>
          </header>

          <div className="index-tabs" role="tablist" aria-label="指数">
            {indices.map((index) => (
              <button
                key={index.id}
                className={`index-tab ${activeIndex === index.id ? "active" : ""}`}
                type="button"
                role="tab"
                aria-selected={activeIndex === index.id}
                onClick={(event) => {
                  changeIndex(index.id);
                  if (window.matchMedia("(max-width: 720px)").matches) {
                    event.currentTarget.scrollIntoView({ behavior: "smooth", block: "nearest", inline: "center" });
                  }
                }}
              >
                <span>{index.shortName}</span>
                <small>{index.region} · {index.fundCount} 个份额</small>
              </button>
            ))}
          </div>

          <div className="toolbar">
            <div className="toolbar-filters">
              <div className="segment" aria-label="交易方式筛选">
                {VENUES.map((item) => (
                  <button
                    key={item}
                    type="button"
                    className={venue === item ? "active" : ""}
                    onClick={() => changeVenue(item)}
                  >
                    {item}
                  </button>
                ))}
              </div>
              {venue === "场内" && (
                <SingleSelectFilter
                  filterId="exchange-filter"
                  label="交易所"
                  options={EXCHANGES}
                  selected={exchanges[0] ?? null}
                  open={openFilter === "exchange"}
                  onOpenChange={(open) => setOpenFilter(open ? "exchange" : null)}
                  onSelect={(value) => setExchanges(value ? [value] : [])}
                />
              )}
              {venue === "场外" && (
                <>
                  <SingleSelectFilter
                    filterId="share-class-filter"
                    label="份额类别"
                    options={shareClassOptions}
                    selected={shareClasses[0] ?? null}
                    open={openFilter === "share-class"}
                    onOpenChange={(open) => setOpenFilter(open ? "share-class" : null)}
                    onSelect={(value) => setShareClasses(value ? [value] : [])}
                  />
                  <SingleSelectFilter
                    filterId="subscription-filter"
                    label="申购"
                    options={SUBSCRIPTION_STATUS_OPTIONS}
                    selected={subscriptionStatuses[0] ?? null}
                    open={openFilter === "subscription"}
                    onOpenChange={(open) => setOpenFilter(open ? "subscription" : null)}
                    onSelect={(value) => setSubscriptionStatuses(value ? [value] : [])}
                  />
                  <SingleSelectFilter
                    filterId="currency-filter"
                    label="币种"
                    options={currencyOptions}
                    selected={currencies[0] ?? null}
                    open={openFilter === "currency"}
                    onOpenChange={(open) => setOpenFilter(open ? "currency" : null)}
                    onSelect={(value) => setCurrencies(value ? [value] : [])}
                  />
                </>
              )}
              <label className={`tag-filter-checkbox ${taggedOnly ? "active" : ""}`}>
                <span>标签</span>
                <input
                  type="checkbox"
                  checked={taggedOnly}
                  onChange={(event) => setTaggedOnly(event.target.checked)}
                />
                <i aria-hidden="true">{taggedOnly ? "✓" : ""}</i>
              </label>
              <div className={`mobile-sort ${openFilter === "mobile-sort" ? "open" : ""}`}>
                <button
                  className="mobile-sort-trigger"
                  type="button"
                  aria-expanded={openFilter === "mobile-sort"}
                  aria-controls="mobile-sort-menu"
                  onClick={() => setOpenFilter((current) => (
                    current === "mobile-sort" ? null : "mobile-sort"
                  ))}
                >
                  <span>排序</span>
                  <strong>
                    {sortKey
                      ? `${MOBILE_SORT_OPTIONS.find((option) => option.key === sortKey)?.label ?? ""} ${sortDirection === "asc" ? "↑" : "↓"}`
                      : "默认"}
                  </strong>
                </button>
                {openFilter === "mobile-sort" && (
                  <div className="mobile-sort-menu" id="mobile-sort-menu">
                    <span className="mobile-sort-label">排序字段</span>
                    <div className="mobile-sort-fields">
                      {MOBILE_SORT_OPTIONS.map((option) => (
                        <button
                          key={option.key}
                          className={sortKey === option.key ? "active" : ""}
                          type="button"
                          onClick={() => {
                            if (sortKey !== option.key) {
                              setSortKey(option.key);
                              setSortDirection(
                                option.key === "code" || option.key === "name" ? "asc" : "desc",
                              );
                            }
                          }}
                        >
                          {option.label}
                        </button>
                      ))}
                    </div>
                    <span className="mobile-sort-label">排序方向</span>
                    <div className="mobile-sort-directions">
                      <button
                        className={sortDirection === "asc" && sortKey ? "active" : ""}
                        type="button"
                        disabled={!sortKey}
                        onClick={() => setSortDirection("asc")}
                      >
                        升序 ↑
                      </button>
                      <button
                        className={sortDirection === "desc" && sortKey ? "active" : ""}
                        type="button"
                        disabled={!sortKey}
                        onClick={() => setSortDirection("desc")}
                      >
                        降序 ↓
                      </button>
                    </div>
                    <div className="mobile-sort-actions">
                      <button
                        type="button"
                        onClick={() => {
                          setSortKey(null);
                          setSortDirection("asc");
                        }}
                      >
                        恢复默认
                      </button>
                      <button className="primary" type="button" onClick={() => setOpenFilter(null)}>
                        完成
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>
            <label className="search-box">
              <SearchIcon />
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索代码、名称或基金公司"
                aria-label="搜索基金"
              />
              {query && (
                <button type="button" onClick={() => setQuery("")} aria-label="清空搜索">
                  <CloseIcon />
                </button>
              )}
            </label>
          </div>

          {!loading && !error && (
            <div className="fund-result-summary" ref={resultsTop} aria-live="polite">
              <p className="fund-result-count">
                共有 <strong>{visibleFunds.length}</strong> 条基金
              </p>
              <p className="fund-last-synced">
                <span className="status-dot" />
                <span>{primaryFreshnessLabel}</span>
                <strong>{formatSyncTime(primaryFreshness)}</strong>
              </p>
              {venue === "场外" && activeIndex !== "other-qdii" && qdiiPurchaseLimits.hasQdii && (
                <p className="fund-purchase-limit">
                  <span className="status-dot" />
                  <span className="fund-purchase-limit-copy">
                    <span>可定投</span>
                    <strong>{formatPurchaseLimit(qdiiPurchaseLimits.cny)}</strong>
                    <span>人民币</span>
                    <strong>{formatPurchaseLimit(qdiiPurchaseLimits.usd)}</strong>
                    <span>美元</span>
                  </span>
                </p>
              )}
              {venue === "场外" && (
                <p className="fund-purchase-limit">
                  <span className="status-dot" />
                  <span className="fund-purchase-limit-copy">
                    <span>已定投</span>
                    <strong>{formatPurchaseLimit(recurringInvestmentTotals.cny)}</strong>
                    <span>人民币</span>
                    <strong>{formatPurchaseLimit(recurringInvestmentTotals.usd)}</strong>
                    <span>美元</span>
                  </span>
                </p>
              )}
            </div>
          )}
          {tagError && <p className="tag-save-error" role="alert">{tagError}</p>}

          {venueCollectionDisabled ? (
            <div className="state-panel">
              <strong>未配置采集【{currentIndexName}】的【{venue}基金】</strong>
              <p>请在基金种类设置中勾选{venue}并保存。</p>
            </div>
          ) : error ? (
            <div className="state-panel error-state">
              <strong>数据服务未连接</strong>
              <p>{error}</p>
              <button type="button" onClick={refresh}>重新连接</button>
            </div>
          ) : loading ? (
            <div className="state-panel loading-state">
              <span className="spinner" />
              <p>正在加载…</p>
            </div>
          ) : visibleFunds.length === 0 ? (
            <div className="state-panel">
              <strong>没有匹配的基金</strong>
              <p>试试切换交易方式，或清空搜索条件。</p>
            </div>
          ) : (
            <>
              <FundTable
                funds={pagedFunds}
                selected={selected}
                onToggle={toggleFund}
                onTagsSave={saveFundTags}
                tagSavingCodes={tagSavingCodes}
                sortKey={sortKey}
                sortDirection={sortDirection}
                onSort={changeSort}
                onOpenShareClassHelp={() => setShareClassHelpOpen(true)}
              />
              <FundCards
                funds={pagedFunds}
                selected={selected}
                onToggle={toggleFund}
                onTagsSave={saveFundTags}
                tagSavingCodes={tagSavingCodes}
                onOpenShareClassHelp={() => setShareClassHelpOpen(true)}
              />
              {pageCount > 1 && (
                <nav className="fund-pagination" aria-label="基金列表分页">
                  <span>第 {currentPage} / {pageCount} 页</span>
                  <div className="fund-pagination-buttons">
                    <button type="button" disabled={currentPage === 1} onClick={() => goToPage(currentPage - 1)}>上一页</button>
                    {pageNumbers.map((pageNumber) => (
                      <button
                        key={pageNumber}
                        type="button"
                        className={pageNumber === currentPage ? "active" : ""}
                        aria-current={pageNumber === currentPage ? "page" : undefined}
                        onClick={() => goToPage(pageNumber)}
                      >
                        {pageNumber}
                      </button>
                    ))}
                    <button type="button" disabled={currentPage === pageCount} onClick={() => goToPage(currentPage + 1)}>下一页</button>
                  </div>
                </nav>
              )}
            </>
          )}

          <p className="table-footnote">
            “偏离”：QDII 使用最新中国交易日收盘价与此前最近的正式净值计算；其他基金使用净值日对应的同日收盘价。公式均为“收盘价 ÷ 单位净值 − 1”。
          </p>
        </section>
      </main>

      <footer className="footer page-width">
        <div className="brand footer-brand"><MarkIcon className="brand-mark" /><span><strong>投资札记</strong><small>客观数据，不构成投资建议</small></span></div>
        <p>数据以来源页面及标注日期为准</p>
      </footer>

      {selected.length > 0 && (
        <aside className="selection-bar" aria-live="polite">
          <div className="selection-summary">
            <strong>已选 {selected.length}/4</strong>
            <span>{selectedFunds.map((fund) => fund.code).join(" · ")}</span>
          </div>
          <div className="selection-actions">
            <button className="ghost-button" type="button" onClick={() => setSelected([])}>清空</button>
            <button className="primary-button" type="button" disabled={selected.length < 2} onClick={startComparison}>
              {selected.length < 2 ? "再选一个开始比较" : `比较 ${selected.length} 个份额`}
            </button>
          </div>
        </aside>
      )}

        </>
      )}

      {comparisonOpen && (
        <ComparisonView
          funds={comparisonFunds}
          warnings={comparisonWarnings}
          loading={comparisonLoading}
          error={comparisonError}
          onClose={closeComparison}
          onRetry={startComparison}
        />
      )}
      {taggedDialogTag && (
        <TaggedFundsDialog
          tag={taggedDialogTag}
          funds={taggedFunds}
          indexNames={indexNames}
          loading={taggedFundsLoading}
          error={taggedFundsError}
          onClose={closeTaggedFunds}
          onRetry={() => void openTaggedFunds(taggedDialogTag)}
          onChangesSave={saveTaggedFundChanges}
        />
      )}
      {syncInfoOpen && (
        <SyncInfoDialog onClose={closeSyncInfo} />
      )}
      {indexSettingsOpen && <IndexSettingsDialog onClose={() => setIndexSettingsOpen(false)} onSaved={applyIndexSettings} />}
      {limitNotificationOpen && (
        <LimitNotificationDialog onClose={() => setLimitNotificationOpen(false)} />
      )}
      {blacklistOpen && <FundBlacklistDialog onClose={() => setBlacklistOpen(false)} />}
      {shareClassHelpOpen && (
        <ShareClassHelpDialog onClose={closeShareClassHelp} />
      )}
    </div>
  );
}
