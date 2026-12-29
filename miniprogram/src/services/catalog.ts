import {
  bumpLedgerDataVersion, dedupInFlight, getLedgerDataVersion,
  isCacheFresh, readCache, writeCache,
} from "./cache";
import type { Category, Tag } from "./ledger";
import { ledgerPath } from "./ledgers";
import { authenticated } from "./session";

export interface ManagedCategory extends Category {
  sort_order: number;
  is_system: boolean;
}

export interface CreatedTag extends Tag {
  created: boolean;
}

export type CatalogKind = "categories" | "tags";

const CATALOG_TTL_MS = 2 * 60 * 1000;

function catalogCacheKey(userId: number, ledgerId: number, kind: CatalogKind): string {
  return "cat:" + userId + ":" + ledgerId + ":" + kind;
}

export function readCachedCatalog<T extends Category | ManagedCategory | Tag>(
  userId: number, ledgerId: number, kind: CatalogKind,
): T[] | null {
  const cached = readCache<T[]>(catalogCacheKey(userId, ledgerId, kind), true);
  return cached && Array.isArray(cached.value) ? cached.value : null;
}

export function writeCachedCatalog<T>(userId: number, ledgerId: number, kind: CatalogKind, items: T[]) {
  writeCache(catalogCacheKey(userId, ledgerId, kind), items, {
    persist: true,
    version: getLedgerDataVersion(userId, ledgerId),
  });
}

export function fetchCatalog<T extends Category | ManagedCategory | Tag>(
  userId: number, ledgerId: number, kind: CatalogKind, keyword = "", force = false,
): Promise<T[]> {
  const trimmed = keyword.trim();
  const cacheKey = catalogCacheKey(userId, ledgerId, kind);
  const currentVersion = getLedgerDataVersion(userId, ledgerId);
  if (!trimmed && !force) {
    const cached = readCache<T[]>(cacheKey, true);
    if (cached && isCacheFresh(cached, CATALOG_TTL_MS, currentVersion)) {
      return Promise.resolve(cached.value);
    }
  }
  const suffix = kind === "tags"
    ? "?limit=200" + (trimmed ? "&keyword=" + encodeURIComponent(trimmed) : "")
    : "";
  const reqKey = "catalog:" + userId + ":" + ledgerId + ":" + kind + ":" + trimmed;
  return dedupInFlight(reqKey, async () => {
    const result = await authenticated<{ items: T[] }>(
      userId, ledgerPath(ledgerId, "/" + kind + suffix),
    );
    if (!trimmed) {
      writeCache(cacheKey, result.items, {
        persist: true,
        version: getLedgerDataVersion(userId, ledgerId),
      });
    }
    return result.items;
  });
}

export async function createTag(userId: number, ledgerId: number, name: string) {
  const created = await authenticated<CreatedTag>(userId, ledgerPath(ledgerId, "/tags"), "POST", { name });
  bumpLedgerDataVersion(userId, ledgerId);
  const cached = readCachedCatalog<Tag>(userId, ledgerId, "tags");
  if (cached && !cached.some((item) => item.id === created.id)) {
    writeCachedCatalog(userId, ledgerId, "tags", [{ id: created.id, name: created.name }, ...cached]);
  }
  return created;
}

export function notifyCatalogMutated(userId: number, ledgerId: number) {
  bumpLedgerDataVersion(userId, ledgerId);
}
