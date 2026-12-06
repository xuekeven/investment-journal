import type {
  AssetConfig,
  AssetDashboard,
  AssetSnapshotPayload,
  ComparisonResponse,
  ContentOptionResponse,
  ContentOptionItem,
  ContentOptionType,
  DeviationSeriesResponse,
  FundListResponse,
  FundComparisonRow,
  FundBlacklist,
  FundTag,
  FundTagResponse,
  IndexSummary,
  IndexCollectionConfig,
  InvestmentNote,
  InvestmentNotePayload,
  KnowledgeCategoryOrder,
  KnowledgeArticle,
  KnowledgeArticlePayload,
  LimitNotificationConfig,
  LimitNotificationConfigUpdate,
  LimitNotificationTestRequest,
  LimitNotificationScope,
  TodayNotification,
  TradingVenue,
  UsdCnyRate,
} from "./types";

const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? "/investment/api/v1";

export type SyncTaskKey = "all" | "A" | "B" | "C" | "D" | "E" | "F";
export type SyncTaskState = {
  status: "idle" | "queued" | "running" | "succeeded" | "failed";
  startedAt: string | null;
  finishedAt: string | null;
  lastSucceededAt: string | null;
  returnCode: number | null;
  output: string;
};
export type SyncTaskSnapshot = {
  activeJob: SyncTaskKey | null;
  currentScript: Exclude<SyncTaskKey, "all"> | null;
  tasks: Record<SyncTaskKey, SyncTaskState>;
};
export type SyncHistoryItem = {
  time: string;
  durationSeconds: number | null;
  result: "succeeded" | "failed" | "stopped";
  method: "scheduled" | "dialog" | "terminal";
  collectionScope?: "full" | "nav_only" | null;
};
export type SyncHistoryResponse = {
  items: SyncHistoryItem[];
};

async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    signal,
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    throw new Error(`API request failed: ${response.status}`);
  }
  return response.json() as Promise<T>;
}

async function putJson<T>(path: string, body: unknown): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: "PUT",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const responseBody = await response.json().catch(() => null) as {
      detail?: string;
    } | null;
    throw new Error(responseBody?.detail ?? `API request failed: ${response.status}`);
  }
  return response.json() as Promise<T>;
}

async function sendJson<T>(
  path: string,
  method: "POST" | "PUT" | "DELETE",
  body?: unknown,
): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers: {
      Accept: "application/json",
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    const responseBody = await response.json().catch(() => null) as {
      detail?: string;
    } | null;
    throw new Error(responseBody?.detail ?? `API request failed: ${response.status}`);
  }
  return response.json() as Promise<T>;
}

async function postJson<T>(path: string): Promise<T> {
  const response = await fetch(`${API_BASE_URL}${path}`, {
    method: "POST",
    headers: { Accept: "application/json" },
  });
  if (!response.ok) {
    const body = await response.json().catch(() => null) as { detail?: string } | null;
    throw new Error(body?.detail ?? `API request failed: ${response.status}`);
  }
  return response.json() as Promise<T>;
}

export function getIndices(signal?: AbortSignal): Promise<IndexSummary[]> {
  return getJson<IndexSummary[]>("/indices", signal);
}

export function getIndexSettings(signal?: AbortSignal): Promise<IndexCollectionConfig> {
  return getJson<IndexCollectionConfig>("/index-settings", signal);
}

export function saveIndexSettings(payload: IndexCollectionConfig): Promise<IndexCollectionConfig> {
  return putJson<IndexCollectionConfig>("/index-settings", payload);
}

export function getFundBlacklist(signal?: AbortSignal): Promise<FundBlacklist> {
  return getJson<FundBlacklist>("/fund-blacklist", signal);
}

export function saveFundBlacklist(payload: FundBlacklist): Promise<FundBlacklist> {
  return putJson<FundBlacklist>("/fund-blacklist", payload);
}

export function getFunds(
  indexId: string,
  venue?: TradingVenue,
  exchanges: string[] = [],
  signal?: AbortSignal,
): Promise<FundListResponse> {
  const params = new URLSearchParams();
  if (venue) params.set("venue", venue);
  exchanges.forEach((exchange) => params.append("exchange", exchange));
  const suffix = params.size ? `?${params.toString()}` : "";
  return getJson<FundListResponse>(`/indices/${indexId}/funds${suffix}`, signal);
}

