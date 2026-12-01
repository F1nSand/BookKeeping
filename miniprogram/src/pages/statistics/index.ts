import { expenseDate } from "../../services/ledger";
import type { Category, Expense, Tag } from "../../services/ledger";
import { authenticated, getSession } from "../../services/session";

type Mode = "week" | "month";
type FilterKey = "categories" | "include" | "exclude";

interface DayTotal { date: string; amount_cents: number; count: number }
interface CategoryTotal { category_id: number; category_name: string; amount_cents: number; ratio: number }
interface TagTotal { tag_id: number; tag_name: string; amount_cents: number; count: number }
interface Overview {
  summary: {
    raw_total_cents: number; excluded_total_cents: number;
    net_total_cents: number; net_count: number; daily_avg_cents: number;
  };
  daily_series: DayTotal[];
  category_breakdown: CategoryTotal[];
  tag_ranking: TagTotal[];
}
interface DetailContext { kind: "day" | "category" | "tag"; key: string; title: string }
interface DetailPage { items: Expense[]; total_cents: number; count?: number; total_count?: number }

const colors = ["#34589f", "#6964aa", "#2d777f", "#ad6a43", "#717f51", "#9d5d79"];
const PAGE_SIZE = 30;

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

function query(start: string, end: string, filters: Record<FilterKey, number[]>) {
  return "?start_date=" + start + "&end_date=" + end
    + "&category_ids=" + filters.categories.join(",")
    + "&include_tag_ids=" + filters.include.join(",")
    + "&exclude_tag_ids=" + filters.exclude.join(",");
}

function present(result: Overview, mode: Mode) {
  const summary = result.summary;
  const max = Math.max(1, ...result.daily_series.map((day) => day.amount_cents));
  const days = result.daily_series.map((day, index) => ({
    ...day, amount: money(day.amount_cents), height: day.amount_cents * 100 / max,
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
  return {
    raw: money(summary.raw_total_cents), excluded: money(summary.excluded_total_cents),
    net: money(summary.net_total_cents), average: money(summary.daily_avg_cents), count: summary.net_count,
    days, categories, ring: stops.length ? "conic-gradient(" + stops.join(",") + ")" : "",
    tags: result.tag_ranking.map((tag) => ({ ...tag, amount: money(tag.amount_cents) })),
  };
}

Page({
  data: {
    mode: "week" as Mode,
    today: "",
    anchor: "",
    start: "",
    end: "",
    currentPeriod: false,
    filters: { categories: [], include: [], exclude: [] } as Record<FilterKey, number[]>,
    categoryOptions: [] as Category[],
    tagOptions: [] as Tag[],
    filterOpen: "" as FilterKey | "",
    filterOptions: [] as (Tag & { selected: boolean })[],
    loading: true,
    error: "",
    overview: null as ReturnType<typeof present> | null,
    detail: null as DetailContext | null,
    detailItems: [] as { id: number; category: string; amount: string; time: string; note: string }[],
    detailCount: 0,
    detailTotal: "0.00",
    detailPage: 0,
    detailLoading: false,
    detailError: "",
  },

  onShow() {
    if (this.data.detail) this.closeDetail();
    this.reload(true);
  },

  retry() {
    this.reload(true);
  },

  async reload(loadOptions = false) {
    const request = (this.overviewRequest || 0) + 1;
    this.overviewRequest = request;
    this.setData({ loading: true, error: "", overview: null });
    try {
      const { user } = await getSession();
      if (request !== this.overviewRequest) return;
      const today = expenseDate(new Date(), user.timezone);
      if (this.owner !== user.id) {
        this.owner = user.id;
        this.setData({
          filters: { categories: [], include: [], exclude: [] }, categoryOptions: [], tagOptions: [],
          filterOpen: "", filterOptions: [], detail: null, detailItems: [],
        });
        loadOptions = true;
      }
      const { mode, filters } = this.data;
      const anchor = this.data.anchor || today;
      const { start, end } = period(anchor, mode);
      this.setData({ today, anchor, start, end, currentPeriod: end >= today });
      const options = loadOptions ? this.loadOptions(user.id) : Promise.resolve();
      const result = await authenticated<Overview>(user.id, "/statistics/overview" + query(start, end, filters));
      if (request === this.overviewRequest) this.setData({ overview: present(result, mode) });
      await options;
    } catch (error) {
      if (request === this.overviewRequest) {
        this.setData({ error: error instanceof Error ? error.message : "统计加载失败，请重试" });
      }
    } finally {
      if (request === this.overviewRequest) this.setData({ loading: false });
    }
  },

  async loadOptions(userId: number) {
    try {
      const [categories, tags] = await Promise.all([
        authenticated<{ items: Category[] }>(userId, "/categories"),
        authenticated<{ items: Tag[] }>(userId, "/tags?limit=200"),
      ]);
      if (this.owner !== userId) return;
      this.setData({ categoryOptions: categories.items, tagOptions: tags.items });
      this.updateFilterOptions();
    } catch {
      // Retain any loaded options. Opening a filter can try again.
    }
  },

  setMode(event: { currentTarget: { dataset: { mode: Mode } } }) {
    const mode = event.currentTarget.dataset.mode;
    if (mode === this.data.mode) return;
    this.setData({ mode });
    this.reload();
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
    this.reload();
  },

  pickPeriod(event: { detail: { value: string } }) {
    this.setData({ anchor: event.detail.value });
    this.reload();
  },

  toggleFilterPanel(event: { currentTarget: { dataset: { key: FilterKey } } }) {
    const key = event.currentTarget.dataset.key;
    this.setData({ filterOpen: this.data.filterOpen === key ? "" : key });
    this.updateFilterOptions();
    if (this.data.filterOpen && !this.data.filterOptions.length && this.owner) this.loadOptions(this.owner);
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
    this.reload();
  },

  clearFilters() {
    this.setData({ filters: { categories: [], include: [], exclude: [] } });
    this.updateFilterOptions();
    this.reload();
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
    const { detail, detailLoading, detailPage, filters, start, end } = this.data;
    if (!detail || detailLoading || !this.owner) return;
    const request = (this.detailRequest || 0) + 1;
    this.detailRequest = request;
    this.setData({ detailLoading: true, detailError: "" });
    try {
      const day = detail.kind === "day" ? detail.key : "";
      const selected = detail.kind === "category" ? { ...filters, categories: [Number(detail.key)] } : filters;
      const base = detail.kind === "tag" ? "/statistics/tags/" + detail.key : "/expenses";
      const result = await authenticated<DetailPage>(
        this.owner, base + query(day || start, day || end, selected)
          + "&page=" + (detailPage + 1) + "&page_size=" + PAGE_SIZE,
      );
      if (request !== this.detailRequest) return;
      const rows = result.items.map((expense) => ({
        id: expense.id, category: expense.category.name, amount: money(expense.amount_cents),
        time: expense.expense_date + " " + expense.expense_time.slice(11, 16), note: expense.note,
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
});
