import { API_STORAGE_NAMESPACE } from "../config";
import { ApiError } from "./api";
import { bumpLedgerDataVersion, readCache, writeCache } from "./cache";
import { ledgerPath, markLedgerRevoked } from "./ledgers";
import type { LedgerSummary } from "./ledgers";
import { authenticated } from "./session";

const HISTORY_CACHE_MAX_DAYS = 14;

function historyDayCacheKey(userId: number, ledgerId: number, day: string): string {
  return "day:" + userId + ":" + ledgerId + ":" + day;
}

function historyLruGroup(userId: number, ledgerId: number): string {
  return "days:" + userId + ":" + ledgerId;
}

export function localTime(moment: string, timezone = "Asia/Shanghai"): string {
  if (!moment) return "";
  const ms = Date.parse(moment);
  if (Number.isNaN(ms)) return moment.slice(11, 16);
  if (timezone === "Asia/Shanghai") {
    return new Date(ms + 8 * 60 * 60 * 1000).toISOString().slice(11, 16);
  }
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(new Date(ms));
}

export interface Category {
  id: number;
  name: string;
}

export interface Tag {
  id: number;
  name: string;
}

export interface ExpenseCreator {
  user_id: number;
  nickname: string;
}

export interface Expense {
  amount_cents: number;
  id: number;
  expense_date: string;
  expense_time: string;
  category: Category;
  tags: Tag[];
  note: string;
  client_request_id: string | null;
  version?: number;
  created_by?: ExpenseCreator;
}

export interface Snapshot {
  date: string;
  categories: Category[];
  tags: Tag[];
  items: Expense[];
}

export interface ExpenseInput {
  client_request_id: string;
  amount_cents: number;
  category_id: number;
  tag_ids: number[];
  expense_date: string;
  expense_time: string;
  note: string;
}

export type ExpensePatch = Partial<Omit<ExpenseInput, "client_request_id">> & {
  expected_version?: number;
};

export interface Pending {
  body: ExpenseInput;
  categoryName: string;
  tags: Tag[];
  error?: string;
  reason?: "validation" | "membership_revoked";
  ledgerId?: number;
  ledgerName?: string;
}

export interface Draft {
  amount: string;
  note: string;
  selectedCategory: number;
  selectedTags: number[];
  time?: string;
  quickTags?: Tag[];
}

interface SyncResult {
  client_request_id?: string;
  status: "synced" | "failed";
  message?: string;
  code?: number;
}

function legacyKey(name: string, userId: number) {
  return name + ":" + API_STORAGE_NAMESPACE + ":" + userId;
}

function key(name: string, userId: number, ledgerId: number) {
  return name + ":" + API_STORAGE_NAMESPACE + ":" + userId + ":" + ledgerId;
}

function versionKey(userId: number, ledgerId: number) {
  return userId + ":" + ledgerId;
}

const snapshotVersions = new Map<string, number>();

export function migrateLegacyPersonalStorage(userId: number, personalLedgerId: number) {
  if (personalLedgerId <= 0) return;
  const doneKey = key("qb_migrated_v2", userId, personalLedgerId);
  if (wx.getStorageSync(doneKey)) return;

  // Migrate both legacy V1 (no ledgerId) and virtual personal (ledgerId=0) caches/queues/drafts
  const sources = [
    (name: string) => legacyKey(name, userId),
    (name: string) => key(name, userId, 0),
  ];

  const existingQueue: Pending[] = wx.getStorageSync(key("qb_offline_queue", userId, personalLedgerId)) || [];
  const mergedQueue = [...existingQueue];
  const seenIds = new Set(mergedQueue.map((item) => item.body.client_request_id));

  for (const getSrc of sources) {
    const oldQueue: Pending[] | undefined = wx.getStorageSync(getSrc("qb_offline_queue"));
    if (Array.isArray(oldQueue) && oldQueue.length) {
      for (const item of oldQueue) {
        if (!seenIds.has(item.body.client_request_id)) {
          mergedQueue.push(item);
          seenIds.add(item.body.client_request_id);
        }
      }
      wx.removeStorageSync(getSrc("qb_offline_queue"));
    }

    for (const simple of ["qb_today_cache", "qb_history_cache", "qb_draft_current"]) {
      const targetKey = key(simple, userId, personalLedgerId);
      const oldVal = wx.getStorageSync(getSrc(simple));
      if (oldVal && !wx.getStorageSync(targetKey)) {
        wx.setStorageSync(targetKey, oldVal);
      }
      if (oldVal) wx.removeStorageSync(getSrc(simple));
    }
  }

  if (mergedQueue.length) {
    wx.setStorageSync(key("qb_offline_queue", userId, personalLedgerId), mergedQueue);
  }
  wx.setStorageSync(doneKey, true);
}

