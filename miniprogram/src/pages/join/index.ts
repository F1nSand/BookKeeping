import { joinLedgerInvite, previewLedgerInvite, setActiveLedgerId } from "../../services/ledgers";
import type { LedgerInvitePreview } from "../../services/ledgers";
import { getSession } from "../../services/session";

type DisplayPreview = LedgerInvitePreview & { expiresText: string };

Page({
  data: {
    code: "",
    loading: false,
    joining: false,
    error: "",
    preview: null as DisplayPreview | null,
  },

  onLoad(options: { code?: string }) {
    if (options && options.code) {
      const code = decodeURIComponent(options.code).trim();
      this.setData({ code });
      if (code) this.lookupInvite();
    }
  },

  setCode(event: { detail: { value: string } }) {
    this.setData({ code: event.detail.value, error: "" });
  },

  async lookupInvite() {
    const code = this.data.code.trim();
    if (!code) {
      this.setData({ error: "请输入邀请码" });
      return;
    }
    this.setData({ loading: true, error: "", preview: null });
    try {
      const { user } = await getSession();
      const preview = await previewLedgerInvite(user.id, code);
      const expiresText = preview.expires_at ? preview.expires_at.slice(0, 16).replace("T", " ") : "有效期内";
      this.setData({ preview: { ...preview, expiresText } });
    } catch (error) {
      this.setData({ error: error instanceof Error ? error.message : "邀请无效或已过期" });
    } finally {
      this.setData({ loading: false });
    }
  },

  async enterLedger() {
    const { preview } = this.data;
    if (!preview) return;
    try {
      const { user } = await getSession();
      setActiveLedgerId(user.id, preview.ledger_id);
    } catch {
      // ignore
    }
    wx.switchTab({ url: "/pages/today/index" });
  },

  async confirmJoin() {
    const code = this.data.code.trim();
    if (!code || this.data.joining) return;
    this.setData({ joining: true, error: "" });
    try {
      const { user } = await getSession();
      await joinLedgerInvite(user.id, code);
      wx.showToast({ title: "已加入并切换账本", icon: "success" });
      setTimeout(() => {
        wx.switchTab({ url: "/pages/today/index" });
      }, 450);
    } catch (error) {
      this.setData({ error: error instanceof Error ? error.message : "加入失败，请重试" });
    } finally {
      this.setData({ joining: false });
    }
  },
});
