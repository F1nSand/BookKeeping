import { cachedUser, getSession } from "../../services/session";
import { createTag } from "../../services/catalog";
import type { SessionUser } from "../../services/session";
import {
  deleteExpense, expenseDate, expenseTime, patchExpense, readLedger, requestId,
  saveDraft, saveQueue, syncLedger, undoExpenseDeletion,
} from "../../services/ledger";
import type { Category, Draft, Expense, ExpensePatch, Pending, Tag } from "../../services/ledger";
import { emptyCalendar, loadCalendar, takeHistoryCalendarRequest } from "../../services/history";

interface Editor {
  expense: Expense;
  categories: Category[];
  tags: (Tag & { selected: boolean })[];
  amount: string;
  note: string;
  time: string;
  categoryId: number;
  tagIds: number[];
  status: string;
  error: string;
  saving: boolean;
}

interface Deletion {
  userId: number;
  id: number;
  sending: boolean;
  undo: boolean;
}

interface TouchPoint { clientX: number; clientY: number }
type RowTouch = { touches: TouchPoint[]; currentTarget: { dataset: { id: string } } };
type SurfaceTouch = { touches: TouchPoint[]; changedTouches: TouchPoint[] };
const SWIPE_REVEAL = 78;

interface Entry {
  id: string;
  time: string;
  category: string;
  cents: number;
  amount: string;
  note: string;
  tagText: string;
  state: string;
  error: string;
}

let refreshInFlight = false;
let refreshAgain = false;

function centsFromInput(value: string): number {
  if (!/^\d{1,6}(\.\d{1,2})?$/.test(value)) return 0;
  const [yuan, fraction = ""] = value.split(".");
  return Number(yuan) * 100 + Number((fraction + "00").slice(0, 2));
}

function entry(id: string, time: string, category: string, cents: number, note: string,
  tags: Tag[], state = "", error = ""): Entry {
  return {
    id, time, category, cents, amount: (cents / 100).toFixed(2), note,
    tagText: tags.map((tag) => "#" + tag.name).join(" "), state, error,
  };
}

function localTime(moment: string, timezone: string) {
  if (timezone === "Asia/Shanghai") {
    return new Date(Date.parse(moment) + 8 * 60 * 60 * 1000).toISOString().slice(11, 16);
  }
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: timezone, hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(new Date(moment));
}