function cacheExpense(userId: number, ledgerId: number, id: number, expense?: Expense) {
  const vk = versionKey(userId, ledgerId);
  snapshotVersions.set(vk, (snapshotVersions.get(vk) || 0) + 1);
  bumpLedgerDataVersion(userId, ledgerId);
  for (const name of ["qb_today_cache", "qb_history_cache"]) {
    const storageKey = key(name, userId, ledgerId);
    const snapshot: Snapshot | undefined = wx.getStorageSync(storageKey);
    if (!snapshot) continue;
    const items = snapshot.items.filter((item) => item.id !== id);
    if (expense && expense.expense_date === snapshot.date) items.unshift(expense);
    wx.setStorageSync(storageKey, { ...snapshot, items });
  }
  if (expense && expense.expense_date) {
    const dayKey = historyDayCacheKey(userId, ledgerId, expense.expense_date);
    const cached = readCache<Snapshot>(dayKey, true);
    if (cached && cached.value) {
      const items = cached.value.items.filter((item) => item.id !== id);
      items.unshift(expense);
      writeCache(dayKey, { ...cached.value, items }, {
        persist: true,
        lruGroup: historyLruGroup(userId, ledgerId),
        maxEntries: HISTORY_CACHE_MAX_DAYS,
      });
    }
  }
}

export async function patchExpense(
  userId: number, ledgerId: number, id: number, changes: ExpensePatch, operationId: string,
) {
  const expense = await authenticated<Expense>(
    userId, ledgerPath(ledgerId, "/expenses/" + id), "PATCH", {
      ...changes, client_request_id: operationId,
    },
  );
  cacheExpense(userId, ledgerId, id, expense);
  return expense;
}

export async function deleteExpense(userId: number, ledgerId: number, id: number, day?: string) {
  await authenticated(userId, ledgerPath(ledgerId, "/expenses/" + id), "DELETE");
  cacheExpense(userId, ledgerId, id);
  if (day) {
    const dayKey = historyDayCacheKey(userId, ledgerId, day);
    const cached = readCache<Snapshot>(dayKey, true);
    if (cached && cached.value) {
      const items = cached.value.items.filter((item) => item.id !== id);
      writeCache(dayKey, { ...cached.value, items }, {
        persist: true,
        lruGroup: historyLruGroup(userId, ledgerId),
        maxEntries: HISTORY_CACHE_MAX_DAYS,
      });
    }
  }
}

export async function undoExpenseDeletion(userId: number, ledgerId: number, id: number) {
  const expense = await authenticated<Expense>(
    userId, ledgerPath(ledgerId, "/expenses/" + id + "/restore"), "POST",
  );
  cacheExpense(userId, ledgerId, id, expense);
}

function draftKey(userId: number, ledgerId: number, day: string) {
  return key(day ? "qb_draft_current:" + day : "qb_draft_current", userId, ledgerId);
}

