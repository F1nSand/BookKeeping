import { API_STORAGE_NAMESPACE } from "../config";
import { ApiError } from "./api";
import {
  bumpMutationVersion, dedupInFlight, getMutationVersion,
  isCacheFresh, readCache, userLedgersScope, writeCache,
} from "./cache";
import { authenticated } from "./session";

const LEDGERS_TTL_MS = 60 * 1000;

interface LedgersMeta {
  items: LedgerSummary[];
  sharedSupported: boolean;
}

export type LedgerKind = "personal" | "shared";
export type LedgerRole = "admin" | "member";

export interface LedgerSummary {
  id: number;
  kind: LedgerKind;
  name: string;
  timezone: string;
  role: LedgerRole;
  member_count: number;
}

export interface LedgerMember {
  user_id: number;
  nickname: string;
  role: LedgerRole;
  is_self: boolean;
}

export interface LedgerDetail {
  ledger: LedgerSummary;
  members: LedgerMember[];
}

export interface LedgerInvite {
  code: string;
  expires_at: string;
  max_uses: number | null;
  used_count: number;
}

export interface LedgerInvitePreview {
  ledger_id: number;
  ledger_name: string;
  member_count: number;
  inviter_nickname: string;
  already_member: boolean;
  expires_at: string;
}

function key(name: string, userId: number) {
  return name + ":" + API_STORAGE_NAMESPACE + ":" + userId;
}

export function ledgerPath(ledgerId: number, suffix: string): string {
  return ledgerId > 0 ? "/ledgers/" + ledgerId + suffix : suffix;
}

export function virtualPersonalLedger(timezone = "Asia/Shanghai"): LedgerSummary {
  return {
    id: 0,
    kind: "personal",
    name: "个人账本",
    timezone,
    role: "admin",
    member_count: 1,
  };
}

function normalizeLedger(item: LedgerSummary): LedgerSummary {
  return {
    ...item,
    name: (item.name && item.name.trim()) || (item.kind === "personal" ? "个人账本" : "共享账本"),
    timezone: item.timezone || "Asia/Shanghai",
    role: item.role || (item.kind === "personal" ? "admin" : "member"),
    member_count: item.member_count || 1,
  };
}

export function readCachedLedgers(userId: number): LedgerSummary[] {
  const cached: LedgerSummary[] | undefined = wx.getStorageSync(key("qb_ledgers_cache", userId));
  return Array.isArray(cached) && cached.length ? cached.map(normalizeLedger) : [];
}

function saveCachedLedgers(userId: number, items: LedgerSummary[]) {
  wx.setStorageSync(key("qb_ledgers_cache", userId), items.map(normalizeLedger));
}

export function getPersonalLedger(userId: number, fallbackTimezone = "Asia/Shanghai"): LedgerSummary {
  const list = readCachedLedgers(userId);
  return list.find((item) => item.kind === "personal") || virtualPersonalLedger(fallbackTimezone);
}

export function getActiveLedgerId(userId: number): number {
  const stored = wx.getStorageSync(key("qb_active_ledger", userId));
  return typeof stored === "number" ? stored : 0;
}

export function setActiveLedgerId(userId: number, ledgerId: number) {
  wx.setStorageSync(key("qb_active_ledger", userId), ledgerId);
}

export function getActiveLedger(userId: number, fallbackTimezone = "Asia/Shanghai"): LedgerSummary {
  const list = readCachedLedgers(userId);
  const activeId = getActiveLedgerId(userId);
  const matched = list.find((item) => item.id === activeId);
  if (matched) return matched;
  const personal = list.find((item) => item.kind === "personal");
  if (personal) return personal;
  return virtualPersonalLedger(fallbackTimezone);
}

export function fetchLedgers(
  userId: number, fallbackTimezone = "Asia/Shanghai", force = false,
): Promise<{ items: LedgerSummary[]; active: LedgerSummary; sharedSupported: boolean }> {
  const scope = userLedgersScope(userId);
  const cacheKey = "ledgers_meta:" + userId;
  const currentVersion = getMutationVersion(scope);
  if (!force) {
    const cached = readCache<LedgersMeta>(cacheKey, false);
    if (cached && isCacheFresh(cached, LEDGERS_TTL_MS, currentVersion) && cached.value.items.length) {
      const items = cached.value.items;
      const savedId = getActiveLedgerId(userId);
      const active = items.find((item) => item.id === savedId)
        || items.find((item) => item.kind === "personal")
        || items[0];
      return Promise.resolve({ items, active, sharedSupported: cached.value.sharedSupported });
    }
  }

  return dedupInFlight("fetchLedgers:" + userId, async () => {
    try {
      const response = await authenticated<{ items: LedgerSummary[] }>(userId, "/ledgers");
      const items = (response.items || []).map(normalizeLedger);
      if (!items.length) {
        const fallback = virtualPersonalLedger(fallbackTimezone);
        writeCache<LedgersMeta>(cacheKey, { items: [fallback], sharedSupported: false }, { version: getMutationVersion(scope) });
        return { items: [fallback], active: fallback, sharedSupported: false };
      }
      items.sort((a, b) => {
        if (a.kind !== b.kind) return a.kind === "personal" ? -1 : 1;
        return a.id - b.id;
      });
      saveCachedLedgers(userId, items);
      writeCache<LedgersMeta>(cacheKey, { items, sharedSupported: true }, { version: getMutationVersion(scope) });
      const savedId = getActiveLedgerId(userId);
      const active = items.find((item) => item.id === savedId)
        || items.find((item) => item.kind === "personal")
        || items[0];
      setActiveLedgerId(userId, active.id);
      return { items, active, sharedSupported: true };
    } catch (error) {
      // Backwards-compatible fallback when backend hasn't deployed /ledgers yet.
      if (error instanceof ApiError && error.statusCode === 404) {
        const fallback = virtualPersonalLedger(fallbackTimezone);
        writeCache<LedgersMeta>(cacheKey, { items: [fallback], sharedSupported: false }, { version: getMutationVersion(scope) });
        return { items: [fallback], active: fallback, sharedSupported: false };
      }
      throw error;
    }
  });
}

