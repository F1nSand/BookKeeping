# 小程序前端架构与规范

## 1. 运行与编译配置

- **无 npm / tsconfig / 构建脚本**：依赖微信开发者工具打开 `miniprogram/`，使用 `project.config.json` 中的 `"useCompilerPlugins": ["typescript"]` 直接编译 `miniprogram/src/`。
- **环境配置**：[config.ts](../miniprogram/src/config.ts)
  - `API_TRANSPORT.mode`：`"cloud"`（默认，走 `wx.cloud.callContainer`）或 `"local"`（走 `wx.request` 访问 `http://127.0.0.1:8000/api/v1`）。
  - `CLOUD_ENV_ID`：`"prod-bk-d2gie9nrs6dcfa622"`；`CLOUD_SERVICE`：`"quick-bookkeeping"`。
  - `API_STORAGE_NAMESPACE`：按模式与目标地址隔离为 `mysql8:cloud:<env>:<service>` 或 `mysql8:local:<url>`，防止云端与本地缓存/队列串扰。前缀是客户端持久化标识，迁移 PostgreSQL 时保持不变，避免丢失离线队列。
- **启用特性**：`lazyCodeLoading: "requiredComponents"`。

## 2. 页面与组件清单

| 类型 | 路径 | 职责与核心交互 |
| --- | --- | --- |
| Tab 1 | `pages/today/index` (~1085 行) | 今日记账工作台：快速记账、行内编辑（含乐观锁冲突提示）、左滑删除+3 秒撤销、离线队列重试/恢复草稿、退组草稿归档提示、内嵌历史月历 (`calendar.wxml`)、快速创建新标签、顶部账本切换器 |
| Tab 2 | `pages/statistics/index` (~560 行) | 支出统计：自然周/自然月切换、分类/包含标签/排除标签筛选、日趋势柱状图、分类环形图、标签排行、共享账本成员分摊 (`member_breakdown`)、下钻明细分页、导出报表入口 |
| Tab 3 | `pages/profile/index` (~284 行) | 我的：当前账本摘要、入口跳转（账本管理/加入账本/历史账单）、分类与标签管理 (`catalog.wxml`，非共享管理员只读限制)、服务诊断（调用 `/api/v1/health/ready`） |
| 页面 | `pages/ledgers/index` (~313 行) | 账本管理：列表/切换、创建共享账本、成员详情、改名、生成邀请码（支持 `onShareAppMessage` 分享至 `/pages/join/index?code=...`）、改角色、移人、退出账本 |
| 页面 | `pages/join/index` (~76 行) | 邀请加入：支持 URL `?code=` 自动预览或手动输入邀请码预览，确认加入并自动切换为当前账本 |
| 组件 | `components/ledger-switcher` | 底部账本切换弹层，展示各账本待同步笔数，提供跳转管理/创建/加入入口 |
| 组件 | `components/export-sheet` | 导出配置弹层，支持 PDF/PNG 两种格式、3 套 Canvas 2D 模板、可选是否附带明细，生成后调用 `wx.openDocument` 或 `wx.previewImage` / 保存相册 |

## 3. 服务层 (`miniprogram/src/services/`)

