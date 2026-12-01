# 快速记账助手 V1.0

`backend/` 是 FastAPI 项目，`miniprogram/` 是原生微信小程序项目。产品需求、REST API 设计和 PostgreSQL 建表脚本位于 `docs/`。

## 现有功能

- **微信登录**：小程序启动后静默登录，首次登录创建账号和默认标签。
- **今日记账**：新增支出，查看当天账单与合计。已同步账单可编辑金额、分类、标签、发生时间和备注，删除后可在约 3 秒内撤销。
- **离线记账**：首次联网加载分类后，可离线新增支出。回到前台或网络恢复时重试同步，失败条目可恢复为草稿后修正。
- **历史日历**：按月查看有支出的日期，点选日期可查看、编辑或补记账单。
- **支出统计**：按自然周或自然月汇总，支持分类、包含标签和排除标签筛选，可查看日期、分类或标签对应的账单明细。
- **分类和标签管理**：新增、编辑和删除自定义分类与标签，支持标签搜索。删除时可选择保留历史关联或调整历史账单。


## 启动后端

在 PowerShell 中执行以下命令。项目以技术方案推荐的 Python 3.12 为基线。

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --loop asyncio:SelectorEventLoop
```

Swagger UI 位于 `http://127.0.0.1:8000/docs`。可用 `Invoke-RestMethod http://127.0.0.1:8000/api/v1/health` 验证 API 进程，健康检查无需连接数据库。

在 Windows 上，即使去掉 `--reload` 也请保留 `--loop asyncio:SelectorEventLoop`，Psycopg 的异步连接需要使用 Selector 事件循环。

在 `backend/` 执行 `docker compose up -d` 可启动本地 PostgreSQL 16。容器会在数据卷首次初始化时执行 `docs/schema.sql`，已有数据卷会保留原数据。`.env.example` 的数据库账号仅用于本地开发。后续结构变更可在基线上接入 Alembic 迁移。

## 云端 Docker 部署与小程序联调

`backend/compose.cloud.yaml` 同时运行 FastAPI 和 PostgreSQL。保留项目目录结构，把 `backend/` 和 `docs/` 下的两个 SQL 脚本放到服务器，并在服务器的 `backend/.env` 中配置 `POSTGRES_PASSWORD`、`WX_APPID`、`WX_SECRET`、`JWT_SECRET`。用 `openssl rand -hex 32` 可生成适用于数据库连接串的密码。

```bash
cd /opt/quick-bookkeeping/backend
docker compose -p quick-bookkeeping -f compose.cloud.yaml up -d --build --wait
```

如果镜像已通过 `docker load` 导入，可以把 `--build` 换成 `--no-build --pull never`。

API 监听服务器的 `127.0.0.1:8000`。从开发电脑建立 SSH 隧道后，微信开发者工具通过默认地址 `http://127.0.0.1:18000/api/v1` 请求云端。联调期间请保留 SSH 会话。

```powershell
ssh -N -L 127.0.0.1:18000:127.0.0.1:8000 -o ExitOnForwardFailure=yes root@47.112.203.71
```

真机和发布版需要给 API 配置 HTTPS 域名，在微信公众平台将其配置为 `request` 合法域名，再更新 `miniprogram/src/config.ts`。

## 微信登录与当前用户接口

本地联调时启动 PostgreSQL，并在 `backend/.env` 填写配对的 `WX_APPID`、`WX_SECRET`，以及独立的随机 `JWT_SECRET`（至少 32 字节）。可用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成签名密钥。

使用对应小程序的 `wx.login` 获取一次性 code，在 Swagger UI 调用 `POST /api/v1/auth/wx-login`。首次登录会创建账号和默认标签。把返回的 `access_token` 填入 Swagger 的 Authorize 对话框，再调用 `GET /api/v1/users/me` 或 `PATCH /api/v1/users/me`。

在 `backend/` 执行 `python -m unittest discover -s tests -v` 可运行认证测试。测试使用模拟微信响应与数据库会话。

## 支出分类与标签接口

登录后，可在 Swagger 调用 `/api/v1/categories` 与 `/api/v1/tags` 查看、新建、修改或软删除分类和标签。同名标签新建会返回已有标签与 `created: false`。删除分类和标签默认保留历史账单关联，可分别通过 `reassign_to_fallback=true` 改归「其他」，或通过 `remove_from_history=true` 移除标签关联。

运行 PostgreSQL 集成测试时，将 `TEST_DB_URL` 设为本地 PostgreSQL 连接串（协议为 `postgresql://`），然后在 `backend/` 执行 `python -m unittest discover -s tests -v`。测试会创建并清理独立的测试 schema。

## 账单接口

Swagger 中的 `/api/v1/expenses` 提供今日汇总、筛选分页、新增、部分更新、软删除、24 小时内恢复和批量同步。新增和批量同步的每条记录需要独立的 UUID `client_request_id`。编辑可以传入新的 UUID，重试时用同一个值，后端会跳过已执行的修改。

Docker 会为新数据库初始化编辑去重表。已有本地 Docker 数据库可在项目根目录执行一次增量 SQL：

```powershell
Get-Content -Raw -Encoding UTF8 docs/expense_patch_requests.sql | docker compose -f backend/compose.yaml exec -T postgres psql -U ledger -d ledger -v ON_ERROR_STOP=1
```

## 导入小程序

1. 在微信开发者工具导入 `miniprogram/`。工程默认使用测试号配置，正式联调时换成自己的小程序 AppID。
2. 本地模拟器联调时，在开发者工具的本地设置中开启“不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书”。
3. 后端启动后，在「我的」页点击「检查服务连接」。`miniprogram/src/config.ts` 默认使用云端联调隧道。若需直连本机 FastAPI，可将端口改为 `8000`。真机和正式版使用已配置的 HTTPS 请求域名。

「今日」页启动时会静默登录，并加载后端的分类、最近标签和当日账单。请确认微信开发者工具中的小程序 AppID 与 `backend/.env` 中的 `WX_APPID` 对应，并配置 `WX_SECRET`、`JWT_SECRET` 后重启 FastAPI。此前的本地预览记录保留在原存储中，真实账单从服务端加载。

首次联网加载分类后，断网也可以记账。小程序先将请求持久化到本地待同步队列，再更新今日列表。回到前台、网络恢复或点击「重试」会重新提交同一个请求编号。被服务端拒绝的条目可点「恢复草稿」修正后提交。

点击「今日账单」中的已同步记录可编辑。金额、分类、标签、发生时间和备注支持自动保存。删除时会立即更新列表及合计，并提供约 3 秒撤销窗口。编辑与删除需要连接后端，离线队列用于新增账单。

从「今日 → 历史日历」或「我的 → 历史账单」查看月历。日期下的圆点表示当天有支出，点选后可查看、编辑或补记该日账单。补记默认使用当前时分，可通过「发生时间」调整。

「统计」支持自然周和自然月，可按分类、包含标签和排除标签筛选。排除金额按账单去重。点按日期、分类或标签可查看应用相同条件的账单明细。

「我的」可管理自定义分类与标签。分类按排序值从小到大显示，标签可按名称搜索。删除时可选择保留历史关联或调整历史账单。「今日」记账区也可通过「新标签」创建并选中标签。
