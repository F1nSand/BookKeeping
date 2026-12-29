import { getPendingCount } from "../../services/ledger";
import type { LedgerSummary } from "../../services/ledgers";

Component({
  properties: {
    userId: { type: Number, value: 0 },
    ledgers: { type: Array, value: [] },
    active: { type: Object, value: {} },
  },

  data: {
    open: false,
    closing: false,
    rows: [] as (LedgerSummary & { pendingCount: number })[],
  },

  observers: {
    "ledgers, userId"(ledgers: LedgerSummary[], userId: number) {
      if (!this.data.open || !Array.isArray(ledgers)) return;
      const rows = ledgers.map((item) => ({
        ...item,
        pendingCount: userId ? getPendingCount(userId, item.id) : 0,
      }));
      this.setData({ rows });
    },
  },

  lifetimes: {
    detached() {
      clearTimeout(this.closeTimer);
    },
  },

  methods: {
    noop() {},

    openSheet() {
      const ledgers = (this.properties.ledgers || []) as LedgerSummary[];
      const userId = this.properties.userId as number;
      const rows = ledgers.map((item) => ({
        ...item,
        pendingCount: userId ? getPendingCount(userId, item.id) : 0,
      }));
      this.setData({ open: true, closing: false, rows });
    },

    closeSheet() {
      if (!this.data.open || this.data.closing) return;
      this.setData({ closing: true });
      this.closeTimer = setTimeout(() => {
        this.setData({ open: false, closing: false });
      }, 160);
    },

    selectLedger(event: { currentTarget: { dataset: { id: number } } }) {
      const id = Number(event.currentTarget.dataset.id);
      const ledgers = (this.properties.ledgers || []) as LedgerSummary[];
      const target = ledgers.find((item) => item.id === id);
      this.closeSheet();
      if (!target || target.id === (this.properties.active as LedgerSummary).id) return;
      this.triggerEvent("change", { ledger: target });
    },

    openManage() {
      this.closeSheet();
      wx.navigateTo({ url: "/pages/ledgers/index" });
    },

    openCreate() {
      this.closeSheet();
      wx.navigateTo({ url: "/pages/ledgers/index?action=create" });
    },

    openJoin() {
      this.closeSheet();
      wx.navigateTo({ url: "/pages/join/index" });
    },
  },
});
