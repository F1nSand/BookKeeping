import { ApiError } from "../../services/api";
import { dataSignature } from "../../services/cache";
import { archiveRevokedDrafts, readLedger, saveQueue } from "../../services/ledger";
import {
  createLedgerInvite, createSharedLedger, fetchLedgers, getActiveLedger, getLedgerDetail,
  leaveSharedLedger, readCachedLedgers, removeLedgerMember, setActiveLedgerId,
  updateMemberRole, updateSharedLedger,
} from "../../services/ledgers";
import type { LedgerDetail, LedgerInvite, LedgerMember, LedgerRole, LedgerSummary } from "../../services/ledgers";
import { cachedUser, getSession } from "../../services/session";

type DisplayMember = LedgerMember & { avatar: string };
type DisplayDetail = { ledger: LedgerSummary; members: DisplayMember[] };
type DisplayInvite = LedgerInvite & { expiresText: string };

function decorateDetail(detail: LedgerDetail): DisplayDetail {
  return {
    ledger: detail.ledger,
    members: (detail.members || []).map((m) => ({
      ...m,
      avatar: m.nickname ? Array.from(m.nickname)[0] : "友",
    })),
  };
}

Page({
  data: {
    userId: 0,
    items: [] as LedgerSummary[],
    activeId: 0,
    sharedSupported: true,
    loading: true,
    error: "",
    viewTransition: "",
    createOpen: false,
    createName: "",
    creating: false,
    createError: "",
    detail: null as DisplayDetail | null,
    detailError: "",
    notice: "",
    renameOpen: false,
    renameValue: "",
    busy: false,
    inviteLoading: false,
    invite: null as DisplayInvite | null,
  },

  onLoad(options: { action?: string }) {
    const patch: Record<string, unknown> = {};
    if (options && options.action === "create") patch.createOpen = true;
    const known = cachedUser();
    if (known) {
      const cached = readCachedLedgers(known.id);
      const active = getActiveLedger(known.id, known.timezone);
      if (cached.length) {
        patch.userId = known.id;
        patch.items = cached;
        patch.activeId = active.id;
        patch.loading = false;
      }
    }
    if (Object.keys(patch).length) this.setData(patch);
  },

  onShow() {
    this.loadAll(false);
  },

  onPullDownRefresh() {
    this.loadAll(true).finally(() => wx.stopPullDownRefresh());
  },

  retryLoad() {
    this.loadAll(true);
  },

  onShareAppMessage() {
    const { detail, invite } = this.data;
    if (detail && invite) {
      return {
        title: "邀请你加入共享账本「" + detail.ledger.name + "」",
        path: "/pages/join/index?code=" + encodeURIComponent(invite.code),
      };
    }
    return {
      title: "快速记账助手 · 一起轻松记账",
      path: "/pages/today/index",
    };
  },

  async loadAll(force = false) {
    if (!this.data.items.length) {
      this.setData({ loading: true, error: "" });
    } else if (this.data.error) {
      this.setData({ error: "" });
    }
    try {
      const { user } = await getSession();
      const { items, active, sharedSupported } = await fetchLedgers(user.id, user.timezone, force);
      if (
        this.data.userId !== user.id
        || this.data.activeId !== active.id
        || this.data.sharedSupported !== sharedSupported
        || dataSignature(this.data.items) !== dataSignature(items)
      ) {
        this.setData({ userId: user.id, items, activeId: active.id, sharedSupported });
      }
    } catch (error) {
      this.setData({ error: error instanceof Error ? error.message : "账本列表加载失败" });
    } finally {
      if (this.data.loading) this.setData({ loading: false });
    }
  },

  toggleCreate() {
    this.setData({ createOpen: !this.data.createOpen, createError: "" });
  },

  setCreateName(event: { detail: { value: string } }) {
    this.setData({ createName: event.detail.value, createError: "" });
  },

  async submitCreate() {
    const { userId, createName, creating } = this.data;
    if (!userId || creating) return;
    const name = createName.trim();
    if (!name || Array.from(name).length > 32) {
      this.setData({ createError: "请输入 1 至 32 个字符的账本名称" });
      return;
    }
    this.setData({ creating: true, createError: "" });
    try {
      const created = await createSharedLedger(userId, name);
      setActiveLedgerId(userId, created.id);
      this.setData({ createOpen: false, createName: "", activeId: created.id });
      await this.loadAll(true);
      wx.showToast({ title: "已创建并切换", icon: "success" });
    } catch (error) {
      this.setData({ createError: error instanceof Error ? error.message : "创建失败，请重试" });
    } finally {
      this.setData({ creating: false });
    }
  },

  useLedger(event: { currentTarget: { dataset: { id: number } } }) {
    const id = Number(event.currentTarget.dataset.id);
    const { userId } = this.data;
    if (!userId) return;
    setActiveLedgerId(userId, id);
    this.setData({ activeId: id });
    wx.showToast({ title: "已切换当前账本", icon: "none" });
  },

  openJoin() {
    wx.navigateTo({ url: "/pages/join/index" });
  },

  async openDetail(event: { currentTarget: { dataset: { id: number } } }) {
    const id = Number(event.currentTarget.dataset.id);
    const { userId } = this.data;
    if (!userId || !id) return;
    this.setData({ detailError: "", notice: "", invite: null, renameOpen: false, viewTransition: "" });
    wx.showLoading({ title: "加载成员…" });
    try {
      const detail = await getLedgerDetail(userId, id);
      this.setData({ detail: decorateDetail(detail), renameValue: detail.ledger.name });
    } catch (error) {
      wx.showToast({ title: error instanceof Error ? error.message : "加载详情失败", icon: "none" });
    } finally {
      wx.hideLoading();
    }
  },

  closeDetail() {
    this.setData({ detail: null, viewTransition: "pop", invite: null, renameOpen: false, notice: "", detailError: "" });
    this.loadAll(false);
  },

  toggleRename() {
    const { detail, renameOpen } = this.data;
    if (!detail) return;
    this.setData({ renameOpen: !renameOpen, renameValue: detail.ledger.name, detailError: "" });
  },

  setRenameValue(event: { detail: { value: string } }) {
    this.setData({ renameValue: event.detail.value });
  },

  async saveRename() {
    const { userId, detail, renameValue, busy } = this.data;
    if (!userId || !detail || busy) return;
    const name = renameValue.trim();
    if (!name || Array.from(name).length > 32) {
      this.setData({ detailError: "账本名称须为 1 至 32 个字符" });
      return;
    }
    this.setData({ busy: true, detailError: "", notice: "" });
    try {
      const updated = await updateSharedLedger(userId, detail.ledger.id, { name });
      this.setData({
        "detail.ledger": updated, renameOpen: false, notice: "已更新账本名称",
      });
    } catch (error) {
      this.setData({ detailError: error instanceof Error ? error.message : "修改失败，请重试" });
    } finally {
      this.setData({ busy: false });
    }
  },

  async generateInvite() {
    const { userId, detail, inviteLoading } = this.data;
    if (!userId || !detail || inviteLoading) return;
    this.setData({ inviteLoading: true, detailError: "", notice: "" });
    try {
      const invite = await createLedgerInvite(userId, detail.ledger.id, { expires_in_hours: 72 });
      const expiresText = invite.expires_at ? invite.expires_at.slice(0, 16).replace("T", " ") : "72 小时内";
      this.setData({ invite: { ...invite, expiresText } });
    } catch (error) {
      this.setData({ detailError: error instanceof Error ? error.message : "邀请码生成失败" });
    } finally {
      this.setData({ inviteLoading: false });
    }
  },

  copyInviteCode() {
    const { invite } = this.data;
    if (!invite) return;
    wx.setClipboardData({
      data: invite.code,
      success() {
        wx.showToast({ title: "邀请码已复制", icon: "success" });
      },
    });
  },

  async changeRole(event: { currentTarget: { dataset: { uid: number; role: LedgerRole } } }) {
    const { userId, detail, busy } = this.data;
    if (!userId || !detail || busy) return;
    const memberId = Number(event.currentTarget.dataset.uid);
    const role = event.currentTarget.dataset.role;
    this.setData({ busy: true, detailError: "", notice: "" });
    try {
      await updateMemberRole(userId, detail.ledger.id, memberId, role);
      const refreshed = await getLedgerDetail(userId, detail.ledger.id);
      this.setData({ detail: decorateDetail(refreshed), notice: "已更新成员角色" });
    } catch (error) {
      this.setData({ detailError: error instanceof Error ? error.message : "角色修改失败" });
    } finally {
      this.setData({ busy: false });
    }
  },

  confirmRemoveMember(event: { currentTarget: { dataset: { uid: number; name: string } } }) {
    const { userId, detail, busy } = this.data;
    if (!userId || !detail || busy) return;
    const memberId = Number(event.currentTarget.dataset.uid);
    const name = event.currentTarget.dataset.name || "该成员";
    wx.showModal({
      title: "移除成员",
      content: "确定将「" + name + "」移出共享账本吗？其历史账单将保留。",
      confirmColor: "#EA4335",
      success: async (res) => {
        if (!res.confirm) return;
        this.setData({ busy: true, detailError: "", notice: "" });
        try {
          await removeLedgerMember(userId, detail.ledger.id, memberId);
          const refreshed = await getLedgerDetail(userId, detail.ledger.id);
          this.setData({ detail: decorateDetail(refreshed), notice: "已移除该成员" });
        } catch (error) {
          this.setData({ detailError: error instanceof Error ? error.message : "移除失败" });
        } finally {
          this.setData({ busy: false });
        }
      },
    });
  },

  confirmLeave() {
    const { userId, detail, busy } = this.data;
    if (!userId || !detail || busy) return;
    const target = detail.ledger;
    wx.showModal({
      title: "退出共享账本",
      content: "退出「" + target.name + "」后将无法查看其账单。未同步的本地记录会保留为草稿，供你决定是否转入个人账本。",
      confirmColor: "#EA4335",
      success: async (res) => {
        if (!res.confirm) return;
        this.setData({ busy: true, detailError: "", notice: "" });
        try {
          await leaveSharedLedger(userId, target.id);
          // Preserve any local unsynced offline entries as recoverable drafts
          const { queue } = readLedger(userId, target.id);
          if (queue.length) {
            archiveRevokedDrafts(userId, target, queue, "你已退出该共享账本，可选择转存到个人账本");
            saveQueue(userId, target.id, []);
          }
          this.setData({ detail: null, viewTransition: "pop", invite: null, renameOpen: false });
          await this.loadAll(true);
          wx.showToast({ title: "已退出共享账本", icon: "none" });
        } catch (error) {
          if (error instanceof ApiError && error.code === 40902) {
            this.setData({ detailError: error.message || "请先指定其他成员为管理员后再退出" });
          } else {
            this.setData({ detailError: error instanceof Error ? error.message : "退出失败，请重试" });
          }
        } finally {
          this.setData({ busy: false });
        }
      },
    });
  },
});