export function readLedger(
  userId: number, ledgerId: number, day = "",
): { snapshot?: Snapshot; queue: Pending[]; draft?: Draft } {
  let snapshot: Snapshot | undefined;
  if (day) {
    const multi = readCache<Snapshot>(historyDayCacheKey(userId, ledgerId, day), true);
    if (multi && multi.value && multi.value.date === day) {
      snapshot = multi.value;
    } else {
      const legacy: Snapshot | undefined = wx.getStorageSync(key("qb_history_cache", userId, ledgerId));
      if (legacy && legacy.date === day) snapshot = legacy;
    }
  } else {
    snapshot = wx.getStorageSync(key("qb_today_cache", userId, ledgerId)) || undefined;
  }
  return {
    snapshot,
    queue: wx.getStorageSync(key("qb_offline_queue", userId, ledgerId)) || [],
    draft: wx.getStorageSync(draftKey(userId, ledgerId, day)) || undefined,
  };
}

export function saveDraft(userId: number, ledgerId: number, draft: Draft, day = "") {
  wx.setStorageSync(draftKey(userId, ledgerId, day), draft);
}

export function saveQueue(userId: number, ledgerId: number, queue: Pending[]) {
  wx.setStorageSync(key("qb_offline_queue", userId, ledgerId), queue);
}

export function getPendingCount(userId: number, ledgerId: number): number {
  const queue: Pending[] = wx.getStorageSync(key("qb_offline_queue", userId, ledgerId)) || [];
  return queue.filter((item) => !item.error).length;
}

export function readRevokedDrafts(userId: number): Pending[] {
  const list: Pending[] | undefined = wx.getStorageSync(legacyKey("qb_revoked_drafts", userId));
  return Array.isArray(list) ? list : [];
}

function saveRevokedDrafts(userId: number, list: Pending[]) {
  wx.setStorageSync(legacyKey("qb_revoked_drafts", userId), list);
}

export function archiveRevokedDrafts(userId: number, ledger: LedgerSummary, items: Pending[], reasonMessage: string) {
  if (!items.length) return;
  const existing = readRevokedDrafts(userId);
  const seen = new Set(existing.map((item) => item.body.client_request_id));
  const next = [...existing];
  for (const item of items) {
    if (seen.has(item.body.client_request_id)) continue;
    next.unshift({
      ...item,
      reason: "membership_revoked",
      error: reasonMessage,
      ledgerId: ledger.id,
      ledgerName: ledger.name,
    });
    seen.add(item.body.client_request_id);
  }
  saveRevokedDrafts(userId, next);
}

export function removeRevokedDraft(userId: number, clientRequestId: string) {
  const next = readRevokedDrafts(userId).filter((item) => item.body.client_request_id !== clientRequestId);
  saveRevokedDrafts(userId, next);
}

export function requestId(): string {
  // This UUID correlates retries. It is not an authentication credential.
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (symbol) => {
    const digit = Math.floor(Math.random() * 16);
    return (symbol === "x" ? digit : (digit & 3) | 8).toString(16);
  });
}

