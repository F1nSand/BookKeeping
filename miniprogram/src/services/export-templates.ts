export type ExportTemplateId = "luminous" | "editorial" | "poster";

export interface ExportSummaryPayload {
  ledgerName: string;
  ledgerKind: "personal" | "shared";
  memberCount: number;
  modeLabel: string;
  start: string;
  end: string;
  filterSummary: string;
  net: string;
  raw: string;
  excluded: string;
  average: string;
  count: number;
  days: { date: string; amount: string; height: number; label: string; count: number }[];
  categories: { category_name: string; amount: string; percent: string; color: string }[];
  tags: { tag_name: string; amount: string; count: number }[];
  members: { nickname: string; amount: string; percent: string; count: number; color: string }[];
  items: { category: string; amount: string; time: string; note: string; creator?: string }[];
  generatedAt: string;
}

const FONT_SANS = '-apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif';

function roundRectPath(ctx: WechatMiniprogram.CanvasContext, x: number, y: number, w: number, h: number, r: number) {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}

function fillRoundRect(ctx: WechatMiniprogram.CanvasContext, x: number, y: number, w: number, h: number, r: number, fill: string | CanvasGradient) {
  roundRectPath(ctx, x, y, w, h, r);
  ctx.fillStyle = fill;
  ctx.fill();
}

function strokeRoundRect(ctx: WechatMiniprogram.CanvasContext, x: number, y: number, w: number, h: number, r: number, stroke: string, lineWidth = 1) {
  roundRectPath(ctx, x, y, w, h, r);
  ctx.strokeStyle = stroke;
  ctx.lineWidth = lineWidth;
  ctx.stroke();
}

function drawFourColorBar(ctx: WechatMiniprogram.CanvasContext, x: number, y: number, w: number, h: number) {
  const cols = ["#4285F4", "#34A853", "#FBBC04", "#EA4335"];
  const seg = w / cols.length;
  for (let i = 0; i < cols.length; i++) {
    ctx.fillStyle = cols[i];
    ctx.fillRect(x + i * seg, y, seg + 0.5, h);
  }
}

function clipText(text: string, maxChars: number): string {
  const chars = Array.from(text || "");
  return chars.length > maxChars ? chars.slice(0, maxChars - 1).join("") + "…" : text;
}

function drawDonut(
  ctx: WechatMiniprogram.CanvasContext,
  cx: number, cy: number, outerR: number, innerR: number,
  categories: ExportSummaryPayload["categories"],
  holeFill: string,
) {
  let startAngle = -Math.PI / 2;
  const totalPct = categories.reduce((sum, item) => sum + Math.max(0, Number(item.percent) || 0), 0) || 100;
  for (const cat of categories) {
    const slice = ((Number(cat.percent) || 0) / totalPct) * Math.PI * 2;
    if (slice <= 0) continue;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.arc(cx, cy, outerR, startAngle, startAngle + slice);
    ctx.closePath();
    ctx.fillStyle = cat.color;
    ctx.fill();
    startAngle += slice;
  }
  ctx.beginPath();
  ctx.arc(cx, cy, innerR, 0, Math.PI * 2);
  ctx.fillStyle = holeFill;
  ctx.fill();
}

export function measureExportHeight(template: ExportTemplateId, data: ExportSummaryPayload): number {
  const cats = Math.min(data.categories.length, 8);
  const members = Math.min(data.members.length, 6);
  const tags = Math.min(data.tags.length, 8);
  const items = Math.min(data.items.length, 15);

  if (template === "editorial") {
    let h = 300; // Header + KPI table
    h += cats ? 72 + cats * 44 : 76;
    if (members) h += 72 + members * 42;
    if (tags) h += 64 + Math.ceil(tags / 2) * 38;
    if (items) h += 72 + items * 48;
    return Math.max(820, h + 90);
  }

  if (template === "poster") {
    let h = 470; // Top poster aurora hero + highlight pills
    h += cats ? 160 + cats * 46 : 90;
    if (members) h += 78 + members * 46;
    if (tags) h += 78 + Math.ceil(tags / 2) * 42;
    if (items) h += 82 + items * 52;
    return Math.max(920, h + 100);
  }

  // Default: luminous
  let h = 390; // Top bar + hero card
  h += 210; // Daily trend bar card
  h += cats ? 104 + cats * 50 : 96;
  if (members) h += 84 + members * 48;
  if (tags) h += 82 + Math.ceil(tags / 2) * 42;
  if (items) h += 86 + items * 52;
  return Math.max(900, h + 96);
}