export function getTaggedFunds(tag: FundTag, signal?: AbortSignal): Promise<FundComparisonRow[]> {
  return getJson<FundComparisonRow[]>(`/tagged-funds/${tag}`, signal);
}

const USD_CNY_CACHE_KEY = "investment-journal-usd-cny-rate";
const USD_CNY_CACHE_MS = 24 * 60 * 60 * 1000;
type UsdCnyCacheEntry = { fetchedAt: number; value: UsdCnyRate };
let cachedUsdCnyRate: UsdCnyCacheEntry | null = null;
let pendingUsdCnyRate: Promise<UsdCnyRate> | null = null;

function validUsdCnyCache(entry: unknown, now: number): entry is UsdCnyCacheEntry {
  if (entry === null || typeof entry !== "object") return false;
  const candidate = entry as Partial<UsdCnyCacheEntry>;
  return typeof candidate.fetchedAt === "number" && Number.isFinite(candidate.fetchedAt)
    && now >= candidate.fetchedAt && now - candidate.fetchedAt < USD_CNY_CACHE_MS
    && typeof candidate.value?.rate === "number" && Number.isFinite(candidate.value.rate)
    && candidate.value.rate > 0 && typeof candidate.value.rateDate === "string";
}

export function getUsdCnyRate(): Promise<UsdCnyRate> {
  const now = Date.now();
  if (validUsdCnyCache(cachedUsdCnyRate, now)) return Promise.resolve(cachedUsdCnyRate.value);
  try {
    const stored = window.localStorage.getItem(USD_CNY_CACHE_KEY);
    if (stored) {
      const entry = JSON.parse(stored) as unknown;
      if (validUsdCnyCache(entry, now)) {
        cachedUsdCnyRate = entry;
        return Promise.resolve(entry.value);
      }
    }
  } catch { /* Local storage may be unavailable; the in-memory cache still works. */ }

  if (!pendingUsdCnyRate) {
    pendingUsdCnyRate = getJson<UsdCnyRate>("/exchange-rates/usd-cny")
      .then((value) => {
        cachedUsdCnyRate = { fetchedAt: Date.now(), value };
        try { window.localStorage.setItem(USD_CNY_CACHE_KEY, JSON.stringify(cachedUsdCnyRate)); } catch { /* Storage is optional. */ }
        return value;
      })
      .finally(() => { pendingUsdCnyRate = null; });
  }
  return pendingUsdCnyRate;
}

export function getFundDeviationHistory(
  fundCode: string,
  signal?: AbortSignal,
): Promise<DeviationSeriesResponse> {
  return getJson<DeviationSeriesResponse>(
    `/funds/${encodeURIComponent(fundCode)}/deviations`, signal,
  );
}

export function getComparison(
  fundCodes: string[],
  signal?: AbortSignal,
): Promise<ComparisonResponse> {
  const params = new URLSearchParams();
  fundCodes.forEach((code) => params.append("fundCodes", code));
  return getJson<ComparisonResponse>(`/comparisons?${params.toString()}`, signal);
}

export function updateFundTags(
  fundCode: string,
  tags: FundTag[],
  holdingAmount: number | null,
  recurringAmount: number | null,
  holdingCost: number | null,
): Promise<FundTagResponse> {
  return putJson<FundTagResponse>(
    `/funds/${encodeURIComponent(fundCode)}/tags`,
    { tags, holdingAmount, recurringAmount, holdingCost },
  );
}

export function getSyncTasks(signal?: AbortSignal): Promise<SyncTaskSnapshot> {
  return getJson<SyncTaskSnapshot>("/sync-tasks", signal);
}

export function getSyncTaskHistory(
  task: SyncTaskKey,
  signal?: AbortSignal,
): Promise<SyncHistoryResponse> {
  return getJson<SyncHistoryResponse>(`/sync-tasks/${task}/history`, signal);
}

export function startSyncTask(task: SyncTaskKey): Promise<SyncTaskSnapshot> {
  return postJson<SyncTaskSnapshot>(`/sync-tasks/${task}`);
}

export function getLimitNotificationConfig(
  scope?: LimitNotificationScope,
  signal?: AbortSignal,
): Promise<LimitNotificationConfig> {
  const query = scope ? `?scope=${encodeURIComponent(scope)}` : "";
  return getJson<LimitNotificationConfig>(`/limit-notifications${query}`, signal);
}

