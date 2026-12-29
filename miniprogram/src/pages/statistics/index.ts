import {
  dataSignature, getLedgerDataVersion, isCacheFresh, readCache, writeCache,
} from "../../services/cache";
import { fetchCatalog, readCachedCatalog } from "../../services/catalog";
import type { ExportSummaryPayload } from "../../services/export-templates";
import { expenseDate, localTime } from "../../services/ledger";
import type { Category, Expense, Tag } from "../../services/ledger";
import {
  fetchLedgers, getActiveLedger, ledgerPath, readCachedLedgers, setActiveLedgerId, virtualPersonalLedger,
} from "../../services/ledgers";
import type { LedgerSummary } from "../../services/ledgers";
import { authenticated, cachedUser, getSession } from "../../services/session";

type Mode = "week" | "month";
type FilterKey = "categories" | "include" | "exclude";

interface DayTotal { date: string; amount_cents: number; count: number }
interface CategoryTotal { category_id: number; category_name: string; amount_cents: number; ratio: number }
interface TagTotal { tag_id: number; tag_name: string; amount_cents: number; count: number }
interface MemberTotal { user_id: number; nickname: string; amount_cents: number; count: number; ratio: number }
interface Overview {
  summary: {
    raw_total_cents: number; excluded_total_cents: number;
    net_total_cents: number; net_count: number; daily_avg_cents: number;
  };
  daily_series: DayTotal[];
  category_breakdown: CategoryTotal[];
  tag_ranking: TagTotal[];
  member_breakdown?: MemberTotal[];
}
interface DetailContext { kind: "day" | "category" | "tag" | "member"; key: string; title: string }
interface DetailPage { items: Expense[]; total_cents: number; count?: number; total_count?: number }

const colors = ["#1A73E8", "#34A853", "#FBBC04", "#EA4335", "#00ACC1", "#8E6CEF"];
const PAGE_SIZE = 30;
const STATS_TTL_MS = 30 * 1000;
const STATS_MAX_CACHE = 16;

function iso(day: Date) { return day.toISOString().slice(0, 10); }
function utcDate(day: string) { return new Date(day + "T00:00:00Z"); }
function money(cents: number) { return (cents / 100).toFixed(2); }

function period(anchor: string, mode: Mode) {
  const first = utcDate(anchor);
  if (mode === "week") first.setUTCDate(first.getUTCDate() - (first.getUTCDay() + 6) % 7);
  else first.setUTCDate(1);
  const last = new Date(first);
  if (mode === "week") last.setUTCDate(last.getUTCDate() + 6);
  else {
    last.setUTCMonth(last.getUTCMonth() + 1);
    last.setUTCDate(0);
  }
  return { start: iso(first), end: iso(last) };
}

function filterSignature(filters: Record<FilterKey, number[]>): string {
  const c = [...filters.categories].sort((a, b) => a - b).join(",");
  const i = [...filters.include].sort((a, b) => a - b).join(",");
  const e = [...filters.exclude].sort((a, b) => a - b).join(",");
  return c + "|" + i + "|" + e;
}

function statsCacheKey(
  userId: number, ledgerId: number, mode: Mode, start: string, end: string, filters: Record<FilterKey, number[]>,
): string {
  return "stats:" + userId + ":" + ledgerId + ":" + mode + ":" + start + ":" + end + ":" + filterSignature(filters);
}

function query(start: string, end: string, filters: Record<FilterKey, number[]>, createdBy?: string) {
  let qs = "?start_date=" + start + "&end_date=" + end
    + "&category_ids=" + filters.categories.join(",")
    + "&include_tag_ids=" + filters.include.join(",")
    + "&exclude_tag_ids=" + filters.exclude.join(",");
  if (createdBy) qs += "&created_by_user_id=" + createdBy;
  return qs;
}

