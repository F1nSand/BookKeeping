import { get } from "../../services/api";
import { createTag } from "../../services/catalog";
import type { ManagedCategory } from "../../services/catalog";
import { requestHistoryCalendar } from "../../services/history";
import type { Tag } from "../../services/ledger";
import { authenticated, getSession } from "../../services/session";

type CatalogMode = "categories" | "tags";
type Item = ManagedCategory | Tag;
type RowEvent = { currentTarget: { dataset: { id: number } } };

Page({
  data: {
    checking: false,
    status: "",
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

  onShow() {
    if (this.data.mode) this.loadCatalog();
  },

  onUnload() {
    clearTimeout(this.searchTimer);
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
    this.setData({
      mode: event.currentTarget.dataset.mode, items: [], keyword: "",
      editor: null, removing: null, notice: "", formError: "",
    });
    this.loadCatalog();
  },

  closeCatalog() {
    ++this.loadNumber;
    clearTimeout(this.searchTimer);
    this.setData({ mode: "", editor: null, removing: null });
  },

  retryCatalog() {
    this.loadCatalog();
  },

  async loadCatalog() {
    const { mode, keyword } = this.data;
    if (!mode) return;
    const number = (this.loadNumber || 0) + 1;
    this.loadNumber = number;
    this.setData({ loading: true, error: "" });
    try {
      const { user } = await getSession();
      const suffix = mode === "tags" ? "?limit=200&keyword=" + encodeURIComponent(keyword.trim()) : "";
      const result = await authenticated<{ items: Item[] }>(user.id, "/" + mode + suffix);
      if (this.loadNumber !== number) return;
      this.owner = user.id;
      this.setData({ items: result.items });
    } catch (error) {
      if (this.loadNumber === number) {
        this.setData({ error: error instanceof Error ? error.message : "加载失败，请重试" });
      }
    } finally {
      if (this.loadNumber === number) this.setData({ loading: false });
    }
  },

  searchTags(event: { detail: { value: string } }) {
    ++this.loadNumber;
    clearTimeout(this.searchTimer);
    this.setData({ keyword: event.detail.value, loading: true, error: "" });
    this.searchTimer = setTimeout(() => this.loadCatalog(), 250);
  },

  newItem() {
    this.setData({ editor: { id: 0, name: "", sort: "100" }, removing: null, formError: "", notice: "" });
  },

  editItem(event: RowEvent) {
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
      if (editor.id && this.owner !== user.id) throw new Error("账号已变更，请重新打开列表");
      let notice = "已保存";
      if (mode === "tags" && !editor.id) {
        const tag = await createTag(user.id, name);
        notice = tag.created ? "已新建标签" : "同名标签已存在";
        this.setData({ keyword: "" });
      } else {
        const body = mode === "categories" ? { name, sort_order: sortOrder } : { name };
        await authenticated(user.id, "/" + mode + (editor.id ? "/" + editor.id : ""),
          editor.id ? "PATCH" : "POST", body);
      }
      this.setData({ editor: null, notice });
      await this.loadCatalog();
    } catch (error) {
      this.setData({ formError: error instanceof Error ? error.message : "保存失败，请重试" });
    } finally {
      this.setData({ saving: false });
    }
  },

  prepareRemove(event: RowEvent) {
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
      if (this.owner !== user.id) throw new Error("账号已变更，请重新打开列表");
      await authenticated(user.id, "/" + mode + "/" + removing.id + "?" + flag + "=" + change, "DELETE");
      this.setData({ removing: null, notice: "已删除" });
      await this.loadCatalog();
    } catch (error) {
      this.setData({ formError: error instanceof Error ? error.message : "删除失败，请重试" });
    } finally {
      this.setData({ saving: false });
    }
  },

  async checkConnection() {
    this.setData({ checking: true, status: "" });
    try {
      const result = await get<{ status: string }>("/health");
      this.setData({ status: result.status === "ok" ? "服务连接正常" : "服务状态异常" });
    } catch {
      this.setData({ status: "连接失败，请检查本地 API 配置和服务状态" });
    } finally {
      this.setData({ checking: false });
    }
  },
});