| 文件 | 职责 |
| --- | --- |
| `api.ts` | 封装 `request()` 与 `ApiError`，自动切换 `wx.cloud.callContainer` / `wx.request`，校验 `code === 0` |
| `session.ts` | `wx.login` 静默登录、单飞 `loginInFlight` 防并发登录、`qb_session:<ns>` 持久化、`authenticated()` 遇 401 自动重登重试 1 次并校验 `user.id` 未变更 |
| `cache.ts` | L1 内存 Map + L2 `wx.setStorageSync`（前缀 `qb_c:<ns>:`）、域级 `mutationVersion`（`ledger:<uid>:<lid>` / `ledgers:<uid>`）、TTL 新鲜度检查、LRU 淘汰（`qb_lru:<ns>:`）、`dedupInFlight()` 请求去重、`dataSignature()` 防冗余 `setData` |
| `ledgers.ts` | 账本列表缓存（TTL 60s）、当前选中账本、兼容旧后端 404 时回退虚拟个人账本 (`id: 0`)、`ledgerPath(ledgerId, suffix)` 路由拼接、邀请/成员 CRUD、`markLedgerRevoked()` |
| `ledger.ts` | 账单核心：旧版 V1/虚拟个人存储自动迁移 (`migrateLegacyPersonalStorage`)、离线队列持久化、退组草稿归档 (`qb_revoked_drafts`)、`batch-sync` 同步与回写快照顺序保护、编辑/删除/恢复、时区日期换算 |
| `catalog.ts` | 分类与标签拉取缓存（TTL 2min）、关键词搜索跳过写缓存、新增标签乐观更新缓存、`notifyCatalogMutated()` 失效版本号 |
| `history.ts` | 历史月历网格生成、跨 tab 打开请求标志、月历缓存（TTL 60s，LRU 保留 12 个月） |
| `export-templates.ts` | 零依赖 Canvas 2D 报表渲染器，支持 3 套模板：`luminous` / `editorial` / `poster` |
| `export-pdf.ts` | 零依赖 PDF 1.4 打包器，将导出 JPEG 字节流通过 `/Filter /DCTDecode` 封装为 A4 等宽自适应高度单页 PDF |

## 4. 关键状态流与缓存键规范

### 4.1 离线队列与同步安全性 (`ledger.ts`)
- **按 `(namespace, userId, ledgerId)` 隔离存储**：`qb_today_cache`、`qb_history_cache`、`qb_offline_queue`、`qb_draft_current`。
- **历史日缓存**：LRU 最多保留 14 天 (`day:<uid>:<lid>:<YYYY-MM-DD>`)。
- **同步顺序**：先 `POST /expenses/batch-sync`（每批最多 100 条），**先拉取并写入最新服务器快照**，再从本地队列剔除 `synced` 条目；期间若发生本地写操作（`snapshotVersions` 变化），跳过覆盖快照并返回 `{ more: true }`。
- **拒绝处理**：服务端单条返回 `40001`/`40401`/`40901` 时标记 `reason: "validation"` 停止自动重试，等待用户「恢复草稿」修正。
- **退组处理**：遇到 `40302`（或共享账本 `403/40301`）时，将该账本队列全量移入 `qb_revoked_drafts`，清空该账本队列并切回个人账本，避免丢失离线数据。

### 4.2 缓存 TTL 与失效
| 域 | TTL | 失效触发 |
| --- | --- | --- |
| 账本列表 (`ledgers_meta`) | 60s | 创建/改名/加入/改角色/移人/退组/被踢 |
| 今日快照 (`today`) | 20s（页面常量 `TODAY_REFRESH_TTL_MS`） | 账单增删改、同步成功、下拉刷新 |
| 分类/标签 (`cat`) | 2min | 新增/编辑/删除分类或标签 |
| 历史月历 (`cal`) | 60s（LRU 12 月） | `bumpLedgerDataVersion` |
| 统计概览 (`stats`) | 30s（LRU 16 条） | `bumpLedgerDataVersion` |

## 5. 视觉系统 (`miniprogram/src/app.wxss`)

- 采用 **Google Material You** 风格令牌：背景 `--g-bg: #F8FAFD`、表面 `--g-surface: #FFFFFF` / `--g-surface-tonal: #F0F4F9`，主四色 `--g-blue: #1A73E8` / `--g-green: #34A853` / `--g-yellow: #FBBC04` / `--g-red: #EA4335`，配统一阴影、圆角（`14rpx`~`36rpx`、`999rpx` 胶囊）与缓动曲线（`--ease-out`, `--ease-in-out`, `--ease-drawer`）。
- 视觉资产位于 `miniprogram/src/assets/visuals/`（当前工作树已改为 `.jpg`：`empty-ledger.jpg`、`empty-stats.jpg`、`hero-aurora.jpg`、`hero-aurora-history.jpg`、`profile-banner.jpg`）。
