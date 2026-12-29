# 快速记账助手 V1.0

`backend/` 是 FastAPI 项目，`miniprogram/` 是原生微信小程序项目。产品需求、REST API 设计和部署指南位于 `docs/`，当前建表脚本由后端 Alembic 管理。

## 现有功能

- **微信登录**：小程序启动后静默登录，首次登录创建账号和默认标签。
- **今日记账**：新增支出，查看当天账单与合计。已同步账单可编辑金额、分类、标签、发生时间和备注，删除后可在约 3 秒内撤销。
- **离线记账**：首次联网加载分类后，可离线新增支出。回到前台或网络恢复时重试同步，失败条目可恢复为草稿后修正。
- **历史日历**：按月查看有支出的日期，点选日期可查看、编辑或补记账单。
- **支出统计**：按自然周或自然月汇总，支持分类、包含标签和排除标签筛选，可查看日期、分类或标签对应的账单明细。
- **分类和标签管理**：新增、编辑和删除自定义分类与标签，支持标签搜索。删除时可选择保留历史关联或调整历史账单。
- **共享账本协作**：创建共享账本、生成限时/限次邀请码并分享加入、成员角色管理（管理员/普通成员）、退出账本与最后管理员保护，支持乐观锁编辑冲突提示、成员维度统计与退组离线草稿归档。
- **报表导出**：统计页内置纯客户端导出弹层，支持 PDF 1.4 与 PNG 图片格式、3 套 Canvas 2D 模板（可选择是否附带账单明细）。


## 启动后端

在 PowerShell 中执行以下命令。项目以技术方案推荐的 Python 3.12 为基线。

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d --wait postgres
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Swagger UI 位于 `http://127.0.0.1:8000/docs`。可用 `Invoke-RestMethod http://127.0.0.1:8000/api/v1/health` 验证 API 进程，健康检查无需连接数据库。

本地 PostgreSQL 16 监听 `127.0.0.1:15432`。已有 `backend/.env` 时先对照 `.env.example` 更新 DB_URL 与 TLS 选项。保留旧卷，开发环境使用独立的 `pg16_ledger_data` 卷。

## 微信云托管部署

以 `backend/` 构建，容器端口 8000。生产使用 PostgreSQL 16、`DB_SSL_MODE=verify_identity` 和 `DB_SSL_CA`。新库与 MySQL 迁移库的建库命令不同，见[部署指南](docs/backend-deployment.md)和[迁移方案](docs/plans/mysql-to-postgresql-16.md)。

## 微信登录与当前用户接口

本地联调时启动 PostgreSQL，并在 `backend/.env` 填写配对的 `WX_APPID`、`WX_SECRET`，以及独立的随机 `JWT_SECRET`（至少 32 字节）。可用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成签名密钥。

使用对应小程序的 `wx.login` 获取一次性 code，在 Swagger UI 调用 `POST /api/v1/auth/wx-login`。首次登录会创建账号和默认标签。把返回的 `access_token` 填入 Swagger 的 Authorize 对话框，再调用 `GET /api/v1/users/me` 或 `PATCH /api/v1/users/me`。

在 `backend/` 安装开发依赖后执行 `python -m pytest tests/unit -q`。认证测试使用模拟微信响应与仓储接口。

## 支出分类与标签接口

登录后，可在 Swagger 调用 `/api/v1/categories` 与 `/api/v1/tags` 查看、新建、修改或软删除分类和标签。同名标签新建会返回已有标签与 `created: false`。删除分类和标签默认保留历史账单关联，可分别通过 `reassign_to_fallback=true` 改归「其他」，或通过 `remove_from_history=true` 移除标签关联。

运行 PostgreSQL 集成测试时，将 `TEST_DB_URL` 设为可创建和清理独立测试数据库的本机 PostgreSQL 连接串，然后在 `backend/` 执行 `python -m pytest tests -q`。具体配置见 [部署指南](docs/backend-deployment.md)。

## 账单接口

Swagger 中的 `/api/v1/expenses` 提供今日汇总、筛选分页、新增、部分更新、软删除、24 小时内恢复和批量同步。新增和批量同步的每条记录需要独立的 UUID `client_request_id`。编辑可以传入新的 UUID，重试时用同一个值，后端会跳过已执行的修改。

编辑去重表与账本结构由 Alembic 管理。现有 V1 API 默认访问个人账本，共享账本接口已开放在 `/api/v1/ledgers`，小程序可通过 [共享账本接口说明](docs/shared-ledger-api.md) 进行联调。

## 导入小程序

1. 在微信开发者工具导入 `miniprogram/`，仅在本机配置真实小程序 App ID。AppSecret、JWT 签名密钥和数据库凭证放在服务器上 Git 忽略的 `backend/.env`。
2. 小程序默认通过 `wx.cloud.callContainer` 访问云托管。使用开发者工具联调本机后端时，在 `miniprogram/src/config.ts` 将 `API_TRANSPORT.mode` 设为 `local`。
3. 后端启动后，在「我的」页找到「服务诊断」，点「检查连接」。此操作检查 `/api/v1/health/ready`，会同时验证服务器访问和后端数据库连接。

「今日」页启动时会静默登录，并加载后端的分类、最近标签和当日账单。请确认后端的 `WX_APPID`、`WX_SECRET` 对应该小程序。小程序的云端与本机会话、缓存及待同步队列分别保存，历史分区继续保留在设备上。

首次联网加载分类后，断网也可以记账。小程序先将请求持久化到本地待同步队列，再更新今日列表。回到前台、网络恢复或点击「重试」会重新提交同一个请求编号。被服务端拒绝的条目可点「恢复草稿」修正后提交。

点击「今日账单」中的已同步记录可编辑。金额、分类、标签、发生时间和备注支持自动保存。删除时会立即更新列表及合计，并提供约 3 秒撤销窗口。编辑与删除需要连接后端，离线队列用于新增账单。

从「今日 → 历史日历」或「我的 → 历史账单」查看月历。日期下的圆点表示当天有支出，点选后可查看、编辑或补记该日账单。补记默认使用当前时分，可通过「发生时间」调整。

「统计」支持自然周和自然月，可按分类、包含标签和排除标签筛选。排除金额按账单去重。点按日期、分类或标签可查看应用相同条件的账单明细。

「我的」可管理自定义分类与标签。分类按排序值从小到大显示，标签可按名称搜索。删除时可选择保留历史关联或调整历史账单。「今日」记账区也可通过「新标签」创建并选中标签。