Page({
  data: {
    user: null as SessionUser | null,
    date: "",
    historyDate: "",
    calendar: emptyCalendar(),
    calendarVisible: false,
    time: "",
    entries: [] as Entry[],
    failed: [] as { id: string; date: string; amount: string; error: string }[],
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
    error: "",
    syncError: "",
    pendingCount: 0,
    loading: true,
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

  onShow() {
    if (takeHistoryCalendarRequest()) this.openCalendar();
    if (!this.networkListener) {
      this.networkListener = (event: { isConnected: boolean }) => {
        if (event.isConnected) this.refresh();
      };
      wx.onNetworkStatusChange(this.networkListener);
    }
    this.refresh();
  },

  onUnload() {
    if (this.networkListener) wx.offNetworkStatusChange(this.networkListener);
    clearTimeout(this.editTimer);
    clearTimeout(this.editorExitTimer);
  },

  onPullDownRefresh() {
    if (this.data.calendarVisible) {
      this.retryCalendar().finally(() => wx.stopPullDownRefresh());
    } else {
      this.refresh();
    }
  },

  openCalendar() {
    this.setData({ calendarVisible: true });
    this.showCalendarMonth(this.data.date.slice(0, 7));
  },

  closeCalendar() {
    this.calendarRequest += 1;
    this.setData({ calendarVisible: false });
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

  async showCalendarMonth(month: string) {
    const request = (this.calendarRequest || 0) + 1;
    this.calendarRequest = request;
    this.setData({ calendar: { ...emptyCalendar(), month } });
    try {
      const state = await loadCalendar(month, (calendar) => {
        if (request === this.calendarRequest) this.setData({ calendar });
      });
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
    const date = new Date(month + "-01T00:00:00Z");
    date.setUTCMonth(date.getUTCMonth() + Number(event.currentTarget.dataset.direction));
    const next = date.toISOString().slice(0, 7);
    if (next >= "0001-01" && next <= currentMonth) this.showCalendarMonth(next);
  },

  pickMonth(event: { detail: { value: string } }) {
    const month = event.detail.value.slice(0, 7);
    if (month <= this.data.calendar.currentMonth) this.showCalendarMonth(month);
  },

  retryCalendar() {
    return this.showCalendarMonth(this.data.calendar.month);
  },

  openDay(event: { currentTarget: { dataset: { date: string } } }) {
    if (Date.now() - (this.calendarSwipeAt || 0) < 240) return;
    const day = event.currentTarget.dataset.date;
    const { today } = this.data.calendar;
    if (!today || day > today) return;
    this.closeCalendar();
    this.switchDay(day === today ? "" : day);
    this.refresh();
  },

  renderLedger(user: SessionUser) {
    const day = this.data.historyDate || expenseDate(new Date(), user.timezone);
    const { snapshot, queue } = readLedger(user.id, this.data.historyDate);
    const catalog = snapshot || (this.data.historyDate ? readLedger(user.id).snapshot : undefined);
    const today = snapshot && snapshot.date === day ? snapshot.items : [];
    const accepted = new Set(today.map((item) => item.client_request_id));
    const hiddenId = this.deletion && this.deletion.userId === user.id ? this.deletion.id : 0;
    const entries = today.filter((item) => item.id !== hiddenId).map((item) => entry(
      String(item.id), localTime(item.expense_time, user.timezone), item.category.name,
      item.amount_cents, item.note, item.tags,
    ));
    for (const item of queue) {
      const body = item.body;
      if (body.expense_date !== day || accepted.has(body.client_request_id) || item.error) continue;
      entries.push(entry(body.client_request_id, localTime(body.expense_time, user.timezone),
        item.categoryName, body.amount_cents, body.note, item.tags, "待同步"));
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
    this.setData({
      date: day, entries, total: (total / 100).toFixed(2), categories,
      tags: tags.map((tag) => ({
        ...tag, selected: this.data.selectedTags.includes(tag.id),
      })),
      selectedCategory: selected ? selected.id : 0,
      pendingCount: queue.filter((item) => !item.error).length,
      failed: queue.filter((item) => item.error).map((item) => ({
        id: item.body.client_request_id, date: item.body.expense_date,
        amount: (item.body.amount_cents / 100).toFixed(2), error: item.error || "",
      })),
    });
  },

  showAccount(user: SessionUser) {
    if (!this.data.user || this.data.user.id !== user.id) {
      clearTimeout(this.editTimer);
      this.editOperation = null;
      this.setData({
        user, editor: null, mutationError: "", undoVisible: false,
      });
      this.loadDraft(user);
    } else if (this.data.user.timezone !== user.timezone) {
      this.setData({ user });
    }
    this.renderLedger(user);
  },

  loadDraft(user: SessionUser) {
    const { historyDate } = this.data;
    const { draft } = readLedger(user.id, historyDate);
    this.setData({
      amount: draft ? draft.amount : "", note: draft ? draft.note : "",
      selectedCategory: draft ? draft.selectedCategory : 0,
      selectedTags: draft ? draft.selectedTags : [],
      quickTags: draft && draft.quickTags ? draft.quickTags : [],
      newTagOpen: false, newTagName: "", newTagError: "",
      time: historyDate ? (draft && draft.time) || localTime(new Date().toISOString(), user.timezone) : "",
      error: "",
    });
  },

  switchDay(historyDate: string) {
    if (this.data.historyDate === historyDate) return;
    clearTimeout(this.editorExitTimer);
    this.setData({
      historyDate, editor: null, editorClosing: false, drawerOffset: 0, drawerDragging: false,
      swipeId: "", swipeOffset: 0, swipeDragging: false, mutationError: "", syncError: "",
    });
    clearTimeout(this.editTimer);
    this.editOperation = null;
    const { user } = this.data;
    if (user) {
      this.loadDraft(user);
      this.renderLedger(user);
    }
  },

  returnToday() {
    this.switchDay("");
    this.refresh();
  },

  setHistoryTime(event: { detail: { value: string } }) {
    this.editDraft({ time: event.detail.value });
  },

  async refresh() {
    if (refreshInFlight) {
      refreshAgain = true;
      return;
    }
    refreshInFlight = true;
    this.setData({ loading: true, syncError: "" });
    try {
      const known = cachedUser();
      if (known) this.showAccount(known);
      const { user } = await getSession();
      this.showAccount(user);
      const result = await syncLedger(user.id, this.data.date, Boolean(this.data.historyDate));
      this.renderLedger(user);
      if (result.more) refreshAgain = true;
    } catch (error) {
      const current = cachedUser();
      if (current) this.showAccount(current);
      this.setData({ syncError: error instanceof Error ? error.message : "暂时无法同步，请重试" });
    } finally {
      this.setData({ loading: false });
      wx.stopPullDownRefresh();
      refreshInFlight = false;
      if (refreshAgain) {
        refreshAgain = false;
        this.refresh();
      }
    }
  },

  editDraft(changes: Partial<Draft>) {
    const { user, amount, note, selectedCategory, selectedTags, historyDate, time, quickTags } = this.data;
    this.setData(changes);
    if (!user) return;
    try {
      saveDraft(user.id, { amount, note, selectedCategory, selectedTags, time, quickTags, ...changes }, historyDate);
    } catch {
      this.setData({ error: "草稿保存失败，请检查设备存储空间" });
    }
  },

  setAmount(event: { detail: { value: string } }) {
    this.setData({ error: "" });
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
    const { user, historyDate, newTagName, newTagSaving } = this.data;
    if (!user || newTagSaving) return;
    const name = newTagName.trim();
    if (!name || Array.from(name).length > 12) {
      this.setData({ newTagError: "请输入 1 至 12 个字符" });
      return;
    }
    this.setData({ newTagSaving: true, newTagError: "" });
    const sameDraft = () => this.data.user && this.data.user.id === user.id && this.data.historyDate === historyDate;
    try {
      const tag = await createTag(user.id, name);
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
    const { user, selectedCategory, selectedTags, amount, note, categories, tags, historyDate, time } = this.data;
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

    const moment = new Date();
    const day = historyDate || expenseDate(moment, user.timezone);
    let timestamp: string;
    try {
      timestamp = historyDate ? expenseTime(day, time, user.timezone) : moment.toISOString();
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
    };
    try {
      const { queue } = readLedger(user.id);
      saveQueue(user.id, [...queue, record]);
    } catch {
      this.setData({ error: "保存失败，请重试" });
      return;
    }
    this.setData({ error: "" });
    this.editDraft({ amount: "", note: "", selectedTags: [], quickTags: [] });
    this.renderLedger(user);
    this.refresh();
  },

  openEditor(event: { currentTarget: { dataset: { id: string } } }) {
    const { user, editor } = this.data;
    if (!user || editor || this.deletion || Date.now() < (this.rowTapBlockedUntil || 0)) return;
    this.resetRowSwipe();
    const { snapshot } = readLedger(user.id, this.data.historyDate);
    if (!snapshot) return;
    const expense = snapshot.items.find(
      (item) => item.id === Number(event.currentTarget.dataset.id),
    );
    if (!expense) return;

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
        time: localTime(expense.expense_time, user.timezone),
        categoryId: expense.category.id,
        tagIds: expense.tags.map((tag) => tag.id),
        status: "", error: "", saving: false,
      },
    });
    this.editOperation = null;
  },

  rowTouchStart(event: RowTouch) {
    if (event.touches.length !== 1 || this.deletion) return;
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
    }, 160);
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
    this.editTimer = setTimeout(() => this.saveEditor(), 300);
  },

  async saveEditor(close = false) {
    clearTimeout(this.editTimer);
    const { user, editor } = this.data;
    if (!user || !editor || editor.saving || this.data.editorClosing) return;
    const cents = centsFromInput(editor.amount.trim());
    if (!cents) {
      this.setData({ drawerOffset: 0, "editor.error": "请输入 0.01 至 999999.99 元，最多两位小数" });
      return;
    }

    const original = editor.expense;
    // Carry prior fields forward if a response was lost after the server applied them.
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
    if (editor.time !== localTime(original.expense_time, user.timezone) || "expense_time" in changes) {
      try {
        changes.expense_time = expenseTime(original.expense_date, editor.time, user.timezone);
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

    const previous = this.editOperation;
    const id = previous && JSON.stringify(previous.changes) === JSON.stringify(changes)
      ? previous.id : requestId();
    this.editOperation = { id, changes };
    this.setData({ drawerOffset: 0, "editor.saving": true, "editor.error": "", "editor.status": "保存中…" });
    try {
      const expense = await patchExpense(user.id, original.id, changes, id);
      if (!this.data.user || this.data.user.id !== user.id || !this.editOperation || this.editOperation.id !== id) return;
      this.editOperation = null;
      this.setData({
        "editor.expense": expense, "editor.saving": false, "editor.status": "已自动保存",
      });
      if (close) this.dismissEditor();
      this.renderLedger(user);
    } catch (error) {
      if (!this.data.user || this.data.user.id !== user.id || !this.editOperation || this.editOperation.id !== id) return;
      this.setData({
        "editor.saving": false,
        "editor.status": "",
        "editor.error": error instanceof Error ? error.message : "保存失败，请重试",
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
    if (editor && !editor.saving && !this.data.editorClosing) this.beginDelete(editor.expense.id);
  },

  beginDelete(id: number) {
    const { user } = this.data;
    if (!user || !Number.isSafeInteger(id) || this.deletion) return;
    clearTimeout(this.editTimer);
    this.editOperation = null;
    const deletion: Deletion = { userId: user.id, id, sending: false, undo: false };
    this.deletion = deletion;
    if (this.data.editor) this.dismissEditor();
    this.setData({ swipeId: "", swipeOffset: 0, swipeDragging: false, undoVisible: true, mutationError: "" });
    this.renderLedger(user);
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
      await deleteExpense(deletion.userId, deletion.id);
      if (deletion.undo) await undoExpenseDeletion(deletion.userId, deletion.id);
    } catch (error) {
      if (this.data.user && this.data.user.id === deletion.userId) {
        this.setData({ mutationError: error instanceof Error ? error.message : "操作失败，请重试" });
      }
    } finally {
      this.deletion = null;
      this.setData({ undoVisible: false });
      if (this.data.user && this.data.user.id === deletion.userId) {
        this.renderLedger(this.data.user);
        this.refresh();
      }
    }
  },

  restoreDraft(event: { currentTarget: { dataset: { id: string } } }) {
    const { user, amount, note } = this.data;
    if (!user) return;
    if (amount || note) {
      this.setData({ error: "请先处理当前草稿，再恢复待修正账单" });
      return;
    }
    const { queue } = readLedger(user.id);
    const record = queue.find((item) => item.body.client_request_id === event.currentTarget.dataset.id);
    if (!record || !record.error) return;
    const isToday = record.body.expense_date === expenseDate(new Date(), user.timezone);
    const historyDate = isToday ? "" : record.body.expense_date;
    const existing = readLedger(user.id, historyDate).draft;
    if (existing && (existing.amount || existing.note)) {
      this.setData({ error: "该日期已有草稿，请先处理后再恢复待修正账单" });
      return;
    }
    const draft = {
      amount: (record.body.amount_cents / 100).toFixed(2), note: record.body.note,
      selectedCategory: record.body.category_id, selectedTags: record.body.tag_ids,
      quickTags: record.tags,
      time: historyDate ? localTime(record.body.expense_time, user.timezone) : "",
    };
    try {
      saveDraft(user.id, draft, historyDate);
      saveQueue(user.id, queue.filter((item) => item !== record));
      this.switchDay(historyDate);
      this.setData({ ...draft, error: "" });
      this.renderLedger(user);
      this.refresh();
    } catch {
      this.setData({ error: "恢复草稿失败，请重试" });
    }
  },
});