export function expenseDate(moment: Date, timezone: string): string {
  if (timezone === "Asia/Shanghai") {
    return new Date(moment.getTime() + 8 * 60 * 60 * 1000).toISOString().slice(0, 10);
  }
  const parts = new Intl.DateTimeFormat("en", {
    timeZone: timezone, year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(moment);
  const get = (name: string) => parts.find((part) => part.type === name);
  return [get("year"), get("month"), get("day")].map((part) => part && part.value).join("-");
}

export function expenseTime(day: string, time: string, timezone: string): string {
  if (timezone === "Asia/Shanghai") return day + "T" + time + ":00+08:00";
  const target = Date.parse(day + "T" + time + ":00Z");
  const formatter = new Intl.DateTimeFormat("en-GB", {
    timeZone: timezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  let instant = target;
  for (let attempt = 0; attempt < 3; attempt++) {
    const date = new Date(instant);
    const local = Date.parse(expenseDate(date, timezone) + "T" + formatter.format(date) + ":00Z");
    if (local === target) return date.toISOString();
    instant += target - local;
  }
  throw new Error("所选时刻在该时区不可用，请调整时间");
}

function isMembershipRevoked(error: unknown, ledger: LedgerSummary): boolean {
  if (!(error instanceof ApiError)) return false;
  if (error.code === 40302) return true;
  return ledger.kind === "shared" && error.statusCode === 403 && error.code === 40301;
}

export async function syncLedger(
  userId: number, ledger: LedgerSummary, day: string, historical = false,
): Promise<{ more: boolean; revoked?: boolean }> {
  const ledgerId = ledger.id;
  const { queue } = readLedger(userId, ledgerId);
  const pending = queue.filter((item) => !item.error).slice(0, 100);
  const outcomes = new Map<string, SyncResult>();

  if (pending.length) {
    try {
      const response = await authenticated<{ results: SyncResult[] }>(
        userId,
        ledgerPath(ledgerId, "/expenses/batch-sync"),
        "POST",
        { items: pending.map((item) => item.body) },
      );
      for (const result of response.results) {
        if (result.client_request_id) outcomes.set(result.client_request_id, result);
      }
    } catch (error) {
      if (isMembershipRevoked(error, ledger)) {
        const msg = (error instanceof Error && error.message) || "你已不在该共享账本中";
        const allPending = readLedger(userId, ledgerId).queue;
        archiveRevokedDrafts(userId, ledger, allPending, msg);
        saveQueue(userId, ledgerId, []);
        markLedgerRevoked(userId, ledgerId);
        return { more: false, revoked: true };
      }
      throw error;
    }
  }

  // Save the server snapshot before clearing submitted items. A failed read can safely retry.
  const vk = versionKey(userId, ledgerId);
  const version = snapshotVersions.get(vk);
  let catalog: { items: Category[] };
  let today: { recent_tags: Tag[]; items: Expense[] };
  try {
    [catalog, today] = await Promise.all([
      authenticated<{ items: Category[] }>(userId, ledgerPath(ledgerId, "/categories")),
      authenticated<{ recent_tags: Tag[]; items: Expense[] }>(
        userId, ledgerPath(ledgerId, "/expenses/today?date=" + day),
      ),
    ]);
  } catch (error) {
    if (isMembershipRevoked(error, ledger)) {
      const msg = (error instanceof Error && error.message) || "你已不在该共享账本中";
      const allPending = readLedger(userId, ledgerId).queue;
      archiveRevokedDrafts(userId, ledger, allPending, msg);
      saveQueue(userId, ledgerId, []);
      markLedgerRevoked(userId, ledgerId);
      return { more: false, revoked: true };
    }
    throw error;
  }

  if (snapshotVersions.get(vk) !== version) return { more: true };
  const snapshot: Snapshot = {
    date: day, categories: catalog.items, tags: today.recent_tags, items: today.items,
  };
  if (historical) {
    wx.setStorageSync(key("qb_history_cache", userId, ledgerId), snapshot);
    writeCache(historyDayCacheKey(userId, ledgerId, day), snapshot, {
      persist: true,
      lruGroup: historyLruGroup(userId, ledgerId),
      maxEntries: HISTORY_CACHE_MAX_DAYS,
    });
  } else {
    wx.setStorageSync(key("qb_today_cache", userId, ledgerId), snapshot);
  }

  const latest = readLedger(userId, ledgerId).queue;
  const next: Pending[] = [];
  let settled = 0;
  let syncedAny = false;
  for (const record of latest) {
    const result = outcomes.get(record.body.client_request_id);
    if (result && result.status === "synced") {
      settled++;
      syncedAny = true;
      continue;
    }
    if (result && (result.code === 40001 || result.code === 40401 || result.code === 40901)) {
      next.push({ ...record, reason: "validation", error: result.message || "请检查账单内容" });
      settled++;
    } else {
      next.push(record);
    }
  }
  saveQueue(userId, ledgerId, next);
  if (syncedAny) bumpLedgerDataVersion(userId, ledgerId);
  return { more: pending.length === 100 && settled > 0 && next.some((item) => !item.error) };
}