export function getMessageNotificationSettings(signal?: AbortSignal): Promise<LimitNotificationConfig[]> {
  return getJson<LimitNotificationConfig[]>("/limit-notifications/settings", signal);
}

export function getTodayNotifications(signal?: AbortSignal): Promise<TodayNotification[]> {
  return getJson<TodayNotification[]>("/limit-notifications/today", signal);
}

export function updateMessageNotificationSettings(
  payload: LimitNotificationConfigUpdate[],
): Promise<LimitNotificationConfig[]> {
  return putJson<LimitNotificationConfig[]>("/limit-notifications/settings", payload);
}

export function updateLimitNotificationConfig(
  payload: LimitNotificationConfigUpdate,
): Promise<LimitNotificationConfig> {
  return putJson<LimitNotificationConfig>("/limit-notifications", payload);
}

export function testLimitNotification(
  payload: LimitNotificationTestRequest,
): Promise<{ sent: boolean }> {
  return sendJson<{ sent: boolean }>("/limit-notifications/test", "POST", payload);
}

export function getContentOptions(
  optionType: ContentOptionType,
  signal?: AbortSignal,
): Promise<ContentOptionResponse> {
  return getJson<ContentOptionResponse>(`/content-options/${optionType}`, signal);
}

export function updateContentOptions(
  optionType: ContentOptionType,
  values: string[] | ContentOptionItem[],
): Promise<ContentOptionResponse> {
  const usesIds = values.length > 0 && typeof values[0] !== "string";
  return putJson<ContentOptionResponse>(`/content-options/${optionType}`, usesIds ? { items: values } : { values });
}


export function getInvestmentNotes(
  signal?: AbortSignal,
): Promise<InvestmentNote[]> {
  return getJson<InvestmentNote[]>("/notes", signal);
}

export function createInvestmentNote(
  payload: InvestmentNotePayload,
): Promise<InvestmentNote> {
  return sendJson<InvestmentNote>("/notes", "POST", payload);
}

export function updateInvestmentNote(
  noteId: number,
  payload: InvestmentNotePayload,
): Promise<InvestmentNote> {
  return sendJson<InvestmentNote>(`/notes/${noteId}`, "PUT", payload);
}

export function deleteInvestmentNote(noteId: number): Promise<{ deleted: boolean }> {
  return sendJson<{ deleted: boolean }>(`/notes/${noteId}`, "DELETE");
}

export function getKnowledgeArticles(signal?: AbortSignal): Promise<KnowledgeArticle[]> {
  return getJson<KnowledgeArticle[]>("/knowledge", signal);
}

export function createKnowledgeArticle(
  payload: KnowledgeArticlePayload,
): Promise<KnowledgeArticle> {
  return sendJson<KnowledgeArticle>("/knowledge", "POST", payload);
}

export function updateKnowledgeArticle(
  articleId: number,
  payload: KnowledgeArticlePayload,
): Promise<KnowledgeArticle> {
  return sendJson<KnowledgeArticle>(`/knowledge/${articleId}`, "PUT", payload);
}

export function reorderKnowledgeArticles(
  categories: KnowledgeCategoryOrder[],
): Promise<KnowledgeArticle[]> {
  return sendJson<KnowledgeArticle[]>("/knowledge/order", "PUT", { categories });
}

export function deleteKnowledgeArticle(articleId: number): Promise<{ deleted: boolean }> {
  return sendJson<{ deleted: boolean }>(`/knowledge/${articleId}`, "DELETE");
}

export function getAssetDashboard(snapshotId?: number, signal?: AbortSignal): Promise<AssetDashboard> {
  const query = snapshotId === undefined ? "" : `?snapshot_id=${encodeURIComponent(snapshotId)}`;
  return getJson<AssetDashboard>(`/assets${query}`, signal);
}

export function getAssetConfig(signal?: AbortSignal): Promise<AssetConfig> {
  return getJson<AssetConfig>("/assets/config", signal);
}

export function updateAssetConfig(payload: AssetConfig, preserveMissing = false): Promise<AssetConfig> {
  const query = preserveMissing ? "?preserve_missing=true" : "";
  return sendJson<AssetConfig>(`/assets/config${query}`, "PUT", payload);
}

export function saveAssetSnapshot(payload: AssetSnapshotPayload): Promise<AssetDashboard> {
  return sendJson<AssetDashboard>("/assets/snapshots", "POST", payload);
}
