import { fetchLedgers, getActiveLedger } from "../../services/ledgers";
import type { LedgerSummary } from "../../services/ledgers";
import { getSession } from "../../services/session";
import {
  createApiToken,
  listApiTokens,
  revokeApiToken,
  updateApiToken,
} from "../../services/tokens";
import type { ApiTokenCreated, ApiTokenItem, ApiTokenScope } from "../../services/tokens";

interface LedgerOption {
  id: number; // 0 means smart auto (null)
  label: string;
}

interface TokenView extends ApiTokenItem {
  scopeLabel: string;
  statusLabel: string;
  defaultLedgerLabel: string;
  defaultLedgerBroken: boolean;
  expiresLabel: string;
  lastUsedLabel: string;
}

const EXPIRY_OPTIONS = [
  { label: "30 天", days: 30 },
  { label: "90 天（推荐）", days: 90 },
  { label: "180 天", days: 180 },
  { label: "永不过期", days: 0 },
];

function formatDateTime(iso: string | null): string {
  if (!iso) return "";
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return iso.slice(0, 16).replace("T", " ");
  const shanghai = new Date(ms + 8 * 60 * 60 * 1000);
  return shanghai.toISOString().slice(0, 16).replace("T", " ");
}

function buildLedgerOptions(ledgers: LedgerSummary[]): LedgerOption[] {
  const options: LedgerOption[] = [{ id: 0, label: "智能自动（优先共享账本）" }];
  for (const ledger of ledgers) {
    if (ledger.id <= 0) continue;
    const tag = ledger.kind === "shared" ? "共享" : "个人";
    options.push({ id: ledger.id, label: `${ledger.name}（${tag}）` });
  }
  return options;
}

function toTokenView(item: ApiTokenItem): TokenView {
  const canWrite = item.scopes.includes("write");
  const statusLabel = item.status === "active"
    ? "生效中"
    : (item.status === "expired" ? "已过期" : "已吊销");
  let defaultLedgerLabel = "智能自动（优先共享账本）";
  let defaultLedgerBroken = false;
  if (item.default_ledger_id !== null) {
    if (item.default_ledger_name) {
      const kindText = item.default_ledger_kind === "shared" ? "共享" : "个人";
      defaultLedgerLabel = `${item.default_ledger_name}（${kindText}）`;
    } else {
      defaultLedgerLabel = "已绑定账本不可用，请切换";
      defaultLedgerBroken = true;
    }
  }
  return {
    ...item,
    scopeLabel: canWrite ? "读写" : "仅只读",
    statusLabel,
    defaultLedgerLabel,
    defaultLedgerBroken,
    expiresLabel: item.expires_at ? `到期：${formatDateTime(item.expires_at)}` : "长期有效",
    lastUsedLabel: item.last_used_at ? `最近使用：${formatDateTime(item.last_used_at)}` : "尚未使用",
  };
}

function buildMcpConfigSnippet(token: string, endpoint: string): string {
  const url = endpoint || "https://<你的云托管公网域名>/mcp";
  return JSON.stringify({
    mcpServers: {
      "quick-bookkeeping": {
        type: "streamable-http",
        url,
        headers: {
          Authorization: `Bearer ${token}`,
        },
      },
    },
  }, null, 2);
}

