import { ApiError } from "../../services/api";
import { dataSignature, getLedgerDataVersion } from "../../services/cache";
import { createTag } from "../../services/catalog";
import {
  buildCachedCalendar, emptyCalendar, loadCalendar, takeHistoryCalendarRequest,
} from "../../services/history";
import {
  deleteExpense, expenseDate, expenseTime, localTime, migrateLegacyPersonalStorage, patchExpense,
  readLedger, readRevokedDrafts, removeRevokedDraft, requestId, saveDraft, saveQueue,
  syncLedger, undoExpenseDeletion,
} from "../../services/ledger";
import type { Category, Draft, Expense, ExpensePatch, Pending, Tag } from "../../services/ledger";
import {
  fetchLedgers, getActiveLedger, getPersonalLedger, readCachedLedgers,
  setActiveLedgerId, virtualPersonalLedger,
} from "../../services/ledgers";
import type { LedgerSummary } from "../../services/ledgers";
import { cachedUser, getSession } from "../../services/session";
import type { SessionUser } from "../../services/session";

interface ConflictState {
  message: string;
  remoteSummary: string;
}

interface Editor {
  expense: Expense;
  categories: Category[];
  tags: (Tag & { selected: boolean })[];
  amount: string;
  note: string;
  time: string;
  categoryId: number;
  tagIds: number[];
  baseVersion?: number;
  creatorName: string;
  canDelete: boolean;
  conflict: ConflictState | null;
  status: string;
  error: string;
  saving: boolean;
}

const TODAY_REFRESH_TTL_MS = 20 * 1000;

interface Deletion {
  userId: number;
  ledgerId: number;
  id: number;
  day: string;
  sending: boolean;
  undo: boolean;
}

interface TouchPoint { clientX: number; clientY: number }
type RowTouch = { touches: TouchPoint[]; currentTarget: { dataset: { id: string; deletable?: number } } };
type SurfaceTouch = { touches: TouchPoint[]; changedTouches: TouchPoint[] };
const SWIPE_REVEAL = 78;

interface Entry {
  id: string;
  time: string;
  category: string;
  avatar: string;
  cents: number;
  amount: string;
  note: string;
  tagText: string;
  creatorName: string;
  canDelete: boolean;
  state: string;
  error: string;
}

interface RevokedDisplay {
  id: string;
  amount: string;
  date: string;
  categoryName: string;
  note: string;
  ledgerName: string;
  error: string;
}

function centsFromInput(value: string): number {
  if (!/^\d{1,6}(\.\d{1,2})?$/.test(value)) return 0;
  const [yuan, fraction = ""] = value.split(".");
  return Number(yuan) * 100 + Number((fraction + "00").slice(0, 2));
}

function entry(
  id: string, time: string, category: string, cents: number, note: string,
  tags: Tag[], creatorName = "", canDelete = true, state = "", error = "",
): Entry {
  const avatar = category ? Array.from(category)[0] : "支";
  return {
    id, time, category, avatar, cents, amount: (cents / 100).toFixed(2), note,
    tagText: tags.map((tag) => "#" + tag.name).join(" "),
    creatorName, canDelete, state, error,
  };
}

function decorateRevoked(items: Pending[]): RevokedDisplay[] {
  return items.map((item) => ({
    id: item.body.client_request_id,
    amount: (item.body.amount_cents / 100).toFixed(2),
    date: item.body.expense_date,
    categoryName: item.categoryName || "未命名分类",
    note: item.body.note || "",
    ledgerName: item.ledgerName || "共享账本",
    error: item.error || "你已不在该共享账本中",
  }));
}

