import { API_STORAGE_NAMESPACE } from "../config";

export interface CacheRecord<T> {
  value: T;
  updatedAt: number;
  version: number;
}

interface WriteOptions {
  persist?: boolean;
  version?: number;
  lruGroup?: string;
  maxEntries?: number;
}

const memoryStore = new Map<string, CacheRecord<unknown>>();
const mutationVersions = new Map<string, number>();
const inFlightTasks = new Map<string, Promise<unknown>>();
const lruMemory = new Map<string, string[]>();

function storageKey(cacheKey: string): string {
  return "qb_c:" + API_STORAGE_NAMESPACE + ":" + cacheKey;
}

function lruStorageKey(group: string): string {
  return "qb_lru:" + API_STORAGE_NAMESPACE + ":" + group;
}

export function getMutationVersion(scope: string): number {
  return mutationVersions.get(scope) || 0;
}

export function bumpMutationVersion(scope: string): number {
  const next = (mutationVersions.get(scope) || 0) + 1;
  mutationVersions.set(scope, next);
  return next;
}

export function ledgerDataScope(userId: number, ledgerId: number): string {
  return "ledger:" + userId + ":" + ledgerId;
}

export function getLedgerDataVersion(userId: number, ledgerId: number): number {
  return getMutationVersion(ledgerDataScope(userId, ledgerId));
}

export function bumpLedgerDataVersion(userId: number, ledgerId: number): number {
  return bumpMutationVersion(ledgerDataScope(userId, ledgerId));
}

export function userLedgersScope(userId: number): string {
  return "ledgers:" + userId;
}

export function readCache<T>(cacheKey: string, persist = false): CacheRecord<T> | undefined {
  const mem = memoryStore.get(cacheKey);
  if (mem) return mem as CacheRecord<T>;
  if (!persist) return undefined;
  try {
    const stored = wx.getStorageSync(storageKey(cacheKey)) as CacheRecord<T> | undefined;
    if (stored && typeof stored === "object" && "value" in stored && typeof stored.updatedAt === "number") {
      memoryStore.set(cacheKey, stored);
      return stored;
    }
  } catch {
    // Ignore storage read errors
  }
  return undefined;
}

function trackLru(group: string, cacheKey: string, maxEntries: number, persist: boolean) {
  let keys = lruMemory.get(group);
  if (!keys && persist) {
    try {
      const stored = wx.getStorageSync(lruStorageKey(group));
      keys = Array.isArray(stored) ? stored : [];
    } catch {
      keys = [];
    }
  }
  if (!keys) keys = [];
  const next = [cacheKey, ...keys.filter((k) => k !== cacheKey)];
  while (next.length > maxEntries) {
    const evicted = next.pop();
    if (!evicted) break;
    memoryStore.delete(evicted);
    if (persist) {
      try {
        wx.removeStorageSync(storageKey(evicted));
      } catch {
        // Ignore
      }
    }
  }
  lruMemory.set(group, next);
  if (persist) {
    try {
      wx.setStorageSync(lruStorageKey(group), next);
    } catch {
      // Ignore
    }
  }
}

export function writeCache<T>(cacheKey: string, value: T, options: WriteOptions = {}): CacheRecord<T> {
  const { persist = false, version = 0, lruGroup, maxEntries = 16 } = options;
  const record: CacheRecord<T> = {
    value,
    updatedAt: Date.now(),
    version,
  };
  memoryStore.set(cacheKey, record);
  if (persist) {
    try {
      wx.setStorageSync(storageKey(cacheKey), record);
    } catch {
      // Ignore quota errors; L1 cache still works
    }
  }
  if (lruGroup) {
    trackLru(lruGroup, cacheKey, maxEntries, persist);
  }
  return record;
}

export function removeCache(cacheKey: string, persist = false) {
  memoryStore.delete(cacheKey);
  if (persist) {
    try {
      wx.removeStorageSync(storageKey(cacheKey));
    } catch {
      // Ignore
    }
  }
}

export function isCacheFresh(
  record: CacheRecord<unknown> | undefined,
  ttlMs: number,
  expectedVersion?: number,
): boolean {
  if (!record) return false;
  if (typeof expectedVersion === "number" && record.version !== expectedVersion) return false;
  return Date.now() - record.updatedAt < ttlMs;
}

export function dedupInFlight<T>(key: string, task: () => Promise<T>): Promise<T> {
  const existing = inFlightTasks.get(key);
  if (existing) return existing as Promise<T>;
  const promise = task().finally(() => {
    inFlightTasks.delete(key);
  });
  inFlightTasks.set(key, promise);
  return promise;
}

export function dataSignature(value: unknown): string {
  try {
    return JSON.stringify(value);
  } catch {
    return String(Date.now());
  }
}
