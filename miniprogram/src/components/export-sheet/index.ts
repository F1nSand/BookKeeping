import { buildPdfFromJpeg } from "../../services/export-pdf";
import { measureExportHeight, renderExportTemplate } from "../../services/export-templates";
import type { ExportSummaryPayload, ExportTemplateId } from "../../services/export-templates";

const LOGICAL_WIDTH = 750;
const EXPORT_SCALE = 2;

function sanitizeFileSegment(text: string): string {
  return (text || "ledger").replace(/[\\/:*?"<>|\s]+/g, "_").slice(0, 24);
}

Component({
  properties: {
    visible: { type: Boolean, value: false },
    payload: { type: Object, value: {} },
    fetchItems: { type: Boolean, value: false },
  },

  data: {
    closing: false,
    format: "pdf" as "pdf" | "image",
    template: "luminous" as ExportTemplateId,
    includeItems: true,
    exporting: false,
    error: "",
    exportedImagePath: "",
    canvasWidth: LOGICAL_WIDTH,
    canvasHeight: 960,
  },

  observers: {
    visible(val: boolean) {
      if (val) {
        this.setData({ closing: false, error: "", exportedImagePath: "" });
      }
    },
  },

  lifetimes: {
    detached() {
      clearTimeout(this.closeTimer);
    },
  },

  methods: {
    noop() {},

    close() {
      if (this.data.exporting || this.data.closing) return;
      this.setData({ closing: true });
      this.closeTimer = setTimeout(() => {
        this.setData({ closing: false });
        this.triggerEvent("close");
      }, 160);
    },

    setFormat(event: { currentTarget: { dataset: { format: "pdf" | "image" } } }) {
      this.setData({ format: event.currentTarget.dataset.format, error: "", exportedImagePath: "" });
    },

    setTemplate(event: { currentTarget: { dataset: { id: ExportTemplateId } } }) {
      this.setData({ template: event.currentTarget.dataset.id, error: "", exportedImagePath: "" });
    },

    toggleIncludeItems() {
      if (this.data.exporting) return;
      this.setData({ includeItems: !this.data.includeItems, exportedImagePath: "" });
    },

    async startExport() {
      if (this.data.exporting) return;
      const base = this.properties.payload as ExportSummaryPayload;
      if (!base || !base.start) {
        this.setData({ error: "当前暂无可导出的统计数据" });
        return;
      }

      this.setData({ exporting: true, error: "", exportedImagePath: "" });
      try {
        const data: ExportSummaryPayload = {
          ...base,
          items: this.data.includeItems ? (base.items || []) : [],
        };
        const logicalH = measureExportHeight(this.data.template, data);
        await new Promise<void>((resolve) => {
          this.setData({ canvasWidth: LOGICAL_WIDTH, canvasHeight: logicalH }, () => resolve());
        });

        const canvasNode = await new Promise<WechatMiniprogram.Canvas>((resolve, reject) => {
          this.createSelectorQuery()
            .select("#exportCanvas")
            .fields({ node: true, size: true })
            .exec((res) => {
              const node = res && res[0] && res[0].node;
              if (node) resolve(node);
              else reject(new Error("画布初始化失败，请重试"));
            });
        });

        const pixelW = LOGICAL_WIDTH * EXPORT_SCALE;
        const pixelH = logicalH * EXPORT_SCALE;
        canvasNode.width = pixelW;
        canvasNode.height = pixelH;
        const ctx = canvasNode.getContext("2d");
        ctx.save();
        ctx.scale(EXPORT_SCALE, EXPORT_SCALE);
        renderExportTemplate(ctx, this.data.template, data, LOGICAL_WIDTH, logicalH);
        ctx.restore();

        const isPdf = this.data.format === "pdf";
        const tempFilePath = await new Promise<string>((resolve, reject) => {
          wx.canvasToTempFilePath({
            canvas: canvasNode,
            x: 0,
            y: 0,
            width: LOGICAL_WIDTH,
            height: logicalH,
            destWidth: pixelW,
            destHeight: pixelH,
            fileType: isPdf ? "jpg" : "png",
            quality: isPdf ? 0.92 : 1,
            success: (res) => resolve(res.tempFilePath),
            fail: () => reject(new Error("生成导出文件失败，请重试")),
          }, this);
        });

        if (isPdf) {
          const fs = wx.getFileSystemManager();
          const jpegBuffer = fs.readFileSync(tempFilePath) as ArrayBuffer;
          const pdfBuffer = buildPdfFromJpeg(jpegBuffer, pixelW, pixelH);
          const safeName = sanitizeFileSegment(data.ledgerName) + "_" + data.start + "_" + data.end;
          const pdfPath = `${wx.env.USER_DATA_PATH}/账单总结_${safeName}.pdf`;
          fs.writeFileSync(pdfPath, pdfBuffer);
          await new Promise<void>((resolve, reject) => {
            wx.openDocument({
              filePath: pdfPath,
              fileType: "pdf",
              showMenu: true,
              success: () => resolve(),
              fail: () => reject(new Error("无法打开 PDF 预览，请尝试导出图片格式")),
            });
          });
        } else {
          this.setData({ exportedImagePath: tempFilePath });
          wx.showToast({ title: "图片已生成，可预览或保存", icon: "none" });
        }
      } catch (error) {
        this.setData({ error: error instanceof Error ? error.message : "导出失败，请重试" });
      } finally {
        this.setData({ exporting: false });
      }
    },

    previewImage() {
      const path = this.data.exportedImagePath;
      if (!path) return;
      wx.previewImage({ current: path, urls: [path] });
    },

    saveImageToAlbum() {
      const path = this.data.exportedImagePath;
      if (!path) return;
      wx.saveImageToPhotosAlbum({
        filePath: path,
        success() {
          wx.showToast({ title: "已保存到系统相册", icon: "success" });
        },
        fail(err) {
          if (err && err.errMsg && err.errMsg.indexOf("auth deny") !== -1) {
            wx.showModal({
              title: "需要相册权限",
              content: "请在设置中允许保存到相册，或点击「预览 / 转发」长按保存。",
              confirmText: "去设置",
              success(res) {
                if (res.confirm) wx.openSetting();
              },
            });
          } else {
            wx.showToast({ title: "保存取消或失败", icon: "none" });
          }
        },
      });
    },
  },
});