Page({
  data: {
    user: null as SessionUser | null,
    ledgers: [virtualPersonalLedger()] as LedgerSummary[],
    activeLedger: virtualPersonalLedger() as LedgerSummary,
    date: expenseDate(new Date(), "Asia/Shanghai"),
    historyDate: "",
    calendar: emptyCalendar(),
    calendarVisible: false,
    calendarDir: "",
    amountFocused: false,
    amountPulse: false,
    time: "",
    entries: [] as Entry[],
    failed: [] as { id: string; date: string; amount: string; error: string }[],
    revokedDrafts: [] as RevokedDisplay[],
    total: "0.00",
    categories: [] as Category[],
    tags: [] as (Tag & { selected: boolean })[],
    selectedCategory: 0,
    selectedTags: [] as number[],
    quickTags: [] as Tag[],
    newTagOpen: false,
    newTagName: "",
    newTagSaving: false,
    newTagError: "",
    amount: "",
    note: "",
    draftNotice: "",
    error: "",
    syncError: "",
    pendingCount: 0,
    loading: false,
    hasSynced: false,
    editor: null as Editor | null,
    editorClosing: false,
    drawerOffset: 0,
    drawerDragging: false,
    swipeId: "",
    swipeOffset: 0,
    swipeDragging: false,
    undoVisible: false,
    mutationError: "",
  },

  noop() {},

  onLoad() {
    const known = cachedUser();
    if (known) this.showAccount(known);
  },

  onShow() {
    if (takeHistoryCalendarRequest()) this.openCalendar();
    if (!this.networkListener) {
      this.networkListener = (event: { isConnected: boolean }) => {
        if (event.isConnected) this.refresh(true);
      };
      wx.onNetworkStatusChange(this.networkListener);
    }
    const known = cachedUser();
    if (known) this.showAccount(known);
    this.refresh(false);
  },

  onHide() {
    this.flushDraftSave();
  },

  onUnload() {
    this.flushDraftSave();
    if (this.networkListener) wx.offNetworkStatusChange(this.networkListener);
    clearTimeout(this.editTimer);
    clearTimeout(this.editorExitTimer);
    clearTimeout(this.pulseTimer);
    clearTimeout(this.calendarDirTimer);
    clearTimeout(this.draftSaveTimer);
  },

  onPullDownRefresh() {
    if (this.data.calendarVisible) {
      this.showCalendarMonth(this.data.calendar.month, true).finally(() => wx.stopPullDownRefresh());
    } else {
      this.refresh(true);
    }
  },

  forceRefresh() {
    this.refresh(true);
  },

  activeTimezone(user: SessionUser) {
    return (this.data.activeLedger && this.data.activeLedger.timezone) || user.timezone || "Asia/Shanghai";
  },

  switchLedger(event: { detail: { ledger: LedgerSummary } }) {
    const target = event.detail && event.detail.ledger;
    const { user } = this.data;
    if (!target || !user || target.id === this.data.activeLedger.id) return;
    this.flushDraftSave();
    setActiveLedgerId(user.id, target.id);
    this.applyLedgerContext(user, target);
    this.refresh(true);
  },

  applyLedgerContext(user: SessionUser, ledger: LedgerSummary) {
    this.flushDraftSave();
    clearTimeout(this.editTimer);
    clearTimeout(this.editorExitTimer);
    this.editOperation = null;
    this.lastRenderSig = "";
    this.setData({
      activeLedger: ledger,
      historyDate: "",
      calendarVisible: false,
      editor: null,
      editorClosing: false,
      drawerOffset: 0,
      drawerDragging: false,
      swipeId: "",
      swipeOffset: 0,
      swipeDragging: false,
      mutationError: "",
      syncError: "",
      draftNotice: "",
    });
    this.loadDraft(user, ledger.id);
    this.renderLedger(user, ledger);
  },

  openCalendar() {
    const month = this.data.date.slice(0, 7);
    const immediate = buildCachedCalendar(this.data.activeLedger.id, month);
    this.setData({
      calendarVisible: true,
      calendarDir: "",
      calendar: immediate || { ...emptyCalendar(), month },
    });
    this.showCalendarMonth(month, false);
  },

  closeCalendar() {
    this.calendarRequest = (this.calendarRequest || 0) + 1;
    this.setData({ calendarVisible: false, calendarDir: "" });
  },

  calendarTouchStart(event: SurfaceTouch) {
    this.monthTouch = event.touches.length === 1 ? event.touches[0] : null;
  },

  calendarTouchEnd(event: SurfaceTouch) {
    const start = this.monthTouch;
    this.monthTouch = null;
    const end = event.changedTouches[0];
    if (!start || !end) return;
    const horizontal = end.clientX - start.clientX;
    if (Math.abs(horizontal) < 54 || Math.abs(horizontal) < 1.4 * Math.abs(end.clientY - start.clientY)) return;
    this.calendarSwipeAt = Date.now();
    this.changeMonth({ currentTarget: { dataset: { direction: horizontal < 0 ? 1 : -1 } } });
  },

  cancelCalendarTouch() {
    this.monthTouch = null;
  },

  async showCalendarMonth(month: string, force = false) {
    const request = (this.calendarRequest || 0) + 1;
    this.calendarRequest = request;
    const ledgerId = this.data.activeLedger.id;
    const immediate = buildCachedCalendar(ledgerId, month);
    if (immediate) this.setData({ calendar: immediate });
    try {
      const state = await loadCalendar(ledgerId, month, (calendar) => {
        if (request === this.calendarRequest) this.setData({ calendar });
      }, force);
      if (request === this.calendarRequest) this.setData({ calendar: state });
    } catch (error) {
      if (request === this.calendarRequest) {
        this.setData({
          "calendar.loading": false,
          "calendar.error": error instanceof Error ? error.message : "日历加载失败",
        });
      }
    }
  },

  changeMonth(event: { currentTarget: { dataset: { direction: number } } }) {
    const { month, currentMonth } = this.data.calendar;
    if (!month || !currentMonth) return;
    const direction = Number(event.currentTarget.dataset.direction);
    const date = new Date(month + "-01T00:00:00Z");
    date.setUTCMonth(date.getUTCMonth() + direction);
    const next = date.toISOString().slice(0, 7);
    if (next >= "0001-01" && next <= currentMonth) {
      clearTimeout(this.calendarDirTimer);
      this.setData({ calendarDir: direction > 0 ? "next" : "prev" });
      this.calendarDirTimer = setTimeout(() => this.setData({ calendarDir: "" }), 240);
      this.showCalendarMonth(next, false);
    }
  },

  pickMonth(event: { detail: { value: string } }) {
    const month = event.detail.value.slice(0, 7);
    if (month <= this.data.calendar.currentMonth) this.showCalendarMonth(month, false);
  },

  retryCalendar() {
    return this.showCalendarMonth(this.data.calendar.month, true);
  },

  openDay(event: { currentTarget: { dataset: { date: string } } }) {
    if (Date.now() - (this.calendarSwipeAt || 0) < 240) return;
    const day = event.currentTarget.dataset.date;
    const { today } = this.data.calendar;
    if (!today || day > today) return;
    this.closeCalendar();
    this.switchDay(day === today ? "" : day);
    this.refresh(false);
  },

  renderLedger(user: SessionUser, ledger = this.data.activeLedger) {
    const tz = ledger.timezone || user.timezone;
    const day = this.data.historyDate || expenseDate(new Date(), tz);
    const { snapshot, queue } = readLedger(user.id, ledger.id, this.data.historyDate);
    const catalog = snapshot || (this.data.historyDate ? readLedger(user.id, ledger.id).snapshot : undefined);
    const today = snapshot && snapshot.date === day ? snapshot.items : [];
    const accepted = new Set(today.map((item) => item.client_request_id));
    const hiddenId = this.deletion && this.deletion.userId === user.id && this.deletion.ledgerId === ledger.id
      ? this.deletion.id : 0;
    const isShared = ledger.kind === "shared";

    const entries = today.filter((item) => item.id !== hiddenId).map((item) => {
      const creatorName = isShared && item.created_by ? item.created_by.nickname : "";
      const canDelete = !isShared || ledger.role === "admin"
        || !item.created_by || item.created_by.user_id === user.id;
      return entry(
        String(item.id), localTime(item.expense_time, tz), item.category.name,
        item.amount_cents, item.note, item.tags, creatorName, canDelete,
      );
    });
    for (const item of queue) {
      const body = item.body;
      if (body.expense_date !== day || accepted.has(body.client_request_id) || item.error) continue;
      entries.push(entry(
        body.client_request_id, localTime(body.expense_time, tz),
        item.categoryName, body.amount_cents, body.note, item.tags,
        isShared ? (user.nickname || "我") : "", false, "待同步",
      ));
    }
    entries.sort((left, right) => right.time.localeCompare(left.time));

    const categories = catalog ? catalog.categories : [];
    const tags = catalog ? [...catalog.tags] : [];
    for (const tag of this.data.quickTags) {
      if (!tags.some((item) => item.id === tag.id)) tags.unshift(tag);
    }
    const selected = categories.find((category) => category.id === this.data.selectedCategory)
      || categories.find((category) => category.name === "餐饮") || categories[0];
    const total = entries.reduce((cents, item) => cents + item.cents, 0);
    const revoked = decorateRevoked(readRevokedDrafts(user.id));

    const payload = {
      date: day,
      entries,
      total: (total / 100).toFixed(2),
      categories,
      tags: tags.map((tag) => ({
        ...tag, selected: this.data.selectedTags.includes(tag.id),
      })),
      selectedCategory: selected ? selected.id : 0,
      pendingCount: queue.filter((item) => !item.error).length,
      failed: queue.filter((item) => item.error).map((item) => ({
        id: item.body.client_request_id, date: item.body.expense_date,
        amount: (item.body.amount_cents / 100).toFixed(2), error: item.error || "",
      })),
      revokedDrafts: revoked,
      hasSynced: Boolean(snapshot) || this.data.hasSynced,
    };
    const sig = dataSignature(payload);
    if (sig !== this.lastRenderSig) {
      this.lastRenderSig = sig;
      this.setData(payload);
    }
  },

  showAccount(user: SessionUser, active?: LedgerSummary, list?: LedgerSummary[]) {
    const cachedList = list && list.length ? list : readCachedLedgers(user.id);
    const targetLedger = active || getActiveLedger(user.id, user.timezone);
    const ledgers = cachedList.length ? cachedList : [targetLedger];
    const accountChanged = !this.data.user || this.data.user.id !== user.id;
    const ledgerChanged = targetLedger.id !== this.data.activeLedger.id;

    if (accountChanged) {
      this.flushDraftSave();
      clearTimeout(this.editTimer);
      this.editOperation = null;
      this.lastRenderSig = "";
      this.setData({
        user, ledgers, activeLedger: targetLedger, editor: null, mutationError: "", undoVisible: false,
      });
      this.loadDraft(user, targetLedger.id);
    } else if (ledgerChanged) {
      this.setData({ user, ledgers });
      this.applyLedgerContext(user, targetLedger);
      return;
    } else if (
      dataSignature(this.data.ledgers) !== dataSignature(ledgers)
      || dataSignature(this.data.activeLedger) !== dataSignature(targetLedger)
    ) {
      this.setData({ user, ledgers, activeLedger: targetLedger });
    }
    this.renderLedger(user, targetLedger);
  },

  loadDraft(user: SessionUser, ledgerId = this.data.activeLedger.id) {
    const { historyDate } = this.data;
    const { draft } = readLedger(user.id, ledgerId, historyDate);
    const tz = this.activeTimezone(user);
    this.setData({
      amount: draft ? draft.amount : "", note: draft ? draft.note : "",
      selectedCategory: draft ? draft.selectedCategory : 0,
      selectedTags: draft ? draft.selectedTags : [],
      quickTags: draft && draft.quickTags ? draft.quickTags : [],
      newTagOpen: false, newTagName: "", newTagError: "",
      time: historyDate ? (draft && draft.time) || localTime(new Date().toISOString(), tz) : "",
      error: "",
    });
  },

  switchDay(historyDate: string) {
    if (this.data.historyDate === historyDate) return;
    this.flushDraftSave();
    clearTimeout(this.editorExitTimer);
    this.lastRenderSig = "";
    const { user, activeLedger } = this.data;
    const tz = (activeLedger && activeLedger.timezone) || (user && user.timezone) || "Asia/Shanghai";
    const nextDate = historyDate || expenseDate(new Date(), tz);
    this.setData({
      historyDate, date: nextDate, editor: null, editorClosing: false, drawerOffset: 0, drawerDragging: false,
      swipeId: "", swipeOffset: 0, swipeDragging: false, mutationError: "", syncError: "",
    });
    clearTimeout(this.editTimer);
    this.editOperation = null;
    if (user) {
      this.loadDraft(user, activeLedger.id);
      this.renderLedger(user, activeLedger);
    }
  },

  returnToday() {
    this.switchDay("");
    this.refresh(false);
  },

  setHistoryTime(event: { detail: { value: string } }) {
    this.editDraft({ time: event.detail.value });
  },

  async refresh(force = false) {
    if (this.refreshInFlight) {
      this.refreshAgain = true;
      if (force) this.refreshForceQueued = true;
      return;
    }

    const known = cachedUser();
    if (known && !force) {
      const localLedger = getActiveLedger(known.id, known.timezone);
      const localDay = this.data.historyDate || expenseDate(new Date(), localLedger.timezone || known.timezone);
      const { snapshot, queue } = readLedger(known.id, localLedger.id, this.data.historyDate);
      const hasPending = queue.some((item) => !item.error);
      const currentVer = getLedgerDataVersion(known.id, localLedger.id);
      const syncKey = known.id + ":" + localLedger.id + ":" + localDay;
      if (
        snapshot
        && !hasPending
        && this.lastSyncKey === syncKey
        && this.lastSyncVersion === currentVer
        && Date.now() - (this.lastSyncAt || 0) < TODAY_REFRESH_TTL_MS
      ) {
        return;
      }
    }

    this.refreshInFlight = true;
    const silent = this.data.hasSynced || this.data.categories.length > 0;
    if (!silent) {
      this.setData({ loading: true, syncError: "" });
    } else if (this.data.syncError) {
      this.setData({ syncError: "" });
    }
    try {
      if (known) this.showAccount(known);
      const { user } = await getSession();
      const { items, active } = await fetchLedgers(user.id, user.timezone, force);
      const personal = items.find((item) => item.kind === "personal");
      if (personal && personal.id > 0) migrateLegacyPersonalStorage(user.id, personal.id);

      this.showAccount(user, active, items);
      const day = this.data.historyDate || expenseDate(new Date(), active.timezone || user.timezone);
      const result = await syncLedger(user.id, active, day, Boolean(this.data.historyDate));
      if (result.revoked) {
        const fallback = getPersonalLedger(user.id, user.timezone);
        this.showAccount(user, fallback, readCachedLedgers(user.id));
        wx.showToast({ title: "已不在该共享账本，未同步记录已保留草稿", icon: "none", duration: 2800 });
        this.refreshAgain = true;
        this.refreshForceQueued = true;
        return;
      }
      this.lastSyncKey = user.id + ":" + active.id + ":" + day;
      this.lastSyncAt = Date.now();
      this.lastSyncVersion = getLedgerDataVersion(user.id, active.id);
      this.renderLedger(user, active);
      if (result.more) {
        this.refreshAgain = true;
        this.refreshForceQueued = true;
      }
    } catch (error) {
      const current = cachedUser();
      if (current) this.showAccount(current);
      this.setData({ syncError: error instanceof Error ? error.message : "暂时无法同步，请重试" });
    } finally {
      if (this.data.loading || !this.data.hasSynced) {
        this.setData({ loading: false, hasSynced: true });
      }
      wx.stopPullDownRefresh();
      this.refreshInFlight = false;
      if (this.refreshAgain) {
        const nextForce = Boolean(this.refreshForceQueued);
        this.refreshAgain = false;
        this.refreshForceQueued = false;
        this.refresh(nextForce);
      }
    }
  },

  flushDraftSave() {
    clearTimeout(this.draftSaveTimer);
    this.draftSaveTimer = undefined;
    const pending = this.pendingDraftWrite as { userId: number; ledgerId: number; day: string; draft: Draft } | null;
    if (!pending) return;
    this.pendingDraftWrite = null;
    try {
      saveDraft(pending.userId, pending.ledgerId, pending.draft, pending.day);
    } catch {
      this.setData({ error: "草稿保存失败，请检查设备存储空间" });
    }
  },

  editDraft(changes: Partial<Draft>, immediate = false) {
    const { user, activeLedger, amount, note, selectedCategory, selectedTags, historyDate, time, quickTags } = this.data;
    this.setData(changes);
    if (!user) return;
    const nextDraft: Draft = { amount, note, selectedCategory, selectedTags, time, quickTags, ...changes };
    this.pendingDraftWrite = { userId: user.id, ledgerId: activeLedger.id, day: historyDate, draft: nextDraft };
    if (immediate) {
      this.flushDraftSave();
      return;
    }
    clearTimeout(this.draftSaveTimer);
    this.draftSaveTimer = setTimeout(() => this.flushDraftSave(), 300);
  },

  focusAmount() {
    this.setData({ amountFocused: true });
  },

  blurAmount() {
    this.setData({ amountFocused: false });
  },

  setAmount(event: { detail: { value: string } }) {
    this.setData({ error: "", draftNotice: "" });
    this.editDraft({ amount: event.detail.value });
  },

  chooseCategory(event: { currentTarget: { dataset: { id: number } } }) {
    this.editDraft({ selectedCategory: Number(event.currentTarget.dataset.id) });
  },

  chooseTag(event: { currentTarget: { dataset: { id: number } } }) {
    const id = Number(event.currentTarget.dataset.id);
    const previous = this.data.selectedTags;
    if (!previous.includes(id) && previous.length >= 5) {
      this.setData({ error: "每笔账单最多选 5 个标签" });
      return;
    }
    const selectedTags = previous.includes(id) ? previous.filter((tagId) => tagId !== id) : [...previous, id];
    this.setData({
      error: "",
      tags: this.data.tags.map((tag) => ({ ...tag, selected: selectedTags.includes(tag.id) })),
    });
    this.editDraft({ selectedTags });
  },

  setNote(event: { detail: { value: string } }) {
    this.editDraft({ note: event.detail.value });
  },

  toggleNewTag() {
    if (this.data.newTagSaving) return;
    this.setData({ newTagOpen: !this.data.newTagOpen, newTagName: "", newTagError: "" });
  },

  setNewTagName(event: { detail: { value: string } }) {
    this.setData({ newTagName: event.detail.value, newTagError: "" });
  },

  async addQuickTag() {
    const { user, activeLedger, historyDate, newTagName, newTagSaving } = this.data;
    if (!user || newTagSaving) return;
    const name = newTagName.trim();
    if (!name || Array.from(name).length > 12) {
      this.setData({ newTagError: "请输入 1 至 12 个字符" });
      return;
    }
    this.setData({ newTagSaving: true, newTagError: "" });
    const ledgerId = activeLedger.id;
    const sameDraft = () => this.data.user && this.data.user.id === user.id
      && this.data.activeLedger.id === ledgerId && this.data.historyDate === historyDate;
    try {
      const tag = await createTag(user.id, ledgerId, name);
      if (!sameDraft()) return;
      const { selectedTags, quickTags } = this.data;
      const tags = [{ id: tag.id, name: tag.name }, ...quickTags.filter((item) => item.id !== tag.id)];
      const added = selectedTags.includes(tag.id) || selectedTags.length >= 5
        ? selectedTags : [...selectedTags, tag.id];
      this.editDraft({ quickTags: tags, selectedTags: added });
      this.renderLedger(user);
      this.setData({ newTagOpen: false, newTagName: "" });
      wx.showToast({
        title: added.includes(tag.id) ? "已选中标签" : "标签已保存，已选满 5 个", icon: "none",
      });
    } catch (error) {
      if (sameDraft()) {
        this.setData({ newTagError: error instanceof Error ? error.message : "标签保存失败，请重试" });
      }
    } finally {
      this.setData({ newTagSaving: false });
    }
  },

  addExpense() {
    const {
      user, activeLedger, selectedCategory, selectedTags, amount, note, categories, tags, historyDate, time,
    } = this.data;
    const cents = centsFromInput(amount.trim());
    if (!cents) {
      this.setData({ error: "请输入 0.01 至 999999.99 元，最多两位小数" });
      return;
    }
    const category = categories.find((item) => item.id === selectedCategory);
    if (!user || !category) {
      this.setData({ error: "请先同步支出分类" });
      return;
    }

    const tz = activeLedger.timezone || user.timezone;
    const moment = new Date();
    const day = historyDate || expenseDate(moment, tz);
    let timestamp: string;
    try {
      timestamp = historyDate ? expenseTime(day, time, tz) : moment.toISOString();
    } catch (error) {
      this.setData({ error: error instanceof Error ? error.message : "请选择有效时间" });
      return;
    }
    const selected = tags.filter((tag) => selectedTags.includes(tag.id));
    const record: Pending = {
      body: {
        client_request_id: requestId(), amount_cents: cents, category_id: category.id,
        tag_ids: selected.map((tag) => tag.id), expense_date: day,
        expense_time: timestamp, note: note.trim(),
      },
      categoryName: category.name, tags: selected,
      ledgerId: activeLedger.id, ledgerName: activeLedger.name,
    };
    try {
      const { queue } = readLedger(user.id, activeLedger.id);
      saveQueue(user.id, activeLedger.id, [...queue, record]);
    } catch {
      this.setData({ error: "保存失败，请重试" });
      return;
    }
    this.setData({ error: "", draftNotice: "", amountPulse: true });
    clearTimeout(this.pulseTimer);
    this.pulseTimer = setTimeout(() => this.setData({ amountPulse: false }), 360);
    this.editDraft({ amount: "", note: "", selectedTags: [], quickTags: [] }, true);
    this.renderLedger(user, activeLedger);
    this.refresh(true);
  },

  openEditor(event: { currentTarget: { dataset: { id: string } } }) {
    const { user, activeLedger, editor } = this.data;
    if (!user || editor || this.deletion || Date.now() < (this.rowTapBlockedUntil || 0)) return;
    this.resetRowSwipe();
    const { snapshot } = readLedger(user.id, activeLedger.id, this.data.historyDate);
    if (!snapshot) return;
    const expense = snapshot.items.find(
      (item) => item.id === Number(event.currentTarget.dataset.id),
    );
    if (!expense) return;

    const tz = activeLedger.timezone || user.timezone;
    const isShared = activeLedger.kind === "shared";
    const canDelete = !isShared || activeLedger.role === "admin"
      || !expense.created_by || expense.created_by.user_id === user.id;

    const tags = [...expense.tags];
    for (const tag of snapshot.tags) {
      if (!tags.some((item) => item.id === tag.id)) tags.push(tag);
    }
    const categories = [...snapshot.categories];
    if (!categories.some((category) => category.id === expense.category.id)) {
      categories.unshift(expense.category);
    }
    this.setData({
      drawerOffset: 0,
      editorClosing: false,
      editor: {
        expense, categories,
        tags: tags.map((tag) => ({ ...tag, selected: expense.tags.some((item) => item.id === tag.id) })),
        amount: (expense.amount_cents / 100).toFixed(2),
        note: expense.note,
        time: localTime(expense.expense_time, tz),
        categoryId: expense.category.id,
        tagIds: expense.tags.map((tag) => tag.id),
        baseVersion: expense.version,
        creatorName: isShared && expense.created_by ? expense.created_by.nickname : "",
        canDelete,
        conflict: null,
        status: "", error: "", saving: false,
      },
    });
    this.editOperation = null;
  },

  rowTouchStart(event: RowTouch) {
    if (event.touches.length !== 1 || this.deletion) return;
    if (event.currentTarget.dataset.deletable === 0) return;
    const id = String(event.currentTarget.dataset.id);
    if (!/^\d+$/.test(id)) return;
    const offset = this.data.swipeId === id ? this.data.swipeOffset : 0;
    if (this.data.swipeId && this.data.swipeId !== id) this.resetRowSwipe();
    this.rowTouch = { id, start: event.touches[0], offset, axis: "" };
  },

  rowTouchMove(event: RowTouch) {
    const track = this.rowTouch;
    if (!track || event.touches.length !== 1) return;
    const point = event.touches[0];
    const x = point.clientX - track.start.clientX;
    const y = point.clientY - track.start.clientY;
    if (!track.axis && Math.max(Math.abs(x), Math.abs(y)) >= 9) {
      if (Math.abs(x) >= 1.35 * Math.abs(y)) track.axis = "horizontal";
      else if (Math.abs(y) >= Math.abs(x)) track.axis = "vertical";
    }
    if (track.axis !== "horizontal") return;
    const offset = Math.max(-SWIPE_REVEAL, Math.min(0, Math.round(track.offset + x)));
    if (this.data.swipeId !== track.id || this.data.swipeOffset !== offset || !this.data.swipeDragging) {
      this.setData({ swipeId: track.id, swipeOffset: offset, swipeDragging: true });
    }
  },

  rowTouchEnd() {
    const track = this.rowTouch;
    this.rowTouch = null;
    if (!track || track.axis !== "horizontal") return;
    this.rowTapBlockedUntil = Date.now() + 240;
    const open = this.data.swipeOffset <= -SWIPE_REVEAL / 2;
    this.setData({ swipeOffset: open ? -SWIPE_REVEAL : 0, swipeDragging: false });
  },

  cancelRowTouch() {
    const track = this.rowTouch;
    this.rowTouch = null;
    if (track && track.axis === "horizontal") {
      this.setData({ swipeOffset: track.offset, swipeDragging: false });
    }
  },

  resetRowSwipe() {
    this.rowTouch = null;
    if (this.data.swipeOffset || this.data.swipeDragging) {
      this.setData({ swipeOffset: 0, swipeDragging: false });
    }
  },

  deleteSwiped(event: { currentTarget: { dataset: { id: string } } }) {
    const id = String(event.currentTarget.dataset.id);
    if (this.data.swipeId === id && this.data.swipeOffset === -SWIPE_REVEAL && !this.data.swipeDragging) {
      this.beginDelete(Number(id));
    }
  },

  drawerTouchStart(event: SurfaceTouch) {
    if (!this.data.editor || this.data.editor.saving || this.data.editorClosing) return;
    this.drawerTouch = event.touches.length === 1 ? event.touches[0] : null;
  },

  drawerTouchMove(event: SurfaceTouch) {
    if (!this.drawerTouch || event.touches.length !== 1) return;
    const distance = Math.round(event.touches[0].clientY - this.drawerTouch.clientY);
    if (distance > 5 || this.data.drawerDragging) {
      this.setData({ drawerOffset: Math.max(0, distance), drawerDragging: true });
    }
  },

  drawerTouchEnd() {
    if (this.data.drawerOffset < 56) {
      this.cancelDrawerTouch();
      return;
    }
    this.drawerTouch = null;
    this.setData({ drawerDragging: false });
    this.closeEditor();
  },

  cancelDrawerTouch() {
    this.drawerTouch = null;
    if (this.data.drawerDragging) this.setData({ drawerOffset: 0, drawerDragging: false });
  },

  dismissEditor() {
    if (this.data.editorClosing) return;
    this.setData({ editorClosing: true });
    this.editorExitTimer = setTimeout(() => {
      this.setData({ editor: null, editorClosing: false, drawerOffset: 0 });
    }, 170);
  },

  setEditorAmount(event: { detail: { value: string } }) {
    this.setData({ "editor.amount": event.detail.value });
  },

  setEditorNote(event: { detail: { value: string } }) {
    this.setData({ "editor.note": event.detail.value });
  },

  setEditorTime(event: { detail: { value: string } }) {
    this.setData({ "editor.time": event.detail.value });
    this.scheduleSave();
  },

  setEditorCategory(event: { currentTarget: { dataset: { id: number } } }) {
    if (!this.data.editor || this.data.editor.saving) return;
    this.setData({ "editor.categoryId": Number(event.currentTarget.dataset.id) });
    this.scheduleSave();
  },

  toggleEditorTag(event: { currentTarget: { dataset: { id: number } } }) {
    const { editor } = this.data;
    if (!editor || editor.saving) return;
    const id = Number(event.currentTarget.dataset.id);
    const selected = editor.tagIds.includes(id);
    if (!selected && editor.tagIds.length >= 5) {
      this.setData({ "editor.error": "每笔账单最多选 5 个标签" });
      return;
    }
    const tagIds = selected ? editor.tagIds.filter((tagId) => tagId !== id) : [...editor.tagIds, id];
    this.setData({
      "editor.tagIds": tagIds,
      "editor.tags": editor.tags.map((tag) => ({ ...tag, selected: tagIds.includes(tag.id) })),
    });
    this.scheduleSave();
  },

  scheduleSave() {
    clearTimeout(this.editTimer);
    if (this.data.editor && this.data.editor.conflict) return;
    this.editTimer = setTimeout(() => this.saveEditor(), 300);
  },

  async saveEditor(close = false) {
    clearTimeout(this.editTimer);
    const { user, activeLedger, editor } = this.data;
    if (!user || !editor || editor.saving || this.data.editorClosing) return;
    const cents = centsFromInput(editor.amount.trim());
    if (!cents) {
      this.setData({ drawerOffset: 0, "editor.error": "请输入 0.01 至 999999.99 元，最多两位小数" });
      return;
    }

    const tz = activeLedger.timezone || user.timezone;
    const original = editor.expense;
    const changes: ExpensePatch = { ...(this.editOperation && this.editOperation.changes) };
    if (cents !== original.amount_cents || "amount_cents" in changes) changes.amount_cents = cents;
    if (editor.note.trim() !== original.note || "note" in changes) changes.note = editor.note.trim();
    if (editor.categoryId !== original.category.id || "category_id" in changes) {
      changes.category_id = editor.categoryId;
    }
    const originalTags = original.tags.map((tag) => tag.id);
    if (editor.tagIds.length !== originalTags.length
      || editor.tagIds.some((id) => !originalTags.includes(id)) || "tag_ids" in changes) {
      changes.tag_ids = editor.tagIds;
    }
    if (editor.time !== localTime(original.expense_time, tz) || "expense_time" in changes) {
      try {
        changes.expense_time = expenseTime(original.expense_date, editor.time, tz);
      } catch (error) {
        this.setData({ drawerOffset: 0, "editor.error": error instanceof Error ? error.message : "请选择有效时间" });
        return;
      }
    }

    if (!Object.keys(changes).length) {
      if (close) this.dismissEditor();
      else this.setData({ "editor.error": "" });
      return;
    }

    if (activeLedger.kind === "shared" && typeof editor.baseVersion === "number") {
      changes.expected_version = editor.baseVersion;
    }

    const previous = this.editOperation;
    const id = previous && JSON.stringify(previous.changes) === JSON.stringify(changes)
      ? previous.id : requestId();
    this.editOperation = { id, changes };
    this.setData({ drawerOffset: 0, "editor.saving": true, "editor.error": "", "editor.status": "保存中…" });
    try {
      const expense = await patchExpense(user.id, activeLedger.id, original.id, changes, id);
      if (!this.data.user || this.data.user.id !== user.id || !this.editOperation || this.editOperation.id !== id) return;
      this.editOperation = null;
      this.setData({
        "editor.expense": expense,
        "editor.baseVersion": expense.version,
        "editor.conflict": null,
        "editor.saving": false,
        "editor.status": "已自动保存",
      });
      if (close) this.dismissEditor();
      this.renderLedger(user, activeLedger);
    } catch (error) {
      if (!this.data.user || this.data.user.id !== user.id || !this.editOperation || this.editOperation.id !== id) return;
      if (error instanceof ApiError && error.statusCode === 409 && error.code === 40901) {
        this.editOperation = null;
        this.setData({
          "editor.saving": false,
          "editor.status": "",
          "editor.error": "",
          "editor.conflict": {
            message: error.message || "该账单刚被其他成员更新。你可以刷新最新版本并保留当前输入，确认后再保存。",
            remoteSummary: "",
          },
        });
        return;
      }
      this.setData({
        "editor.saving": false,
        "editor.status": "",
        "editor.error": error instanceof Error ? error.message : "保存失败，请重试",
      });
    }
  },

  async refreshConflictKeepDraft() {
    const { user, activeLedger, editor } = this.data;
    if (!user || !editor || editor.saving) return;
    this.setData({ "editor.saving": true, "editor.status": "正在拉取最新版本…" });
    try {
      const targetDay = editor.expense.expense_date;
      await syncLedger(user.id, activeLedger, targetDay, Boolean(this.data.historyDate));
      const { snapshot } = readLedger(user.id, activeLedger.id, this.data.historyDate);
      const latest = snapshot && snapshot.items.find((item) => item.id === editor.expense.id);
      if (!latest) {
        this.setData({
          "editor.saving": false,
          "editor.status": "",
          "editor.conflict": {
            message: "该账单已被其他成员删除，请关闭编辑面板或放弃修改。",
            remoteSummary: "",
          },
        });
        this.renderLedger(user, activeLedger);
        return;
      }
      const remoteSummary = "¥" + (latest.amount_cents / 100).toFixed(2)
        + " · " + latest.category.name + (latest.note ? " · " + latest.note : "");
      this.editOperation = null;
      this.setData({
        "editor.expense": latest,
        "editor.baseVersion": latest.version,
        "editor.saving": false,
        "editor.status": "已同步至最新基准版本，输入已保留",
        "editor.conflict": {
          message: "已同步最新版本，你的输入已完整保留。确认无误后点击右上角「基于最新版保存」。",
          remoteSummary,
        },
      });
      this.renderLedger(user, activeLedger);
    } catch (error) {
      this.setData({
        "editor.saving": false,
        "editor.status": "",
        "editor.error": error instanceof Error ? error.message : "刷新失败，请重试",
      });
    }
  },

  retryEditor() {
    this.saveEditor();
  },

  closeEditor() {
    this.saveEditor(true);
  },

  discardEditor() {
    if (!this.data.editor || this.data.editor.saving) return;
    clearTimeout(this.editTimer);
    this.editOperation = null;
    this.dismissEditor();
    this.refresh();
  },

  startDelete() {
    const { editor } = this.data;
    if (editor && editor.canDelete && !editor.saving && !this.data.editorClosing) {
      this.beginDelete(editor.expense.id);
    }
  },

  beginDelete(id: number) {
    const { user, activeLedger } = this.data;
    if (!user || !Number.isSafeInteger(id) || this.deletion) return;
    clearTimeout(this.editTimer);
    this.editOperation = null;
    const deletion: Deletion = {
      userId: user.id, ledgerId: activeLedger.id, id, day: this.data.date, sending: false, undo: false,
    };
    this.deletion = deletion;
    if (this.data.editor) this.dismissEditor();
    this.setData({ swipeId: "", swipeOffset: 0, swipeDragging: false, undoVisible: true, mutationError: "" });
    this.renderLedger(user, activeLedger);
    this.deleteTimer = setTimeout(() => this.finishDelete(deletion), 3000);
  },

  undoDelete() {
    const deletion = this.deletion;
    if (!deletion || deletion.undo) return;
    if (deletion.sending) {
      deletion.undo = true;
      this.setData({ undoVisible: false });
      return;
    }
    clearTimeout(this.deleteTimer);
    this.deletion = null;
    this.setData({ undoVisible: false });
    if (this.data.user) this.renderLedger(this.data.user);
  },

  async finishDelete(deletion: Deletion) {
    if (this.deletion !== deletion) return;
    deletion.sending = true;
    try {
      await deleteExpense(deletion.userId, deletion.ledgerId, deletion.id, deletion.day);
      if (deletion.undo) await undoExpenseDeletion(deletion.userId, deletion.ledgerId, deletion.id);
    } catch (error) {
      if (this.data.user && this.data.user.id === deletion.userId) {
        this.setData({ mutationError: error instanceof Error ? error.message : "操作失败，请重试" });
      }
    } finally {
      this.deletion = null;
      this.setData({ undoVisible: false });
      if (this.data.user && this.data.user.id === deletion.userId) {
        this.renderLedger(this.data.user);
        this.refresh(true);
      }
    }
  },

  restoreDraft(event: { currentTarget: { dataset: { id: string } } }) {
    const { user, activeLedger, amount, note } = this.data;
    if (!user) return;
    if (amount || note) {
      this.setData({ error: "请先处理当前草稿，再恢复待修正账单" });
      return;
    }
    const { queue } = readLedger(user.id, activeLedger.id);
    const record = queue.find((item) => item.body.client_request_id === event.currentTarget.dataset.id);
    if (!record || !record.error) return;
    const tz = activeLedger.timezone || user.timezone;
    const isToday = record.body.expense_date === expenseDate(new Date(), tz);
    const historyDate = isToday ? "" : record.body.expense_date;
    const existing = readLedger(user.id, activeLedger.id, historyDate).draft;
    if (existing && (existing.amount || existing.note)) {
      this.setData({ error: "该日期已有草稿，请先处理后再恢复待修正账单" });
      return;
    }
    const draft = {
      amount: (record.body.amount_cents / 100).toFixed(2), note: record.body.note,
      selectedCategory: record.body.category_id, selectedTags: record.body.tag_ids,
      quickTags: record.tags,
      time: historyDate ? localTime(record.body.expense_time, tz) : "",
    };
    try {
      saveDraft(user.id, activeLedger.id, draft, historyDate);
      saveQueue(user.id, activeLedger.id, queue.filter((item) => item !== record));
      this.switchDay(historyDate);
      this.setData({ ...draft, error: "" });
      this.renderLedger(user, activeLedger);
      this.refresh(true);
    } catch {
      this.setData({ error: "恢复草稿失败，请重试" });
    }
  },

  transferRevokedToPersonal(event: { currentTarget: { dataset: { id: string } } }) {
    const { user } = this.data;
    if (!user) return;
    const targetId = String(event.currentTarget.dataset.id);
    const record = readRevokedDrafts(user.id).find((item) => item.body.client_request_id === targetId);
    if (!record) return;

    const personal = getPersonalLedger(user.id, user.timezone);
    const tz = personal.timezone || user.timezone;
    const isToday = record.body.expense_date === expenseDate(new Date(), tz);
    const historyDate = isToday ? "" : record.body.expense_date;

    // Match category by name inside personal ledger snapshot if available
    const personalSnap = readLedger(user.id, personal.id).snapshot;
    const matchedCat = personalSnap && personalSnap.categories.find((c) => c.name === record.categoryName);
    const fallbackCat = personalSnap && (personalSnap.categories.find((c) => c.name === "餐饮") || personalSnap.categories[0]);
    const selectedCategory = matchedCat ? matchedCat.id : (fallbackCat ? fallbackCat.id : 0);

    const draft: Draft = {
      amount: (record.body.amount_cents / 100).toFixed(2),
      note: record.body.note || "",
      selectedCategory,
      selectedTags: [],
      quickTags: [],
      time: historyDate ? localTime(record.body.expense_time, tz) : "",
    };

    try {
      setActiveLedgerId(user.id, personal.id);
      saveDraft(user.id, personal.id, draft, historyDate);
      removeRevokedDraft(user.id, targetId);
      this.applyLedgerContext(user, personal);
      if (historyDate) this.switchDay(historyDate);
      this.setData({
        ...draft,
        draftNotice: "已将原「" + (record.ledgerName || "共享账本") + "」草稿转入个人账本，确认分类后点击下方按钮即可记账",
        error: "",
      });
      this.renderLedger(user, personal);
      this.refresh(true);
    } catch {
      wx.showToast({ title: "转存草稿失败，请重试", icon: "none" });
    }
  },

  discardRevokedDraft(event: { currentTarget: { dataset: { id: string } } }) {
    const { user } = this.data;
    if (!user) return;
    const targetId = String(event.currentTarget.dataset.id);
    wx.showModal({
      title: "丢弃草稿",
      content: "确定丢弃这条退组保留草稿吗？丢弃后将无法找回。",
      confirmColor: "#EA4335",
      success: (res) => {
        if (!res.confirm) return;
        removeRevokedDraft(user.id, targetId);
        this.renderLedger(user);
      },
    });
  },
});