function emptyOverview(mode: Mode, start: string, end: string) {
  const days: { date: string; amount_cents: number; count: number; amount: string; height: number; delay: number; label: string }[] = [];
  if (start && end) {
    const cursor = utcDate(start);
    const finish = utcDate(end);
    let index = 0;
    while (cursor <= finish && index < 31) {
      days.push({
        date: iso(cursor),
        amount_cents: 0,
        count: 0,
        amount: "0.00",
        height: 0,
        delay: 0,
        label: mode === "week" ? ["一", "二", "三", "四", "五", "六", "日"][index]
          : index === 0 || (index + 1) % 5 === 0 ? String(index + 1) : "",
      });
      cursor.setUTCDate(cursor.getUTCDate() + 1);
      index++;
    }
  }
  return {
    raw: "0.00",
    excluded: "0.00",
    net: "0.00",
    average: "0.00",
    count: 0,
    days,
    categories: [] as (CategoryTotal & { color: string; amount: string; percent: string })[],
    members: [] as (MemberTotal & { color: string; amount: string; percent: string })[],
    ring: "",
    tags: [] as (TagTotal & { amount: string })[],
  };
}

function present(result: Overview, mode: Mode) {
  const summary = result.summary;
  const max = Math.max(1, ...result.daily_series.map((day) => day.amount_cents));
  const days = result.daily_series.map((day, index) => ({
    ...day, amount: money(day.amount_cents), height: day.amount_cents * 100 / max,
    delay: Math.min(index * 18, 220),
    label: mode === "week" ? ["一", "二", "三", "四", "五", "六", "日"][index]
      : index === 0 || (index + 1) % 5 === 0 ? String(index + 1) : "",
  }));
  let angle = 0;
  const stops: string[] = [];
  const shares = result.category_breakdown.map((item) => item.ratio * 1000);
  const tenths = shares.map(Math.floor);
  const remaining = 1000 - tenths.reduce((total, value) => total + value, 0);
  const remainders = shares.map((share, index) => ({ index, remainder: share - tenths[index] }));
  remainders.sort((a, b) => b.remainder - a.remainder);
  for (const { index } of remainders.slice(0, remaining)) tenths[index] += 1;
  const categories = result.category_breakdown.map((category, index) => {
    const color = colors[index % colors.length];
    const next = index === result.category_breakdown.length - 1 ? 360 : angle + category.ratio * 360;
    stops.push(color + " " + angle + "deg " + next + "deg");
    angle = next;
    return { ...category, color, amount: money(category.amount_cents), percent: (tenths[index] / 10).toFixed(1) };
  });
  const members = (result.member_breakdown || []).map((member, index) => ({
    ...member,
    nickname: member.nickname || ("成员 " + member.user_id),
    color: colors[index % colors.length],
    amount: money(member.amount_cents),
    percent: (member.ratio * 100).toFixed(1),
  }));
  return {
    raw: money(summary.raw_total_cents), excluded: money(summary.excluded_total_cents),
    net: money(summary.net_total_cents), average: money(summary.daily_avg_cents), count: summary.net_count,
    days, categories, members, ring: stops.length ? "conic-gradient(" + stops.join(",") + ")" : "",
    tags: result.tag_ranking.map((tag) => ({ ...tag, amount: money(tag.amount_cents) })),
  };
}