Page({
  data: {
    loading: false,
    busy: false,
    error: "",
    notice: "",
    mcpEndpoint: "",
    items: [] as TokenView[],
    ledgerOptions: [{ id: 0, label: "智能自动（优先共享账本）" }] as LedgerOption[],
    expiryOptions: EXPIRY_OPTIONS,
    createOpen: false,
    name: "",
    scopeMode: "read_write" as "read_write" | "read",
    selectedLedgerIndex: 0,
    selectedExpiryIndex: 1,
    formError: "",
    createdToken: null as ApiTokenCreated | null,
  },

  onShow() {
    this.loadAll();
  },

  async loadAll() {
    this.setData({ loading: true, error: "" });
    try {
      const { user } = await getSession();
      const [{ items: ledgers, active }, tokenList] = await Promise.all([
        fetchLedgers(user.id, user.timezone, false),
        listApiTokens(user.id),
      ]);
      const options = buildLedgerOptions(ledgers);
      const preferredLedger = active && active.id > 0 ? active : getActiveLedger(user.id, user.timezone);
      const activeIdx = options.findIndex((opt) => opt.id === preferredLedger.id);
      this.setData({
        items: tokenList.items.map(toTokenView),
        mcpEndpoint: tokenList.mcp_endpoint || "",
        ledgerOptions: options,
        selectedLedgerIndex: activeIdx >= 0 ? activeIdx : 0,
      });
    } catch (error) {
      this.setData({
        error: error instanceof Error ? error.message : "加载密钥列表失败，请重试",
      });
    } finally {
      this.setData({ loading: false });
    }
  },

  toggleCreate() {
    this.setData({
      createOpen: !this.data.createOpen,
      formError: "",
      notice: "",
    });
  },

  setName(event: { detail: { value: string } }) {
    this.setData({ name: event.detail.value, formError: "" });
  },

  setScopeMode(event: { currentTarget: { dataset: { mode: "read_write" | "read" } } }) {
    this.setData({ scopeMode: event.currentTarget.dataset.mode });
  },

  pickDefaultLedger(event: { detail: { value: string } }) {
    this.setData({ selectedLedgerIndex: Number(event.detail.value) || 0 });
  },

  setExpiry(event: { currentTarget: { dataset: { index: number } } }) {
    this.setData({ selectedExpiryIndex: Number(event.currentTarget.dataset.index) || 0 });
  },

  async submitCreate() {
    if (this.data.busy) return;
    const trimmed = this.data.name.trim();
    if (!trimmed) {
      this.setData({ formError: "请填写密钥名称，例如 Claude / OpenClaw" });
      return;
    }
    const scopes: ApiTokenScope[] = this.data.scopeMode === "read" ? ["read"] : ["read", "write"];
    const pickedLedger = this.data.ledgerOptions[this.data.selectedLedgerIndex];
    const defaultLedgerId = pickedLedger && pickedLedger.id > 0 ? pickedLedger.id : null;
    const pickedExpiry = EXPIRY_OPTIONS[this.data.selectedExpiryIndex] || EXPIRY_OPTIONS[1];
    const expiresInDays = pickedExpiry.days > 0 ? pickedExpiry.days : null;

    this.setData({ busy: true, formError: "", notice: "" });
    try {
      const { user } = await getSession();
      const created = await createApiToken(user.id, {
        name: trimmed,
        scopes,
        default_ledger_id: defaultLedgerId,
        expires_in_days: expiresInDays,
      });
      this.setData({
        createdToken: created,
        createOpen: false,
        name: "",
        notice: "密钥已生成，请立即复制保存",
      });
      await this.loadAll();
    } catch (error) {
      this.setData({
        formError: error instanceof Error ? error.message : "生成密钥失败，请重试",
      });
    } finally {
      this.setData({ busy: false });
    }
  },

  copyCreatedToken() {
    const created = this.data.createdToken;
    if (!created) return;
    wx.setClipboardData({
      data: created.token,
      success() {
        wx.showToast({ title: "已复制完整密钥", icon: "success" });
      },
    });
  },

  copyCreatedConfig() {
    const created = this.data.createdToken;
    if (!created) return;
    const snippet = buildMcpConfigSnippet(created.token, created.mcp_endpoint || this.data.mcpEndpoint);
    wx.setClipboardData({
      data: snippet,
      success() {
        wx.showToast({ title: "已复制 MCP 配置", icon: "success" });
      },
    });
  },

  copyEndpoint() {
    const endpoint = this.data.mcpEndpoint;
    if (!endpoint) return;
    wx.setClipboardData({
      data: endpoint,
      success() {
        wx.showToast({ title: "已复制接入地址", icon: "success" });
      },
    });
  },

  dismissCreated() {
    this.setData({ createdToken: null });
  },

  async changeTokenLedger(event: { currentTarget: { dataset: { id: number } }; detail: { value: string } }) {
    if (this.data.busy) return;
    const tokenId = Number(event.currentTarget.dataset.id);
    const option = this.data.ledgerOptions[Number(event.detail.value) || 0];
    if (!tokenId || !option) return;

    this.setData({ busy: true, error: "", notice: "" });
    try {
      const { user } = await getSession();
      await updateApiToken(user.id, tokenId, {
        default_ledger_id: option.id > 0 ? option.id : null,
      });
      this.setData({ notice: `已更新默认账本为「${option.label}」` });
      await this.loadAll();
    } catch (error) {
      this.setData({
        error: error instanceof Error ? error.message : "更新默认账本失败，请重试",
      });
    } finally {
      this.setData({ busy: false });
    }
  },

  confirmRevoke(event: { currentTarget: { dataset: { id: number; name: string } } }) {
    const tokenId = Number(event.currentTarget.dataset.id);
    const tokenName = event.currentTarget.dataset.name || "该密钥";
    wx.showModal({
      title: "吊销访问密钥",
      content: `吊销「${tokenName}」后，已配置该密钥的 AI 智能体将立即无法访问账本，且不可恢复。确定吊销吗？`,
      confirmText: "确认吊销",
      confirmColor: "#D93025",
      success: (res) => {
        if (res.confirm) this.doRevoke(tokenId);
      },
    });
  },

  async doRevoke(tokenId: number) {
    if (this.data.busy) return;
    this.setData({ busy: true, error: "", notice: "" });
    try {
      const { user } = await getSession();
      await revokeApiToken(user.id, tokenId);
      this.setData({ notice: "密钥已吊销，立即生效" });
      await this.loadAll();
    } catch (error) {
      this.setData({
        error: error instanceof Error ? error.message : "吊销失败，请重试",
      });
    } finally {
      this.setData({ busy: false });
    }
  },
});