export function renderExportTemplate(
  ctx: WechatMiniprogram.CanvasContext,
  template: ExportTemplateId,
  data: ExportSummaryPayload,
  width: number,
  height: number,
) {
  if (template === "editorial") {
    drawEditorial(ctx, data, width, height);
  } else if (template === "poster") {
    drawPoster(ctx, data, width, height);
  } else {
    drawLuminous(ctx, data, width, height);
  }
}

/* =========================================================================
   Template 1: Luminous Card (Google Material You + Aurora Hero)
   ========================================================================= */
function drawLuminous(ctx: WechatMiniprogram.CanvasContext, data: ExportSummaryPayload, w: number, h: number) {
  const pad = 34;
  const cw = w - pad * 2;

  // Background
  ctx.fillStyle = "#F8FAFD";
  ctx.fillRect(0, 0, w, h);
  drawFourColorBar(ctx, 0, 0, w, 6);

  // Header brand line
  let y = 38;
  const dots = ["#4285F4", "#EA4335", "#FBBC04", "#34A853"];
  for (let i = 0; i < dots.length; i++) {
    ctx.beginPath();
    ctx.arc(pad + 6 + i * 16, y + 6, 5, 0, Math.PI * 2);
    ctx.fillStyle = dots[i];
    ctx.fill();
  }
  ctx.fillStyle = "#444746";
  ctx.font = `600 18px ${FONT_SANS}`;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText("快速记账助手 · 账单总结报告", pad + 72, y + 6);

  ctx.fillStyle = "#747775";
  ctx.font = `500 15px ${FONT_SANS}`;
  ctx.textAlign = "right";
  ctx.fillText(data.modeLabel, w - pad, y + 6);

  // Hero Aurora Card
  y = 74;
  const heroH = 264;
  ctx.save();
  roundRectPath(ctx, pad, y, cw, heroH, 28);
  ctx.clip();
  const grad = ctx.createLinearGradient(pad, y, pad + cw, y + heroH);
  grad.addColorStop(0, "#0B57D0");
  grad.addColorStop(0.55, "#1A73E8");
  grad.addColorStop(1, "#2E8B78");
  ctx.fillStyle = grad;
  ctx.fillRect(pad, y, cw, heroH);

  // Soft Google aurora radial accents
  const orb1 = ctx.createRadialGradient(pad + cw * 0.86, y + 36, 10, pad + cw * 0.86, y + 36, 180);
  orb1.addColorStop(0, "rgba(52, 168, 83, 0.55)");
  orb1.addColorStop(1, "rgba(52, 168, 83, 0)");
  ctx.fillStyle = orb1;
  ctx.fillRect(pad, y, cw, heroH);

  const orb2 = ctx.createRadialGradient(pad + cw * 0.18, y + heroH, 10, pad + cw * 0.18, y + heroH, 170);
  orb2.addColorStop(0, "rgba(138, 180, 248, 0.45)");
  orb2.addColorStop(1, "rgba(138, 180, 248, 0)");
  ctx.fillStyle = orb2;
  ctx.fillRect(pad, y, cw, heroH);
  ctx.restore();

  // Hero Content
  const ledgerBadge = data.ledgerKind === "shared"
    ? `${data.ledgerName} · ${data.memberCount}人共享`
    : data.ledgerName;
  fillRoundRect(ctx, pad + 26, y + 24, Math.min(cw - 190, 22 + ledgerBadge.length * 14), 32, 16, "rgba(255,255,255,0.18)");
  ctx.fillStyle = "#FFFFFF";
  ctx.font = `600 15px ${FONT_SANS}`;
  ctx.textAlign = "left";
  ctx.fillText(clipText(ledgerBadge, 18), pad + 40, y + 40);

  ctx.fillStyle = "rgba(255,255,255,0.88)";
  ctx.font = `500 15px ${FONT_SANS}`;
  ctx.textAlign = "right";
  ctx.fillText(`${data.start} 至 ${data.end}`, pad + cw - 26, y + 40);

  ctx.textAlign = "left";
  ctx.fillStyle = "rgba(255,255,255,0.82)";
  ctx.font = `500 15px ${FONT_SANS}`;
  ctx.fillText("排除后可控支出", pad + 28, y + 84);

  ctx.fillStyle = "#FFFFFF";
  ctx.font = `700 46px ${FONT_SANS}`;
  ctx.fillText(`¥${data.net}`, pad + 26, y + 132);

  // 4 KPI Glass Cells
  const kpis = [
    ["原始支出", `¥${data.raw}`],
    ["已排除", `¥${data.excluded}`],
    ["日均支出", `¥${data.average}`],
    ["账单笔数", `${data.count} 笔`],
  ];
  const cellGap = 10;
  const cellW = (cw - 52 - cellGap * 3) / 4;
  const cellY = y + 178;
  for (let i = 0; i < kpis.length; i++) {
    const cx = pad + 26 + i * (cellW + cellGap);
    fillRoundRect(ctx, cx, cellY, cellW, 62, 14, "rgba(255,255,255,0.15)");
    ctx.fillStyle = "rgba(255,255,255,0.82)";
    ctx.font = `500 13px ${FONT_SANS}`;
    ctx.fillText(kpis[i][0], cx + 12, cellY + 21);
    ctx.fillStyle = "#FFFFFF";
    ctx.font = `700 17px ${FONT_SANS}`;
    ctx.fillText(kpis[i][1], cx + 12, cellY + 45);
  }

  y += heroH + 20;

  // Daily Bar Chart Card
  const chartCardH = 186;
  fillRoundRect(ctx, pad, y, cw, chartCardH, 24, "#FFFFFF");
  strokeRoundRect(ctx, pad, y, cw, chartCardH, 24, "rgba(68,71,70,0.10)", 1);
  ctx.fillStyle = "#1F1F1F";
  ctx.font = `700 19px ${FONT_SANS}`;
  ctx.fillText("每日支出趋势", pad + 24, y + 32);
  if (data.filterSummary) {
    ctx.fillStyle = "#747775";
    ctx.font = `500 13px ${FONT_SANS}`;
    ctx.textAlign = "right";
    ctx.fillText(clipText(data.filterSummary, 28), pad + cw - 24, y + 32);
    ctx.textAlign = "left";
  }

  const barBaseY = y + 148;
  const barMaxH = 84;
  const days = data.days.length ? data.days : [];
  if (days.length) {
    const plotX = pad + 24;
    const plotW = cw - 48;
    const step = plotW / days.length;
    const barW = Math.max(4, Math.min(26, step * 0.6));
    ctx.strokeStyle = "#E8EEF8";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(plotX, barBaseY + 1);
    ctx.lineTo(plotX + plotW, barBaseY + 1);
    ctx.stroke();

    for (let i = 0; i < days.length; i++) {
      const d = days[i];
      const bx = plotX + i * step + (step - barW) / 2;
      const bh = d.count ? Math.max(6, (d.height / 100) * barMaxH) : 4;
      fillRoundRect(ctx, bx, barBaseY - bh, barW, bh, 4, d.count ? "#1A73E8" : "#E4EAF3");
      if (d.label) {
        ctx.fillStyle = "#747775";
        ctx.font = `500 12px ${FONT_SANS}`;
        ctx.textAlign = "center";
        ctx.fillText(d.label, bx + barW / 2, barBaseY + 18);
      }
    }
    ctx.textAlign = "left";
  }
  y += chartCardH + 18;

  // Category Breakdown Card
  const cats = data.categories.slice(0, 8);
  const catCardH = cats.length ? 78 + cats.length * 50 : 88;
  fillRoundRect(ctx, pad, y, cw, catCardH, 24, "#FFFFFF");
  strokeRoundRect(ctx, pad, y, cw, catCardH, 24, "rgba(68,71,70,0.10)", 1);
  ctx.fillStyle = "#1F1F1F";
  ctx.font = `700 19px ${FONT_SANS}`;
  ctx.fillText("分类占比", pad + 24, y + 32);

  if (!cats.length) {
    ctx.fillStyle = "#747775";
    ctx.font = `500 15px ${FONT_SANS}`;
    ctx.fillText("该周期内暂无符合条件的分类支出", pad + 24, y + 64);
  } else {
    let cy = y + 66;
    for (const c of cats) {
      ctx.beginPath();
      ctx.arc(pad + 30, cy + 4, 6, 0, Math.PI * 2);
      ctx.fillStyle = c.color;
      ctx.fill();

      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 16px ${FONT_SANS}`;
      ctx.fillText(clipText(c.category_name, 10), pad + 44, cy + 4);

      ctx.fillStyle = "#747775";
      ctx.font = `500 14px ${FONT_SANS}`;
      ctx.fillText(`${c.percent}%`, pad + 190, cy + 4);

      ctx.fillStyle = "#1F1F1F";
      ctx.font = `700 16px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`¥${c.amount}`, pad + cw - 24, cy + 4);
      ctx.textAlign = "left";

      // Progress bar
      const barX = pad + 24;
      const barFullW = cw - 48;
      fillRoundRect(ctx, barX, cy + 20, barFullW, 7, 3.5, "#EDF2FA");
      const fillW = Math.max(8, (Math.min(100, Number(c.percent) || 0) / 100) * barFullW);
      fillRoundRect(ctx, barX, cy + 20, fillW, 7, 3.5, c.color);
      cy += 50;
    }
  }
  y += catCardH + 18;

  // Shared Ledger Member Breakdown Card
  const members = data.members.slice(0, 6);
  if (members.length) {
    const mCardH = 74 + members.length * 48;
    fillRoundRect(ctx, pad, y, cw, mCardH, 24, "#FFFFFF");
    strokeRoundRect(ctx, pad, y, cw, mCardH, 24, "rgba(68,71,70,0.10)", 1);
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 19px ${FONT_SANS}`;
    ctx.fillText("成员支出分布", pad + 24, y + 32);

    let my = y + 66;
    for (const m of members) {
      ctx.beginPath();
      ctx.arc(pad + 30, my + 4, 6, 0, Math.PI * 2);
      ctx.fillStyle = m.color;
      ctx.fill();
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 16px ${FONT_SANS}`;
      ctx.fillText(`${clipText(m.nickname, 10)} (${m.count}笔)`, pad + 44, my + 4);
      ctx.textAlign = "right";
      ctx.fillText(`${m.percent}%  ·  ¥${m.amount}`, pad + cw - 24, my + 4);
      ctx.textAlign = "left";

      const barFullW = cw - 48;
      fillRoundRect(ctx, pad + 24, my + 20, barFullW, 6, 3, "#EDF2FA");
      fillRoundRect(ctx, pad + 24, my + 20, Math.max(8, (Math.min(100, Number(m.percent) || 0) / 100) * barFullW), 6, 3, m.color);
      my += 48;
    }
    y += mCardH + 18;
  }

  // Tags Card
  const tags = data.tags.slice(0, 8);
  if (tags.length) {
    const tRows = Math.ceil(tags.length / 2);
    const tCardH = 68 + tRows * 42;
    fillRoundRect(ctx, pad, y, cw, tCardH, 24, "#FFFFFF");
    strokeRoundRect(ctx, pad, y, cw, tCardH, 24, "rgba(68,71,70,0.10)", 1);
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 19px ${FONT_SANS}`;
    ctx.fillText("标签排行", pad + 24, y + 32);

    const colW = (cw - 60) / 2;
    for (let i = 0; i < tags.length; i++) {
      const col = i % 2;
      const row = Math.floor(i / 2);
      const tx = pad + 24 + col * (colW + 12);
      const ty = y + 58 + row * 42;
      fillRoundRect(ctx, tx, ty, colW, 32, 16, "#E6F4EA");
      ctx.fillStyle = "#137333";
      ctx.font = `600 14px ${FONT_SANS}`;
      ctx.fillText(clipText("#" + tags[i].tag_name, 10), tx + 14, ty + 16);
      ctx.textAlign = "right";
      ctx.fillText(`¥${tags[i].amount}`, tx + colW - 14, ty + 16);
      ctx.textAlign = "left";
    }
    y += tCardH + 18;
  }

  // Optional Expense Items Summary
  const items = data.items.slice(0, 15);
  if (items.length) {
    const iCardH = 72 + items.length * 52;
    fillRoundRect(ctx, pad, y, cw, iCardH, 24, "#FFFFFF");
    strokeRoundRect(ctx, pad, y, cw, iCardH, 24, "rgba(68,71,70,0.10)", 1);
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 19px ${FONT_SANS}`;
    ctx.fillText(`主要账单摘要（前 ${items.length} 笔）`, pad + 24, y + 32);

    let iy = y + 66;
    for (const it of items) {
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 15px ${FONT_SANS}`;
      const label = it.creator ? `${it.category} · ${it.creator}` : it.category;
      ctx.fillText(clipText(label, 18), pad + 24, iy);
      ctx.fillStyle = "#747775";
      ctx.font = `400 13px ${FONT_SANS}`;
      ctx.fillText(clipText(it.time + (it.note ? " · " + it.note : ""), 32), pad + 24, iy + 20);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `700 16px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`¥${it.amount}`, pad + cw - 24, iy + 8);
      ctx.textAlign = "left";
      ctx.fillStyle = "#EDF2FA";
      ctx.fillRect(pad + 24, iy + 36, cw - 48, 1);
      iy += 52;
    }
    y += iCardH + 18;
  }

  // Footer
  ctx.fillStyle = "#747775";
  ctx.font = `500 13px ${FONT_SANS}`;
  ctx.textAlign = "center";
  ctx.fillText(`由「快速记账助手」生成 · ${data.generatedAt}`, w / 2, h - 32);
  ctx.textAlign = "left";
}