function nowFormatted(): string {
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}`;
}

const initialToday = expenseDate(new Date(), "Asia/Shanghai");
const initialPeriod = period(initialToday, "week");

Page({
  data: {
    userId: 0,
    ledgers: [virtualPersonalLedger()] as LedgerSummary[],
    activeLedger: virtualPersonalLedger() as LedgerSummary,
    mode: "week" as Mode,
    today: initialToday,
    anchor: initialToday,
    start: initialPeriod.start,
    end: initialPeriod.end,
    currentPeriod: true,
    filters: { categories: [], include: [], exclude: [] } as Record<FilterKey, number[]>,
    categoryOptions: [] as Category[],
    tagOptions: [] as Tag[],
    filterOpen: "" as FilterKey | "",
    filterOptions: [] as (Tag & { selected: boolean })[],
    loading: false,
    hasOverview: false,
    error: "",
    overview: emptyOverview("week", initialPeriod.start, initialPeriod.end) as ReturnType<typeof present>,
    detail: null as DetailContext | null,
    detailItems: [] as { id: number; category: string; avatar: string; creatorName: string; tags: Tag[]; amount: string; time: string; note: string }[],
    detailCount: 0,
    detailTotal: "0.00",
    detailPage: 0,
    detailLoading: false,
    detailError: "",
    exportOpen: false,
    exportPreparing: false,
    exportPayload: {} as ExportSummaryPayload,
  },

  onLoad() {
    this.hydrateFromCache();
  },

  onShow() {
    const contextChanged = this.hydrateFromCache();
    this.reload(contextChanged, false);
  },

  onPullDownRefresh() {
    this.reload(true, true).finally(() => wx.stopPullDownRefresh());
  },

  retry() {
    this.reload(true, true);
  },

  hydrateFromCache(): boolean {
    const known = cachedUser();
    if (!known) return false;
    const cachedLedgers = readCachedLedgers(known.id);
    const active = getActiveLedger(known.id, known.timezone);
    const ledgers = cachedLedgers.length ? cachedLedgers : [active];
    const ownerChanged = this.owner !== known.id;
    const ledgerChanged = this.activeLedgerId !== active.id;
    const changed = ownerChanged || ledgerChanged;

    const tz = active.timezone || known.timezone;
    const today = expenseDate(new Date(), tz);
    const mode = this.data.mode;
    const filters = changed ? { categories: [], include: [], exclude: [] } : this.data.filters;
    const anchor = this.data.anchor || today;
    const { start, end } = period(anchor, mode);

    const catCache = readCachedCatalog<Category>(known.id, active.id, "categories");
    const tagCache = readCachedCatalog<Tag>(known.id, active.id, "tags");
    const cachedStats = readCache<Overview>(
      statsCacheKey(known.id, active.id, mode, start, end, filters),
      true,
    );

    const patch: Record<string, unknown> = {};
    if (changed) {
      this.owner = known.id;
      this.activeLedgerId = active.id;
      patch.userId = known.id;
      patch.ledgers = ledgers;
      patch.activeLedger = active;
      patch.filters = filters;
      patch.filterOpen = "";
      patch.filterOptions = [];
      patch.detail = null;
      patch.detailItems = [];
      patch.categoryOptions = catCache || [];
      patch.tagOptions = tagCache || [];
    } else {
      if (dataSignature(this.data.ledgers) !== dataSignature(ledgers)) patch.ledgers = ledgers;
      if (dataSignature(this.data.activeLedger) !== dataSignature(active)) patch.activeLedger = active;
      if (catCache && !this.data.categoryOptions.length) patch.categoryOptions = catCache;
      if (tagCache && !this.data.tagOptions.length) patch.tagOptions = tagCache;
    }

    if (this.data.today !== today) patch.today = today;
    if (this.data.anchor !== anchor) patch.anchor = anchor;
    if (this.data.start !== start) patch.start = start;
    if (this.data.end !== end) patch.end = end;
    if (this.data.currentPeriod !== (end >= today)) patch.currentPeriod = end >= today;

    if (cachedStats && cachedStats.value) {
      const nextView = present(cachedStats.value, mode);
      const sig = dataSignature(nextView);
      if (sig !== this.lastOverviewSig || !this.data.hasOverview) {
        this.lastOverviewSig = sig;
        patch.overview = nextView;
        patch.hasOverview = true;
      }
    } else if (changed) {
      const placeholder = emptyOverview(mode, start, end);
      this.lastOverviewSig = "";
      patch.overview = placeholder;
      patch.hasOverview = false;
    }

    if (Object.keys(patch).length) this.setData(patch);
    return changed;
  },

  switchLedger(event: { detail: { ledger: LedgerSummary } }) {
    const target = event.detail && event.detail.ledger;
    const { userId } = this.data;
    if (!target || !userId || target.id === this.data.activeLedger.id) return;
    setActiveLedgerId(userId, target.id);
    this.activeLedgerId = target.id;
    const filters: Record<FilterKey, number[]> = { categories: [], include: [], exclude: [] };
    const tz = target.timezone || "Asia/Shanghai";
    const today = expenseDate(new Date(), tz);
    const anchor = this.data.anchor || today;
    const { start, end } = period(anchor, this.data.mode);
    const cachedStats = readCache<Overview>(
      statsCacheKey(userId, target.id, this.data.mode, start, end, filters),
      true,
    );
    const catCache = readCachedCatalog<Category>(userId, target.id, "categories");
    const tagCache = readCachedCatalog<Tag>(userId, target.id, "tags");
    const nextOverview = cachedStats && cachedStats.value
      ? present(cachedStats.value, this.data.mode)
      : emptyOverview(this.data.mode, start, end);
    this.lastOverviewSig = cachedStats && cachedStats.value ? dataSignature(nextOverview) : "";

    this.setData({
      activeLedger: target,
      filters,
      categoryOptions: catCache || [],
      tagOptions: tagCache || [],
      filterOpen: "",
      filterOptions: [],
      detail: null,
      detailItems: [],
      exportOpen: false,
      today,
      anchor,
      start,
      end,
      currentPeriod: end >= today,
      overview: nextOverview,
      hasOverview: Boolean(cachedStats && cachedStats.value),
      error: "",
    });
    this.reload(true, false);
  },

  async reload(loadOptions = false, force = false) {
    const request = (this.overviewRequest || 0) + 1;
    this.overviewRequest = request;
    if (this.data.error) this.setData({ error: "" });
    try {
      const { user } = await getSession();
      if (request !== this.overviewRequest) return;
      const { items: ledgers, active } = await fetchLedgers(user.id, user.timezone, force);
      if (request !== this.overviewRequest) return;

      const ledgerChanged = this.activeLedgerId !== active.id;
      const ownerChanged = this.owner !== user.id;
      if (ownerChanged || ledgerChanged) {
        this.owner = user.id;
        this.activeLedgerId = active.id;
        const catCache = readCachedCatalog<Category>(user.id, active.id, "categories");
        const tagCache = readCachedCatalog<Tag>(user.id, active.id, "tags");
        this.setData({
          userId: user.id, ledgers, activeLedger: active,
          filters: { categories: [], include: [], exclude: [] },
          categoryOptions: catCache || [],
          tagOptions: tagCache || [],
          filterOpen: "", filterOptions: [], detail: null, detailItems: [],
        });
        loadOptions = true;
      } else if (
        this.data.userId !== user.id
        || dataSignature(this.data.ledgers) !== dataSignature(ledgers)
        || dataSignature(this.data.activeLedger) !== dataSignature(active)
      ) {
        this.setData({ userId: user.id, ledgers, activeLedger: active });
      }

      const tz = active.timezone || user.timezone;
      const today = expenseDate(new Date(), tz);
      const { mode, filters } = this.data;
      const anchor = this.data.anchor || today;
      const { start, end } = period(anchor, mode);
      const periodPatch: Record<string, unknown> = {};
      if (this.data.today !== today) periodPatch.today = today;
      if (this.data.anchor !== anchor) periodPatch.anchor = anchor;
      if (this.data.start !== start) periodPatch.start = start;
      if (this.data.end !== end) periodPatch.end = end;
      if (this.data.currentPeriod !== (end >= today)) periodPatch.currentPeriod = end >= today;
      if (Object.keys(periodPatch).length) this.setData(periodPatch);

      const cacheKey = statsCacheKey(user.id, active.id, mode, start, end, filters);
      const version = getLedgerDataVersion(user.id, active.id);
      const cached = readCache<Overview>(cacheKey, true);

      if (cached && cached.value) {
        const cachedView = present(cached.value, mode);
        const sig = dataSignature(cachedView);
        if (sig !== this.lastOverviewSig || !this.data.hasOverview) {
          this.lastOverviewSig = sig;
          this.setData({ overview: cachedView, hasOverview: true });
        }
        if (!force && isCacheFresh(cached, STATS_TTL_MS, version)) {
          if (loadOptions || !this.data.categoryOptions.length) {
            await this.loadOptions(user.id, active.id, false);
          }
          return;
        }
      }

      this.setData({ loading: true });
      const options = (loadOptions || !this.data.categoryOptions.length)
        ? this.loadOptions(user.id, active.id, force)
        : Promise.resolve();
      const result = await authenticated<Overview>(
        user.id, ledgerPath(active.id, "/statistics/overview" + query(start, end, filters)),
      );
      if (request !== this.overviewRequest) return;
      writeCache(cacheKey, result, {
        persist: true,
        version: getLedgerDataVersion(user.id, active.id),
        lruGroup: "stats:" + user.id + ":" + active.id,
        maxEntries: STATS_MAX_CACHE,
      });
      const nextView = present(result, mode);
      const nextSig = dataSignature(nextView);
      if (nextSig !== this.lastOverviewSig || !this.data.hasOverview) {
        this.lastOverviewSig = nextSig;
        this.setData({ overview: nextView, hasOverview: true, error: "" });
      }
      await options;
    } catch (error) {
      if (request === this.overviewRequest) {
        this.setData({ error: error instanceof Error ? error.message : "统计加载失败，请重试" });
      }
    } finally {
      if (request === this.overviewRequest && this.data.loading) {
        this.setData({ loading: false });
      }
    }
  },

  async loadOptions(userId: number, ledgerId = this.data.activeLedger.id, force = false) {
    try {
      const [categories, tags] = await Promise.all([
        fetchCatalog<Category>(userId, ledgerId, "categories", "", force),
        fetchCatalog<Tag>(userId, ledgerId, "tags", "", force),
      ]);
      if (this.owner !== userId || this.activeLedgerId !== ledgerId) return;
      this.setData({ categoryOptions: categories, tagOptions: tags });
      this.updateFilterOptions();
    } catch {
      // Retain any loaded options. Opening a filter can try again.
    }
  },

  setMode(event: { currentTarget: { dataset: { mode: Mode } } }) {
    const mode = event.currentTarget.dataset.mode;
    if (mode === this.data.mode) return;
    this.setData({ mode });
    this.reload(false, false);
  },

  movePeriod(event: { currentTarget: { dataset: { step: number } } }) {
    const { start, today, mode } = this.data;
    if (!start || !today) return;
    const step = Number(event.currentTarget.dataset.step);
    const next = utcDate(start);
    if (mode === "week") next.setUTCDate(next.getUTCDate() + step * 7);
    else next.setUTCMonth(next.getUTCMonth() + step);
    const anchor = iso(next);
    if (anchor > today) return;
    this.setData({ anchor });
    this.reload(false, false);
  },

  pickPeriod(event: { detail: { value: string } }) {
    this.setData({ anchor: event.detail.value });
    this.reload(false, false);
  },

  toggleFilterPanel(event: { currentTarget: { dataset: { key: FilterKey } } }) {
    const key = event.currentTarget.dataset.key;
    this.setData({ filterOpen: this.data.filterOpen === key ? "" : key });
    this.updateFilterOptions();
    if (this.data.filterOpen && !this.data.filterOptions.length && this.owner) {
      this.loadOptions(this.owner, this.data.activeLedger.id, true);
    }
  },

  updateFilterOptions() {
    const { filterOpen, filters, categoryOptions, tagOptions } = this.data;
    if (!filterOpen) return;
    const choices = filterOpen === "categories" ? categoryOptions : tagOptions;
    this.setData({ filterOptions: choices.map((item) => ({
      ...item, selected: filters[filterOpen].includes(item.id),
    })) });
  },

  toggleFilter(event: { currentTarget: { dataset: { id: number } } }) {
    const key = this.data.filterOpen;
    if (!key) return;
    const id = Number(event.currentTarget.dataset.id);
    const selected = this.data.filters[key] as number[];
    const ids = selected.includes(id) ? selected.filter((item) => item !== id) : [...selected, id];
    this.setData({ filters: { ...this.data.filters, [key]: ids } });
    this.updateFilterOptions();
    this.reload(false, false);
  },

  clearFilters() {
    this.setData({ filters: { categories: [], include: [], exclude: [] } });
    this.updateFilterOptions();
    this.reload(false, false);
  },

  openDetail(event: { currentTarget: { dataset: DetailContext } }) {
    this.setData({
      detail: event.currentTarget.dataset, detailItems: [], detailCount: 0,
      detailTotal: "0.00", detailPage: 0, detailError: "",
    });
    this.loadDetail();
  },

  closeDetail() {
    this.detailRequest = (this.detailRequest || 0) + 1;
    this.setData({ detail: null, detailLoading: false });
  },

  async loadDetail() {
    const { detail, detailLoading, detailPage, filters, start, end, activeLedger } = this.data;
    if (!detail || detailLoading || !this.owner) return;
    const request = (this.detailRequest || 0) + 1;
    this.detailRequest = request;
    this.setData({ detailLoading: true, detailError: "" });
    try {
      const day = detail.kind === "day" ? detail.key : "";
      const selected = detail.kind === "category" ? { ...filters, categories: [Number(detail.key)] } : filters;
      const createdBy = detail.kind === "member" ? detail.key : undefined;
      const suffix = detail.kind === "tag" ? "/statistics/tags/" + detail.key : "/expenses";
      const result = await authenticated<DetailPage>(
        this.owner,
        ledgerPath(activeLedger.id, suffix)
          + query(day || start, day || end, selected, createdBy)
          + "&page=" + (detailPage + 1) + "&page_size=" + PAGE_SIZE,
      );
      if (request !== this.detailRequest) return;
      const isShared = activeLedger.kind === "shared";
      const tz = activeLedger.timezone || "Asia/Shanghai";
      const rows = result.items.map((expense) => ({
        id: expense.id, category: expense.category.name,
        avatar: expense.category.name ? Array.from(expense.category.name)[0] : "支",
        creatorName: isShared && expense.created_by ? expense.created_by.nickname : "",
        tags: (expense.tags || []).filter((tag) => Boolean(tag && tag.name)),
        amount: money(expense.amount_cents),
        time: expense.expense_date + " " + localTime(expense.expense_time, tz), note: expense.note,
      }));
      this.setData({
        detailItems: [...this.data.detailItems, ...rows], detailPage: detailPage + 1,
        detailTotal: money(result.total_cents), detailCount: result.count || result.total_count || 0,
      });
    } catch (error) {
      if (request === this.detailRequest) {
        this.setData({ detailError: error instanceof Error ? error.message : "明细加载失败" });
      }
    } finally {
      if (request === this.detailRequest) this.setData({ detailLoading: false });
    }
  },

  async openExport() {
    const { overview, hasOverview, activeLedger, mode, start, end, filters, exportPreparing } = this.data;
    if (!hasOverview || !overview || exportPreparing) return;
    this.setData({ exportPreparing: true });
    let items: ExportSummaryPayload["items"] = [];
    try {
      if (this.owner) {
        const ledger = getActiveLedger(this.owner, activeLedger.timezone);
        const result = await authenticated<DetailPage>(
          this.owner,
          ledgerPath(ledger.id, "/expenses") + query(start, end, filters) + "&page=1&page_size=15",
        );
        const isShared = activeLedger.kind === "shared";
        const tz = activeLedger.timezone || "Asia/Shanghai";
        items = (result.items || []).map((expense) => ({
          category: expense.category.name,
          amount: money(expense.amount_cents),
          time: expense.expense_date + " " + localTime(expense.expense_time, tz),
          note: expense.note || "",
          creator: isShared && expense.created_by ? expense.created_by.nickname : undefined,
        }));
      }
    } catch {
      // Proceed with overview metrics even if detail fetch fails
    } finally {
      const parts: string[] = [];
      if (filters.categories.length) parts.push(`已选 ${filters.categories.length} 个分类`);
      if (filters.include.length) parts.push(`包含 ${filters.include.length} 标签`);
      if (filters.exclude.length) parts.push(`排除 ${filters.exclude.length} 标签`);
      const payload: ExportSummaryPayload = {
        ledgerName: activeLedger.name,
        ledgerKind: activeLedger.kind,
        memberCount: activeLedger.member_count,
        modeLabel: mode === "week" ? "自然周账单总结" : "自然月账单总结",
        start,
        end,
        filterSummary: parts.join(" · "),
        net: overview.net,
        raw: overview.raw,
        excluded: overview.excluded,
        average: overview.average,
        count: overview.count,
        days: overview.days,
        categories: overview.categories,
        tags: overview.tags,
        members: overview.members,
        items,
        generatedAt: nowFormatted(),
      };
      this.setData({ exportPreparing: false, exportPayload: payload, exportOpen: true });
    }
  },

  closeExport() {
    this.setData({ exportOpen: false });
  },
});
