# .Agent 项目背景索引

本目录为「快速记账助手」的 AI Agent 开发上下文基线，基于仓库代码实况初始化（核对日期：2026-12-28，当前分支：`codex/wechat-cloud-mysql`，最新提交：`417d311`）。

> [!IMPORTANT]
> 本仓库 `docs/` 下部分文档仍残留 PostgreSQL 16 与旧迁移版本号信息。发生冲突时，**以实际源码、`backend/alembic/versions/1000_mysql_baseline.sql` 与本目录记录的实况为准**。

## 1. 项目一句话定位

微信小程序 + FastAPI + MySQL 8.0 的快速个人与共享记账应用。支持微信静默登录、今日极速记账、弱网/离线新增队列同步、历史月历补记、按周/月多维统计（含分类/包含标签/排除标签去重）、共享账本协作（邀请码/角色/乐观锁）、以及纯前端 Canvas/PDF 报表导出。

## 2. 文档导航（按需加载）

| 文件 | 用途 | 何时阅读 |
| --- | --- | --- |
| [architecture.md](./architecture.md) | 目录结构、后端分层、前后端通信与部署拓扑 | 初次接触项目、跨模块改造、调整部署 |
| [database-and-api.md](./database-and-api.md) | MySQL 8.0 表结构与约束、完整 REST API 矩阵、权限/错误码、OpenAPI V1 契约 | 改 DB、改接口、改事务/幂等/权限 |
| [frontend.md](./frontend.md) | 小程序页面/组件/服务、缓存与失效机制、离线队列与退组保护、导出管线、视觉令牌 | 改 UI、交互、缓存、离线同步、导出 |
| [dev-workflow.md](./dev-workflow.md) | 已验证的本地测试/检查命令、联调开关、Git 工作树实况、文档漂移与注意事项 | 启动环境、跑验证、提交前自查 |

## 3. 核心不变量（改动前必守）

1. **V1 OpenAPI 向后兼容**：`backend/tests/unit/test_http_contract.py` 会将 FastAPI 生成的 OpenAPI（剔除 `/health/ready`、`/ledgers*`、`/ledger-invites/*`）与 `backend/tests/fixtures/openapi-v1.json` 严格比对，不要随意破坏旧 V1 路由与 schema。
2. **MySQL 8.0 强隔离与 UTC 存储**：仅支持 `mysql+asyncmy://`（Alembic 内部转为 `mysql+pymysql://`）；所有应用时间戳以 UTC `DATETIME(6)` 落库，连接初始化强制 `time_zone = '+00:00'`；`categories` / `tags` / `expenses` / `expense_tags` 通过复合外键 (`ledger_id`, `scope_id`) 在数据库层保证账本隔离。
3. **统一事务边界**：账本写操作统一走 `@ledger_write`（`READ COMMITTED` + `FOR SHARE OF u, m` + MySQL 1205/1213 最多 3 次重试）；账本读操作统一走 `ledger_read`（`REPEATABLE READ` 单快照鉴权与查询）。
4. **幂等与并发控制**：新增支出与批量同步要求 UUID `client_request_id`；编辑通过 `expense_patch_requests` 去重；共享账本编辑强制校验 `expected_version`（不匹配返回 `409 / 40901`）。
5. **敏感信息边界**：不要读取或提交 `backend/.env`；日志严格脱敏（如微信上游失败仅记录错误类型、HTTP 状态、errcode、连接原因 errno，不记录 `errmsg` 或请求 URL）。
6. **小程序无 npm 构建链**：`miniprogram/` 没有 `package.json` 或 `tsconfig.json`，直接使用微信开发者工具内置 `typescript` 编译插件编译 `miniprogram/src/`。

## 4. 当前仓库状态速览

- **当前分支**：`codex/wechat-cloud-mysql`（与 `origin/codex/wechat-cloud-mysql` 同步）
- **最近提交**：
  - `417d311` `feat(deploy): connect WeChat Cloud Run to MySQL`
  - `69a46a8` `feat(backend): expose shared ledger APIs`
  - `3347a47` `refactor(backend): introduce ledger ownership and transaction boundaries`
  - `cdff37b` `chore: 初始化快速记账助手项目`
- **存在大量未提交本地改动**（详情见 [dev-workflow.md](./dev-workflow.md)）：
  - 后端：补充微信 `jscode2session` 失败时的脱敏诊断日志与单测。
  - 小程序：已大幅迭代共享账本页面（`pages/ledgers`、`pages/join`）、组件（`ledger-switcher`、`export-sheet`）、L1/L2 缓存层（`services/cache.ts`）、共享账本服务（`services/ledgers.ts`）、PDF/图片导出管线（`export-pdf.ts`、`export-templates.ts`）、Material You 样式与 JPG 视觉资源替换。
  - 工程配置：`project.config.json` 与 `miniprogram/project.config.json` 修复了 HEAD 中损坏的 JSON（`1touristappid2,`），但后者目前含真实 AppID。
- **已验证质量基线（2026-12-28）**：
  - `pytest tests/unit -q` → `13 passed`
  - `ruff check .` → `All checks passed!`
  - `mypy app` → `Success: no issues found in 57 source files`
  - MySQL 集成测试（`tests/integration`）需提供 `TEST_DB_URL` 环境变量运行，本次未执行。