/* =========================================================================
   Template 2: Editorial Sheet (Google Docs / Sheets Crisp Print Statement)
   ========================================================================= */
function drawEditorial(ctx: WechatMiniprogram.CanvasContext, data: ExportSummaryPayload, w: number, h: number) {
  const pad = 40;
  const cw = w - pad * 2;

  ctx.fillStyle = "#FFFFFF";
  ctx.fillRect(0, 0, w, h);
  drawFourColorBar(ctx, 0, 0, w, 8);

  let y = 44;
  ctx.fillStyle = "#1A73E8";
  ctx.font = `700 14px ${FONT_SANS}`;
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  ctx.fillText("FINANCIAL SUMMARY · 极简账单报表", pad, y);

  y += 32;
  ctx.fillStyle = "#1F1F1F";
  ctx.font = `700 30px ${FONT_SANS}`;
  ctx.fillText(clipText(`${data.ledgerName} · ${data.modeLabel}`, 20), pad, y);

  y += 28;
  ctx.fillStyle = "#5F6368";
  ctx.font = `500 15px ${FONT_SANS}`;
  ctx.fillText(`统计周期：${data.start} 至 ${data.end}${data.filterSummary ? "  |  " + clipText(data.filterSummary, 24) : ""}`, pad, y);

  // Crisp Divider
  y += 24;
  ctx.fillStyle = "#1F1F1F";
  ctx.fillRect(pad, y, cw, 2);

  // Structured KPI Row
  y += 24;
  const kpis = [
    ["可控支出（净额）", `¥${data.net}`, "#1A73E8"],
    ["原始支出", `¥${data.raw}`, "#1F1F1F"],
    ["已排除支出", `¥${data.excluded}`, "#5F6368"],
    ["日均 / 笔数", `¥${data.average} · ${data.count}笔`, "#137333"],
  ];
  const kw = cw / 2;
  for (let i = 0; i < kpis.length; i++) {
    const col = i % 2;
    const row = Math.floor(i / 2);
    const kx = pad + col * kw;
    const ky = y + row * 68;
    ctx.fillStyle = "#747775";
    ctx.font = `500 13px ${FONT_SANS}`;
    ctx.fillText(kpis[i][0], kx, ky);
    ctx.fillStyle = kpis[i][2];
    ctx.font = `700 24px ${FONT_SANS}`;
    ctx.fillText(kpis[i][1], kx, ky + 28);
  }

  y += 144;
  ctx.fillStyle = "#E0E3E7";
  ctx.fillRect(pad, y, cw, 1);
  y += 28;

  // Categories Table
  ctx.fillStyle = "#1F1F1F";
  ctx.font = `700 18px ${FONT_SANS}`;
  ctx.fillText("一、分类支出明细", pad, y);
  y += 32;
  const cats = data.categories.slice(0, 8);
  if (!cats.length) {
    ctx.fillStyle = "#747775";
    ctx.font = `400 15px ${FONT_SANS}`;
    ctx.fillText("暂无分类支出记录", pad, y);
    y += 36;
  } else {
    for (const c of cats) {
      ctx.fillStyle = c.color;
      ctx.fillRect(pad, y - 6, 10, 10);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 15px ${FONT_SANS}`;
      ctx.fillText(clipText(c.category_name, 12), pad + 20, y);

      fillRoundRect(ctx, pad + 185, y - 4, 210, 8, 4, "#F0F4F9");
      fillRoundRect(ctx, pad + 185, y - 4, Math.max(6, (Math.min(100, Number(c.percent) || 0) / 100) * 210), 8, 4, c.color);

      ctx.fillStyle = "#5F6368";
      ctx.font = `500 14px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`${c.percent}%`, pad + 458, y);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `700 15px ${FONT_SANS}`;
      ctx.fillText(`¥${c.amount}`, pad + cw, y);
      ctx.textAlign = "left";

      ctx.fillStyle = "#F0F4F9";
      ctx.fillRect(pad, y + 20, cw, 1);
      y += 44;
    }
  }

  // Members Table
  const members = data.members.slice(0, 6);
  if (members.length) {
    y += 16;
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 18px ${FONT_SANS}`;
    ctx.fillText("二、共享成员贡献", pad, y);
    y += 32;
    for (const m of members) {
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 15px ${FONT_SANS}`;
      ctx.fillText(clipText(m.nickname, 12), pad, y);
      ctx.fillStyle = "#5F6368";
      ctx.font = `400 14px ${FONT_SANS}`;
      ctx.fillText(`${m.count} 笔 · ${m.percent}%`, pad + 220, y);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `700 15px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`¥${m.amount}`, pad + cw, y);
      ctx.textAlign = "left";
      ctx.fillStyle = "#F0F4F9";
      ctx.fillRect(pad, y + 19, cw, 1);
      y += 42;
    }
  }

  // Tags
  const tags = data.tags.slice(0, 8);
  if (tags.length) {
    y += 16;
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 18px ${FONT_SANS}`;
    ctx.fillText("标签汇总", pad, y);
    y += 30;
    const half = cw / 2;
    for (let i = 0; i < tags.length; i++) {
      const col = i % 2;
      const row = Math.floor(i / 2);
      const tx = pad + col * half;
      const ty = y + row * 38;
      ctx.fillStyle = "#137333";
      ctx.font = `600 14px ${FONT_SANS}`;
      ctx.fillText(clipText("#" + tags[i].tag_name, 12), tx, ty);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 14px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`¥${tags[i].amount}`, tx + half - 24, ty);
      ctx.textAlign = "left";
    }
    y += Math.ceil(tags.length / 2) * 38 + 12;
  }

  // Items
  const items = data.items.slice(0, 15);
  if (items.length) {
    y += 14;
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 18px ${FONT_SANS}`;
    ctx.fillText(`账单明细（前 ${items.length} 笔）`, pad, y);
    y += 30;
    for (const it of items) {
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 14px ${FONT_SANS}`;
      ctx.fillText(clipText(it.category + (it.creator ? ` (${it.creator})` : ""), 16), pad, y);
      ctx.fillStyle = "#747775";
      ctx.font = `400 13px ${FONT_SANS}`;
      ctx.fillText(clipText(it.time + (it.note ? " · " + it.note : ""), 32), pad, y + 18);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `700 15px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`¥${it.amount}`, pad + cw, y + 8);
      ctx.textAlign = "left";
      ctx.fillStyle = "#F0F4F9";
      ctx.fillRect(pad, y + 32, cw, 1);
      y += 48;
    }
  }

  ctx.fillStyle = "#9AA0A6";
  ctx.font = `400 13px ${FONT_SANS}`;
  ctx.textAlign = "center";
  ctx.fillText(`快速记账助手 · 导出时间 ${data.generatedAt}`, w / 2, h - 30);
  ctx.textAlign = "left";
}

/* =========================================================================
   Template 3: Aurora Poster (Shareable Visual Card + Prominent Donut)
   ========================================================================= */
function drawPoster(ctx: WechatMiniprogram.CanvasContext, data: ExportSummaryPayload, w: number, h: number) {
  const pad = 34;
  const cw = w - pad * 2;

  const bg = ctx.createLinearGradient(0, 0, w, h);
  bg.addColorStop(0, "#EEF4FF");
  bg.addColorStop(0.45, "#F8FAFD");
  bg.addColorStop(1, "#F2FAF5");
  ctx.fillStyle = bg;
  ctx.fillRect(0, 0, w, h);

  // Soft pastel corner blobs
  const b1 = ctx.createRadialGradient(w - 60, 80, 10, w - 60, 80, 220);
  b1.addColorStop(0, "rgba(66, 133, 244, 0.22)");
  b1.addColorStop(1, "rgba(66, 133, 244, 0)");
  ctx.fillStyle = b1;
  ctx.fillRect(0, 0, w, 400);

  const b2 = ctx.createRadialGradient(80, 260, 10, 80, 260, 200);
  b2.addColorStop(0, "rgba(52, 168, 83, 0.16)");
  b2.addColorStop(1, "rgba(52, 168, 83, 0)");
  ctx.fillStyle = b2;
  ctx.fillRect(0, 0, w, 500);

  // Centered Poster Header
  let y = 46;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  fillRoundRect(ctx, w / 2 - 110, y - 16, 220, 32, 16, "#FFFFFF");
  ctx.fillStyle = "#1A73E8";
  ctx.font = `700 14px ${FONT_SANS}`;
  ctx.fillText(`${data.ledgerName} · ${data.modeLabel}`, w / 2, y);

  y += 42;
  ctx.fillStyle = "#5F6368";
  ctx.font = `500 15px ${FONT_SANS}`;
  ctx.fillText(`${data.start} 至 ${data.end}`, w / 2, y);

  // Main Highlight White Card
  y += 28;
  const heroH = 290;
  fillRoundRect(ctx, pad, y, cw, heroH, 32, "#FFFFFF");
  strokeRoundRect(ctx, pad, y, cw, heroH, 32, "rgba(26,115,232,0.12)", 1.5);
  drawFourColorBar(ctx, pad + 36, y, cw - 72, 6);

  ctx.fillStyle = "#747775";
  ctx.font = `600 15px ${FONT_SANS}`;
  ctx.fillText("本期可控支出", w / 2, y + 48);

  ctx.fillStyle = "#1A73E8";
  ctx.font = `700 54px ${FONT_SANS}`;
  ctx.fillText(`¥${data.net}`, w / 2, y + 106);

  const topCat = data.categories[0];
  const pills = [
    ["原始支出", `¥${data.raw}`, "#EDF2FA", "#0B57D0"],
    ["日均支出", `¥${data.average}`, "#E6F4EA", "#137333"],
    ["最大分类", topCat ? `${clipText(topCat.category_name, 5)} ${topCat.percent}%` : "暂无", "#FEF7E0", "#B06000"],
  ];
  const pw = (cw - 64 - 20) / 3;
  for (let i = 0; i < pills.length; i++) {
    const px = pad + 32 + i * (pw + 10);
    const py = y + 170;
    fillRoundRect(ctx, px, py, pw, 84, 20, pills[i][2]);
    ctx.fillStyle = "#5F6368";
    ctx.font = `500 13px ${FONT_SANS}`;
    ctx.fillText(pills[i][0], px + pw / 2, py + 28);
    ctx.fillStyle = pills[i][3];
    ctx.font = `700 17px ${FONT_SANS}`;
    ctx.fillText(pills[i][1], px + pw / 2, py + 56);
  }

  y += heroH + 22;
  ctx.textAlign = "left";

  // Donut + Categories Card
  const cats = data.categories.slice(0, 8);
  const catH = cats.length ? 150 + cats.length * 46 : 90;
  fillRoundRect(ctx, pad, y, cw, catH, 28, "#FFFFFF");
  strokeRoundRect(ctx, pad, y, cw, catH, 28, "rgba(68,71,70,0.08)", 1);
  ctx.fillStyle = "#1F1F1F";
  ctx.font = `700 19px ${FONT_SANS}`;
  ctx.fillText("支出结构", pad + 26, y + 34);

  if (cats.length) {
    const donutX = pad + 92;
    const donutY = y + 104;
    drawDonut(ctx, donutX, donutY, 54, 33, cats, "#FFFFFF");
    ctx.textAlign = "center";
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 18px ${FONT_SANS}`;
    ctx.fillText(`${cats.length}类`, donutX, donutY);
    ctx.textAlign = "left";

    // Right side quick insight next to donut
    ctx.fillStyle = "#444746";
    ctx.font = `600 16px ${FONT_SANS}`;
    ctx.fillText(`共记录 ${data.count} 笔支出`, pad + 174, donutY - 14);
    ctx.fillStyle = "#747775";
    ctx.font = `500 14px ${FONT_SANS}`;
    ctx.fillText(`已排除支出 ¥${data.excluded}`, pad + 174, donutY + 16);

    let cy = y + 178;
    for (const c of cats) {
      ctx.beginPath();
      ctx.arc(pad + 32, cy, 6, 0, Math.PI * 2);
      ctx.fillStyle = c.color;
      ctx.fill();
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 15px ${FONT_SANS}`;
      ctx.fillText(clipText(c.category_name, 10), pad + 48, cy);
      ctx.fillStyle = "#747775";
      ctx.font = `500 14px ${FONT_SANS}`;
      ctx.fillText(`${c.percent}%`, pad + 210, cy);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `700 16px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`¥${c.amount}`, pad + cw - 26, cy);
      ctx.textAlign = "left";
      cy += 46;
    }
  } else {
    ctx.fillStyle = "#747775";
    ctx.font = `500 15px ${FONT_SANS}`;
    ctx.fillText("暂无支出数据", pad + 26, y + 66);
  }
  y += catH + 18;

  // Members Card
  const members = data.members.slice(0, 6);
  if (members.length) {
    const mH = 70 + members.length * 46;
    fillRoundRect(ctx, pad, y, cw, mH, 28, "#FFFFFF");
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 19px ${FONT_SANS}`;
    ctx.fillText("成员支出", pad + 26, y + 32);
    let my = y + 68;
    for (const m of members) {
      ctx.beginPath();
      ctx.arc(pad + 32, my, 6, 0, Math.PI * 2);
      ctx.fillStyle = m.color;
      ctx.fill();
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 15px ${FONT_SANS}`;
      ctx.fillText(`${clipText(m.nickname, 10)} · ${m.count}笔`, pad + 48, my);
      ctx.textAlign = "right";
      ctx.fillText(`${m.percent}%  ¥${m.amount}`, pad + cw - 26, my);
      ctx.textAlign = "left";
      my += 46;
    }
    y += mH + 18;
  }

  // Tags Card
  const tags = data.tags.slice(0, 8);
  if (tags.length) {
    const tH = 68 + Math.ceil(tags.length / 2) * 42;
    fillRoundRect(ctx, pad, y, cw, tH, 28, "#FFFFFF");
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 19px ${FONT_SANS}`;
    ctx.fillText("热门标签", pad + 26, y + 32);
    const colW = (cw - 64) / 2;
    for (let i = 0; i < tags.length; i++) {
      const col = i % 2;
      const row = Math.floor(i / 2);
      const tx = pad + 26 + col * (colW + 12);
      const ty = y + 58 + row * 42;
      fillRoundRect(ctx, tx, ty, colW, 32, 16, "#EDF2FA");
      ctx.fillStyle = "#0B57D0";
      ctx.font = `600 14px ${FONT_SANS}`;
      ctx.fillText(clipText("#" + tags[i].tag_name, 10), tx + 14, ty + 16);
      ctx.textAlign = "right";
      ctx.fillText(`¥${tags[i].amount}`, tx + colW - 14, ty + 16);
      ctx.textAlign = "left";
    }
    y += tH + 18;
  }

  // Items
  const items = data.items.slice(0, 15);
  if (items.length) {
    const iH = 70 + items.length * 52;
    fillRoundRect(ctx, pad, y, cw, iH, 28, "#FFFFFF");
    ctx.fillStyle = "#1F1F1F";
    ctx.font = `700 19px ${FONT_SANS}`;
    ctx.fillText(`账单摘要（前 ${items.length} 笔）`, pad + 26, y + 32);
    let iy = y + 66;
    for (const it of items) {
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `600 15px ${FONT_SANS}`;
      ctx.fillText(clipText(it.category + (it.creator ? ` · ${it.creator}` : ""), 18), pad + 26, iy);
      ctx.fillStyle = "#747775";
      ctx.font = `400 13px ${FONT_SANS}`;
      ctx.fillText(clipText(it.time + (it.note ? " · " + it.note : ""), 30), pad + 26, iy + 20);
      ctx.fillStyle = "#1F1F1F";
      ctx.font = `700 16px ${FONT_SANS}`;
      ctx.textAlign = "right";
      ctx.fillText(`¥${it.amount}`, pad + cw - 26, iy + 8);
      ctx.textAlign = "left";
      iy += 52;
    }
  }

  ctx.textAlign = "center";
  ctx.fillStyle = "#747775";
  ctx.font = `500 13px ${FONT_SANS}`;
  ctx.fillText(`快速记账助手 · ${data.generatedAt}`, w / 2, h - 34);
  ctx.textAlign = "left";
}
