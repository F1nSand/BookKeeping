import { API_STORAGE_NAMESPACE } from "../config";
import { authenticated } from "./session";

export interface Category {
  id: number;
  name: string;
}

export interface Tag {
  id: number;
  name: string;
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

export type ExpensePatch = Partial<Omit<ExpenseInput, "client_request_id">>;

export interface Pending {
  body: ExpenseInput;
  categoryName: string;
  tags: Tag[];
  error?: string;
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

function key(name: string, userId: number) {
  return name + ":" + API_STORAGE_NAMESPACE + ":" + userId;
}

const snapshotVersions = new Map<number, number>();

function cacheExpense(userId: number, id: number, expense?: Expense) {
  snapshotVersions.set(userId, (snapshotVersions.get(userId) || 0) + 1);
  for (const name of ["qb_today_cache", "qb_history_cache"]) {
    const storageKey = key(name, userId);
    const snapshot: Snapshot | undefined = wx.getStorageSync(storageKey);
    if (!snapshot) continue;
    const items = snapshot.items.filter((item) => item.id !== id);
    if (expense && expense.expense_date === snapshot.date) items.unshift(expense);
    wx.setStorageSync(storageKey, { ...snapshot, items });
  }
}

export async function patchExpense(userId: number, id: number, changes: ExpensePatch, operationId: string) {
  const expense = await authenticated<Expense>(userId, "/expenses/" + id, "PATCH", {
    ...changes, client_request_id: operationId,
  });
  cacheExpense(userId, id, expense);
  return expense;
}

export async function deleteExpense(userId: number, id: number) {
  await authenticated(userId, "/expenses/" + id, "DELETE");
  cacheExpense(userId, id);
}

export async function undoExpenseDeletion(userId: number, id: number) {
  const expense = await authenticated<Expense>(userId, "/expenses/" + id + "/restore", "POST");
  cacheExpense(userId, id, expense);
}

function draftKey(userId: number, day: string) {
  return key(day ? "qb_draft_current:" + day : "qb_draft_current", userId);
}

export function readLedger(userId: number, day = ""): { snapshot?: Snapshot; queue: Pending[]; draft?: Draft } {
  const snapshot: Snapshot | undefined = wx.getStorageSync(key(day ? "qb_history_cache" : "qb_today_cache", userId));
  return {
    snapshot: snapshot && (!day || snapshot.date === day) ? snapshot : undefined,
    queue: wx.getStorageSync(key("qb_offline_queue", userId)) || [],
    draft: wx.getStorageSync(draftKey(userId, day)) || undefined,
  };
}

export function saveDraft(userId: number, draft: Draft, day = "") {
  wx.setStorageSync(draftKey(userId, day), draft);
}

export function saveQueue(userId: number, queue: Pending[]) {
  wx.setStorageSync(key("qb_offline_queue", userId), queue);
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

export async function syncLedger(userId: number, day: string, historical = false) {
  const { queue } = readLedger(userId);
  const pending = queue.filter((item) => !item.error).slice(0, 100);
  const outcomes = new Map<string, SyncResult>();
  if (pending.length) {
    const response = await authenticated<{ results: SyncResult[] }>(
      userId, "/expenses/batch-sync", "POST", { items: pending.map((item) => item.body) },
    );
    for (const result of response.results) {
      if (result.client_request_id) outcomes.set(result.client_request_id, result);
    }
  }

  // Save the server snapshot before clearing submitted items. A failed read can safely retry.
  const version = snapshotVersions.get(userId);
  const [catalog, today] = await Promise.all([
    authenticated<{ items: Category[] }>(userId, "/categories"),
    authenticated<{ recent_tags: Tag[]; items: Expense[] }>(userId, "/expenses/today?date=" + day),
  ]);
  if (snapshotVersions.get(userId) !== version) return { more: true };
  const snapshot: Snapshot = {
    date: day, categories: catalog.items, tags: today.recent_tags, items: today.items,
  };
  wx.setStorageSync(key(historical ? "qb_history_cache" : "qb_today_cache", userId), snapshot);

  const latest = readLedger(userId).queue;
  const next: Pending[] = [];
  let settled = 0;
  for (const record of latest) {
    const result = outcomes.get(record.body.client_request_id);
    if (result && result.status === "synced") {
      settled++;
      continue;
    }
    if (result && (result.code === 40001 || result.code === 40401 || result.code === 40901)) {
      next.push({ ...record, error: result.message || "请检查账单内容" });
      settled++;
    } else {
      next.push(record);
    }
  }
  saveQueue(userId, next);
  return { more: pending.length === 100 && settled > 0 && next.some((item) => !item.error) };
}
