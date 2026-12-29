# 开发、验证与已知注意事项

## 1. 常用命令（PowerShell，Windows 环境）

> 后端虚拟环境位于 `backend\.venv\`（注意仓库根目录也存在 `.venv\`，操作后端请统一使用 `backend\.venv\Scripts\python.exe`）。

### 1.1 启动本地后端与 PostgreSQL 16
```powershell
cd backend
docker compose up -d --wait postgres
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```
- 本地 PostgreSQL：`127.0.0.1:15432`，库名 `ledger`，用户/密码见 `backend/compose.yaml`。
- 探针与文档：`http://127.0.0.1:8000/api/v1/health`、`http://127.0.0.1:8000/docs`。
- 本地联调小程序时，将 `miniprogram/src/config.ts` 中 `API_TRANSPORT.mode` 改为 `"local"`（提交/发布前记得改回 `"cloud"`）。

### 1.2 后端质量验证
```powershell
cd backend
.\.venv\Scripts\python.exe -m pytest tests/unit -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy app
```
运行真实 PostgreSQL 集成测试（需本地 PostgreSQL 运行且账号具备建/删库权限，自动创建并清理 `test_ledger_*` 库）：
```powershell
cd backend
$env:TEST_DB_URL = 'postgresql://ledger:ledger_local@127.0.0.1:15432/ledger'
.\.venv\Scripts\python.exe -m pytest -q
```

### 1.3 环境变量速查 (`backend/.env.example`)
| 变量 | 必填场景 | 说明 |
| --- | --- | --- |
| `ENV` | 始终 | `development` / `test` / `production` |
| `DB_URL` | 非纯健康检查 | 必须是 `postgresql+psycopg://...`；特殊字符需 URL 编码 |
| `DB_SSL_MODE` / `DB_SSL_CA` | 生产 | verify_identity 和 CA 路径或 PEM。跨库测试另设 TEST_MYSQL_URL，见部署指南 |
| `WX_APPID` / `WX_SECRET` | 登录与生产 | 须与小程序 AppID 配对 |
| `JWT_SECRET` | 登录与生产 | 至少 32 字节随机串；同一用户库迁移时保持不变，独立环境另设密钥 |
| `DOCS_ENABLED` | 可选 | 默认生产关闭，非生产开启 |
| `CORS_ORIGINS` | 可选 | JSON 数组，生产禁 `*` |
| `FORWARDED_ALLOW_IPS` | 开启限流时 | 可信反代 IP/网段，禁 `/0` |
| `LOGIN_RATE_LIMIT` | 可选 | 每 IP 每分钟登录上限，默认 `0`（不限） |

## 2. 历史工作树未提交改动清单（2026-12-28）

后续 Agent 在改动或提交前需注意，工作树当前包含一批进行中但尚未提交的改动：

- **后端（微信登录脱敏诊断日志）**：
  - `backend/app/core/logging.py`（新增 `wechat_error_type`、`wechat_http_status`、`wechat_errcode`、`wechat_connection_causes` 白名单字段）
  - `backend/app/services/auth_service.py`（记录上游 HTTP/连接/errcode 失败原因，排除敏感文本）
  - `backend/tests/unit/test_auth.py`（新增 2 条诊断日志脱敏测试）
- **小程序（共享账本前端、缓存、导出、UI 升级）**：
  - 修改：`app.json`、`app.wxss`、`pages/{today,statistics,profile}/*`、`services/{catalog,history,ledger}.ts`
  - 删除：`assets/visuals/*.png`（4 张）
  - 新增：`components/{ledger-switcher,export-sheet}/`、`pages/{join,ledgers}/`、`services/{cache,export-pdf,export-templates,ledgers}.ts`、`assets/visuals/*.jpg`（5 张）
- **未跟踪图片**：根目录 `458212dd240c348e58a749d3337a0b62.png`、`miniprogram/avatar.png`（疑似设计稿/头像素材，提交前确认是否纳入仓库）。
- **配置文件**：`project.config.json` 与 `miniprogram/project.config.json` 修复了 `HEAD` 中损坏的 JSON（`1touristappid2,`），后者目前含真实 AppID `wxa6a788e8a1dba89c`。

## 3. 文档漂移与已知坑点

1. **已修正的历史文档漂移（2026-12-28）**：
   - `docs/shared-ledger-api.md` 文末已从旧版 `0006_ledger_invites` 更新为 PostgreSQL 16 基线 `2000_pg_baseline`。
   - `docs/schema.sql` 与 `docs/expense_patch_requests.sql` 顶部已添加 `[ARCHIVED / SUPERSEDED]` 提示，指向 `backend/alembic/versions/2000_pg_baseline.sql`。
   - `docs/快速记账助手-技术方案与API设计文档.md` 已将前端选型从拟用的 Vant Weapp / ECharts 更新为实际的原生小程序 + 零依赖 Canvas 2D 导出。
   - `README.md` 已补充共享账本协作与报表导出功能说明。
   - `docs/plans/` 下为带日期的历史计划记录，保留原貌未改写。
2. **配置文件 AppID 约定冲突**：
   - `README.md` 和 `docs/backend-deployment.md` 声明仓库配置文件使用占位符，但当前未提交的 `miniprogram/project.config.json` 已填入真实 AppID；提交前需按团队约定决定是否改回占位符。
3. **无前端自动化测试/类型检查**：
   - 小程序侧修改后无法通过 `npm` / `tsc` 在 CLI 验证，需提醒用户在微信开发者工具中编译与真机/模拟器验证。
4. **时区换算特例**：
   - `miniprogram/src/services/ledger.ts` 对 `Asia/Shanghai` 使用 `+08:00` 快速路径，其他时区走 `Intl.DateTimeFormat` 迭代求解（夏令时不存在时刻会抛错）。
5. **共享账本离线退组兜底**：
   - `ledger.ts` 的 `isMembershipRevoked()` 除 `40302` 外，也将共享账本上同步/读列表/读分类时的 `403 / 40301` 视为退组（兼容旧后端）；新增只读同步接口时需保持角色权限语义一致，避免普通成员误触发退组归档。
6. **大文件维护提醒**：
   - `miniprogram/src/pages/today/index.ts`（1085 行）与 `miniprogram/src/services/export-templates.ts`（828 行）体量较大，增量修改时尽量局部精确编辑，避免整文件重写。
7. **PRD 中尚未落地的功能**：
   - `filter_presets` 仍为预留表。PAT 与 MCP 已实现，迁移后运行 `test_api_tokens_and_mcp.py`。