export function markLedgerRevoked(userId: number, ledgerId: number, fallbackTimezone = "Asia/Shanghai"): LedgerSummary {
  const remaining = readCachedLedgers(userId).filter((item) => item.id !== ledgerId);
  if (remaining.length) saveCachedLedgers(userId, remaining);
  bumpMutationVersion(userLedgersScope(userId));
  const personal = remaining.find((item) => item.kind === "personal") || virtualPersonalLedger(fallbackTimezone);
  setActiveLedgerId(userId, personal.id);
  return personal;
}

export async function createSharedLedger(userId: number, name: string, timezone = "Asia/Shanghai"): Promise<LedgerSummary> {
  const created = normalizeLedger(
    await authenticated<LedgerSummary>(userId, "/ledgers", "POST", { name, timezone }),
  );
  const existing = readCachedLedgers(userId).filter((item) => item.id !== created.id);
  saveCachedLedgers(userId, [...existing, created]);
  bumpMutationVersion(userLedgersScope(userId));
  return created;
}

export async function getLedgerDetail(userId: number, ledgerId: number): Promise<LedgerDetail> {
  const detail = await authenticated<LedgerDetail>(userId, "/ledgers/" + ledgerId);
  return { ...detail, ledger: normalizeLedger(detail.ledger) };
}

export async function updateSharedLedger(
  userId: number, ledgerId: number, body: { name?: string; timezone?: string },
): Promise<LedgerSummary> {
  const updated = normalizeLedger(
    await authenticated<LedgerSummary>(userId, "/ledgers/" + ledgerId, "PATCH", body),
  );
  const next = readCachedLedgers(userId).map((item) => (item.id === ledgerId ? updated : item));
  if (next.length) saveCachedLedgers(userId, next);
  bumpMutationVersion(userLedgersScope(userId));
  return updated;
}

export function createLedgerInvite(
  userId: number, ledgerId: number, body: { expires_in_hours?: number; max_uses?: number | null } = {},
): Promise<LedgerInvite> {
  return authenticated<LedgerInvite>(userId, "/ledgers/" + ledgerId + "/invites", "POST", body);
}

export function previewLedgerInvite(userId: number, code: string): Promise<LedgerInvitePreview> {
  return authenticated<LedgerInvitePreview>(userId, "/ledger-invites/" + encodeURIComponent(code));
}

export async function joinLedgerInvite(userId: number, code: string): Promise<LedgerSummary> {
  const joined = normalizeLedger(
    await authenticated<LedgerSummary>(userId, "/ledger-invites/" + encodeURIComponent(code) + "/join", "POST"),
  );
  const existing = readCachedLedgers(userId).filter((item) => item.id !== joined.id);
  saveCachedLedgers(userId, [...existing, joined]);
  setActiveLedgerId(userId, joined.id);
  bumpMutationVersion(userLedgersScope(userId));
  return joined;
}

export function updateMemberRole(
  userId: number, ledgerId: number, memberUserId: number, role: LedgerRole,
): Promise<LedgerMember> {
  bumpMutationVersion(userLedgersScope(userId));
  return authenticated<LedgerMember>(
    userId, "/ledgers/" + ledgerId + "/members/" + memberUserId, "PATCH", { role },
  );
}

export function removeLedgerMember(
  userId: number, ledgerId: number, memberUserId: number,
): Promise<{ removed: boolean; user_id: number }> {
  bumpMutationVersion(userLedgersScope(userId));
  return authenticated<{ removed: boolean; user_id: number }>(
    userId, "/ledgers/" + ledgerId + "/members/" + memberUserId, "DELETE",
  );
}

export async function leaveSharedLedger(userId: number, ledgerId: number): Promise<{ left: boolean; ledger_id: number }> {
  const result = await authenticated<{ left: boolean; ledger_id: number }>(
    userId, "/ledgers/" + ledgerId + "/leave", "POST",
  );
  markLedgerRevoked(userId, ledgerId);
  return result;
}
