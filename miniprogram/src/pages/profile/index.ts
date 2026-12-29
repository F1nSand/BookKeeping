import { get } from "../../services/api";
import { dataSignature } from "../../services/cache";
import { createTag, fetchCatalog, notifyCatalogMutated, readCachedCatalog } from "../../services/catalog";
import type { ManagedCategory } from "../../services/catalog";
import { requestHistoryCalendar } from "../../services/history";
import type { Tag } from "../../services/ledger";
import {
  fetchLedgers, getActiveLedger, ledgerPath, readCachedLedgers, virtualPersonalLedger,
} from "../../services/ledgers";
import type { LedgerSummary } from "../../services/ledgers";
import { authenticated, cachedUser, getSession } from "../../services/session";

type CatalogMode = "categories" | "tags";
type Item = ManagedCategory | Tag;
type RowEvent = { currentTarget: { dataset: { id: number } } };

Page({
  data: {
    checking: false,
    status: "",
    statusKind: "" as "" | "ok" | "err",
    activeLedger: virtualPersonalLedger() as LedgerSummary,
    ledgerCount: 1,
    canManageCatalog: true,
    mode: "" as CatalogMode | "",
    items: [] as Item[],
    keyword: "",
    editor: null as { id: number; name: string; sort: string } | null,
    removing: null as Item | null,
    loading: false,
    saving: false,
    error: "",
    formError: "",
    notice: "",
  },

  onLoad() {
    this.hydrateLocalLedger();
  },

  onShow() {
    this.hydrateLocalLedger();
    this.syncActiveLedger();
    if (this.data.mode) this.loadCatalog(false);
  },

  onUnload() {
    clearTimeout(this.searchTimer);
  },

  hydrateLocalLedger() {
    const known = cachedUser();
    if (!known) return;
    const local = getActiveLedger(known.id, known.timezone);
    const list = readCachedLedgers(known.id);
    const nextCount = list.length || 1;
    const canManage = local.role === "admin";
    if (
      dataSignature(this.data.activeLedger) !== dataSignature(local)
      || this.data.ledgerCount !== nextCount
      || this.data.canManageCatalog !== canManage
    ) {
      this.setData({ activeLedger: local, ledgerCount: nextCount, canManageCatalog: canManage });
    }
  },

  async syncActiveLedger() {
    try {
      const { user } = await getSession();
      const { items, active } = await fetchLedgers(user.id, user.timezone, false);
      const canManage = active.role === "admin";
      if (
        dataSignature(this.data.activeLedger) !== dataSignature(active)
        || this.data.ledgerCount !== items.length
        || this.data.canManageCatalog !== canManage
      ) {
        this.setData({
          activeLedger: active,
          ledgerCount: items.length,
          canManageCatalog: canManage,
        });
      }
    } catch {
      // Keep cached ledger info if offline
    }
  },

  openLedgers() {
    wx.navigateTo({ url: "/pages/ledgers/index" });
  },

  openJoin() {
    wx.navigateTo({ url: "/pages/join/index" });
  },

  openTokens() {
    wx.navigateTo({ url: "/pages/tokens/index" });
  },

  openHistory() {
    requestHistoryCalendar();
    wx.switchTab({
      url: "/pages/today/index",
      fail() {
        wx.showToast({ title: "暂时无法打开历史账单", icon: "none" });
      },
    });
  },

  openCatalog(event: { currentTarget: { dataset: { mode: CatalogMode } } }) {
    const mode = event.currentTarget.dataset.mode;
    const known = cachedUser();
    let cached: Item[] | null = null;
    if (known) {
      const local = getActiveLedger(known.id, known.timezone);
      cached = readCachedCatalog<Item>(known.id, local.id, mode);
    }
    this.setData({
      mode,
      items: cached || [],
      keyword: "",
      editor: null,
      removing: null,
      notice: "",
      formError: "",
      error: "",
    });
    this.loadCatalog(false);
  },

  closeCatalog() {
    this.loadNumber = (this.loadNumber || 0) + 1;
    clearTimeout(this.searchTimer);
    this.setData({ mode: "", editor: null, removing: null });
  },

  retryCatalog() {
    this.loadCatalog(true);
  },

  async loadCatalog(force = false) {
    const { mode, keyword } = this.data;
    if (!mode) return;
    const number = (this.loadNumber || 0) + 1;
    this.loadNumber = number;
    const trimmed = keyword.trim();
    if (!this.data.items.length || trimmed) {
      this.setData({ loading: true, error: "" });
    } else if (this.data.error) {
      this.setData({ error: "" });
    }
    try {
      const { user } = await getSession();
      const ledger = getActiveLedger(user.id, user.timezone);
      const items = await fetchCatalog<Item>(user.id, ledger.id, mode, trimmed, force);
      if (this.loadNumber !== number) return;
      this.owner = user.id;
      this.catalogLedgerId = ledger.id;
      const canManage = ledger.role === "admin";
      if (
        dataSignature(this.data.items) !== dataSignature(items)
        || dataSignature(this.data.activeLedger) !== dataSignature(ledger)
        || this.data.canManageCatalog !== canManage
      ) {
        this.setData({
          items,
          activeLedger: ledger,
          canManageCatalog: canManage,
        });
      }
    } catch (error) {
      if (this.loadNumber === number) {
        this.setData({ error: error instanceof Error ? error.message : "加载失败，请重试" });
      }
    } finally {
      if (this.loadNumber === number && this.data.loading) {
        this.setData({ loading: false });
      }
    }
  },

  searchTags(event: { detail: { value: string } }) {
    this.loadNumber = (this.loadNumber || 0) + 1;
    clearTimeout(this.searchTimer);
    this.setData({ keyword: event.detail.value, error: "" });
    this.searchTimer = setTimeout(() => this.loadCatalog(false), 250);
  },

  newItem() {
    if (this.data.mode === "categories" && !this.data.canManageCatalog) return;
    this.setData({ editor: { id: 0, name: "", sort: "100" }, removing: null, formError: "", notice: "" });
  },

  editItem(event: RowEvent) {
    if (!this.data.canManageCatalog) return;
    const item = this.data.items.find((entry) => entry.id === Number(event.currentTarget.dataset.id));
    if (!item || ("is_system" in item && item.is_system)) return;
    this.setData({
      editor: { id: item.id, name: item.name, sort: "sort_order" in item ? String(item.sort_order) : "" },
      removing: null, formError: "", notice: "",
    });
  },

  changeName(event: { detail: { value: string } }) {
    this.setData({ "editor.name": event.detail.value, formError: "" });
  },

  changeSort(event: { detail: { value: string } }) {
    this.setData({ "editor.sort": event.detail.value, formError: "" });
  },

  cancelEditor() {
    this.setData({ editor: null, removing: null, formError: "" });
  },

  async saveItem() {
    const { mode, editor, saving } = this.data;
    if (!editor || saving) return;
    const name = editor.name.trim();
    const maximum = mode === "categories" ? 10 : 12;
    if (!name || Array.from(name).length > maximum) {
      this.setData({ formError: "请输入 1 至 " + maximum + " 个字符" });
      return;
    }
    const sort = editor.sort.trim();
    const sortOrder = Number(sort);
    if (mode === "categories" && (!/^-?\d+$/.test(sort) || sortOrder < -2147483648 || sortOrder > 2147483647)) {
      this.setData({ formError: "请输入有效的整数排序值" });
      return;
    }

    this.setData({ saving: true, formError: "", notice: "" });
    try {
      const { user } = await getSession();
      const ledgerId = typeof this.catalogLedgerId === "number"
        ? this.catalogLedgerId : getActiveLedger(user.id, user.timezone).id;
      if (editor.id && this.owner !== user.id) throw new Error("账号已变更，请重新打开列表");
      let notice = "已保存";
      if (mode === "tags" && !editor.id) {
        const tag = await createTag(user.id, ledgerId, name);
        notice = tag.created ? "已新建标签" : "同名标签已存在";
        this.setData({ keyword: "" });
      } else {
        const body = mode === "categories" ? { name, sort_order: sortOrder } : { name };
        await authenticated(
          user.id,
          ledgerPath(ledgerId, "/" + mode + (editor.id ? "/" + editor.id : "")),
          editor.id ? "PATCH" : "POST",
          body,
        );
      }
      notifyCatalogMutated(user.id, ledgerId);
      this.setData({ editor: null, notice });
      await this.loadCatalog(true);
    } catch (error) {
      this.setData({ formError: error instanceof Error ? error.message : "保存失败，请重试" });
    } finally {
      this.setData({ saving: false });
    }
  },

  prepareRemove(event: RowEvent) {
    if (!this.data.canManageCatalog) return;
    const item = this.data.items.find((entry) => entry.id === Number(event.currentTarget.dataset.id));
    if (!item || ("is_system" in item && item.is_system)) return;
    this.setData({ removing: item, editor: null, formError: "", notice: "" });
  },

  async removeItem(event: { currentTarget: { dataset: { change: boolean } } }) {
    const { mode, removing, saving } = this.data;
    if (!removing || saving) return;
    const change = event.currentTarget.dataset.change;
    const flag = mode === "categories" ? "reassign_to_fallback" : "remove_from_history";
    this.setData({ saving: true, formError: "", notice: "" });
    try {
      const { user } = await getSession();
      const ledgerId = typeof this.catalogLedgerId === "number"
        ? this.catalogLedgerId : getActiveLedger(user.id, user.timezone).id;
      if (this.owner !== user.id) throw new Error("账号已变更，请重新打开列表");
      await authenticated(
        user.id,
        ledgerPath(ledgerId, "/" + mode + "/" + removing.id + "?" + flag + "=" + change),
        "DELETE",
      );
      notifyCatalogMutated(user.id, ledgerId);
      this.setData({ removing: null, notice: "已删除" });
      await this.loadCatalog(true);
    } catch (error) {
      this.setData({ formError: error instanceof Error ? error.message : "删除失败，请重试" });
    } finally {
      this.setData({ saving: false });
    }
  },

  async checkConnection() {
    this.setData({ checking: true, status: "", statusKind: "" });
    try {
      const result = await get<{ status: string }>("/health/ready");
      const ok = result.status === "ok";
      this.setData({
        status: ok ? "服务连接正常" : "服务状态异常",
        statusKind: ok ? "ok" : "err",
      });
    } catch (error) {
      this.setData({
        status: error instanceof Error ? error.message : "连接失败，请检查服务器状态",
        statusKind: "err",
      });
    } finally {
      this.setData({ checking: false });
    }
  },
});
