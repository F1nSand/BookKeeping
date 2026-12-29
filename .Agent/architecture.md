# 系统架构与目录地图

## 1. 总体拓扑

```text
微信小程序 (miniprogram/src/)
  ├─ cloud 模式 (默认): wx.cloud.callContainer (env: prod-bk-d2gie9nrs6dcfa622, service: quick-bookkeeping)
  └─ local 模式 (联调): wx.request -> http://127.0.0.1:8000/api/v1
                │
                ▼
FastAPI 后端 (backend/app/, Python 3.12, Uvicorn :8000)
  ├─ RequestContextMiddleware (X-Request-ID + JSON 结构化访问日志 + 兜底 500)
  ├─ API 层 (api/deps.py, api/query_params.py, api/v1/*.py)
  ├─ Service 层 (services/*.py — 业务规则、事务编排、权限校验)
  ├─ Repository 层 (repositories/*.py — SQL / SQLAlchemy Core)
  └─ DB 层 (db/session.py, db/uow.py, db/tables.py, db/mysql.py, db/expense_filter.py)
                │
                ▼
MySQL 8.0.17+ (UTC, utf8mb4_0900_bin)
  ├─ 微信云托管: 托管 MySQL 数据库 `booking` (内网 DB_URL)
  └─ 本地开发: Docker Compose `mysql` (127.0.0.1:13306, database: ledger)
```

外部依赖：微信登录接口 `https://api.weixin.qq.com/sns/jscode2session`（由 `app.state.wechat_client`，`httpx.AsyncClient(timeout=5.0, trust_env=False)` 调用）。

## 2. 仓库目录结构

```text
快速记账助手/
├── .Agent/                        # 本 Agent 上下文文档
├── backend/                       # FastAPI 后端（独立 Python 包 quick-bookkeeping-api）
│   ├── app/
│   │   ├── main.py                # create_app(), lifespan(), CORS, 中间件, 错误处理器
│   │   ├── api/
│   │   │   ├── deps.py            # Actor / CurrentUser / PersonalLedger / SelectedLedger / Database
│   │   │   ├── query_params.py    # ID 列表解析与统计日期范围校验 (1..366 天)
│   │   │   └── v1/
│   │   │       ├── router.py      # 聚合 /api/v1 路由与 /health, /health/ready
│   │   │       ├── auth.py        # /auth/wx-login, /users/me
│   │   │       ├── api_tokens.py  # /api-tokens (PAT 创建/列表/切换默认账本/吊销，仅限微信 JWT)
│   │   │       ├── catalog.py     # 个人账本 /categories, /tags
│   │   │       ├── expenses.py    # 个人账本 /expenses*
│   │   │       ├── calendar.py    # 个人账本 /calendar/month
│   │   │       ├── statistics.py  # 个人账本 /statistics/*
│   │   │       ├── ledgers.py     # /ledgers, /ledger-invites + 挂载显式账本子路由
│   │   │       ├── ledger_catalog.py
│   │   │       ├── ledger_expenses.py
│   │   │       ├── ledger_calendar.py
│   │   │       └── ledger_statistics.py
│   │   ├── core/
│   │   │   ├── config.py          # Pydantic Settings + validate_startup()
│   │   │   ├── context.py         # request_id ContextVar + RequestContextMiddleware
│   │   │   ├── exceptions.py      # ApiError + 全局异常处理器
│   │   │   ├── logging.py         # JsonFormatter (含脱敏微信登录诊断字段)
│   │   │   ├── principal.py       # Principal, LedgerContext 数据类
│   │   │   ├── rate_limit.py      # LoginRateLimiter (进程内 OrderedDict, 60s 窗口, 上限 4096 IP)
│   │   │   └── security.py        # HS256 JWT 签发与校验 (TTL 7 天 = 604800s)
│   │   ├── db/
│   │   │   ├── session.py         # asyncmy 连接池与会话工厂
│   │   │   ├── uow.py             # @ledger_write 与 ledger_read() 事务/锁/重试边界
│   │   │   ├── mysql.py           # utc_datetime(), mysql_errno(), insert_unique() (处理 1062)
│   │   │   ├── tables.py          # SQLAlchemy Core Table 定义（expenses, expense_tags）
│   │   │   └── expense_filter.py  # ExpenseFilter 四维筛选与 tag_match EXISTS 子查询
│   │   ├── mcp/                   # Streamable HTTP MCP Server (/mcp): auth, context, helpers, tools, server
│   │   ├── cli/                   # 运维 CLI (python -m app.cli.tokens)
│   │   ├── schemas/               # Pydantic v2 请求/响应模型
│   │   ├── services/              # 业务逻辑与权限规则
│   │   └── repositories/          # SQL 查询与写入
│   ├── alembic/
│   │   ├── env.py                 # 将 DB_URL 转为 mysql+pymysql 执行迁移
│   │   └── versions/
│   │       ├── 1000_mysql_baseline.py
│   │       ├── 1000_mysql_baseline.sql  # 唯一权威建表与种子脚本（手工建库复用此文件）
│   │       └── 1001_api_token_default_ledger.py  # api_tokens 增加 default_ledger_id 列
│   ├── tests/
│   │   ├── fixtures/openapi-v1.json     # V1 API 契约基线
│   │   ├── unit/                        # 无 DB 单元测试
│   │   └── integration/                 # 真实 MySQL 集成测试（需 TEST_DB_URL）
│   ├── Dockerfile                 # python:3.12-slim, 非 root 用户 65534:65534, 暴露 8000
│   ├── compose.yaml               # 本地 MySQL 8.0 (127.0.0.1:13306)
│   ├── compose.cloud.yaml         # 容器化生产样例配置
│   ├── container.config.json      # 微信云托管构建端口配置
│   ├── pyproject.toml             # 依赖与 pytest/ruff/mypy 配置
│   └── .env.example               # 环境变量模板（真实 .env 被 Git 忽略）
├── miniprogram/                   # 原生微信小程序（TS 编译插件，无 npm 依赖）
│   ├── project.config.json        # miniprogramRoot: "src/"
│   └── src/
│       ├── app.json / app.ts / app.wxss / config.ts
│       ├── assets/
│       │   ├── navigation/        # TabBar PNG 图标
│       │   └── visuals/           # 5 张 JPG 视觉背景/空态图（未提交改动替换了旧 PNG）
│       ├── components/            # ledger-switcher, export-sheet
│       ├── pages/                 # today, statistics, profile, ledgers, join, tokens
│       └── services/              # api, session, cache, ledgers, ledger, catalog, history, tokens, export-pdf, export-templates
├── docs/                          # PRD、技术方案、部署文档、共享账本说明、历史 SQL 与计划
├── project.config.json            # 根目录微信开发者工具占位配置（实际应导入 miniprogram/）
└── README.md
```

## 3. 后端分层与请求生命周期

1. **认证**：`authenticated_principal` 读取 `Authorization: Bearer <jwt>`，校验 HS256 JWT（`sub` 为正整数 `user_id`，要求 `sub`/`iat`/`exp`），构造 `Principal(user_id, scopes={"read","write"}, source="miniprogram")`。
2. **账本上下文**：
   - 旧 V1 路由（如 `/api/v1/expenses`）调用 `personal_ledger`（读）或传 `ledger_id=None`（写），隐式解析 `ledgers.personal_owner_user_id = user_id`。
   - 显式路由（`/api/v1/ledgers/{ledger_id}/...`）调用 `selected_ledger`（读）或传 `ledger_id`（写）。
3. **读写事务**：
   - **读**：`ledger_read()` 开启事务并将当前连接切为 `REPEATABLE READ`，在同一个快照内执行 `authorize()` 与后续多条查询（如 `today_expenses`、统计概览）。
   - **写**：`@ledger_write` 使用默认 `READ COMMITTED`，`authorize(..., write=True)` 通过 `FOR SHARE OF u, m` 锁定有效用户与成员行；遇到 MySQL `1205`（锁等待超时）或 `1213`（死锁）时最多重试 3 次（退避 `10ms` / `20ms`）。
   - **账本名册变更**（改名/时区、签发邀请、加入、改角色、移人、退出）：统一通过 `ledger_roster_locks` 行级 `FOR UPDATE` 串行化，避免与支出表外键检查冲突。
4. **启动校验 (`Settings.validate_startup`)**：
   - 若设置 `DB_URL`，驱动必须为 `mysql+asyncmy`。
   - `ENV=production` 时强制要求：`debug=False`、CORS 禁止 `*`、DB/微信/JWT(≥32字节) 必填、`forwarded_allow_ips` 不得为 `/0` 网段；开启 `login_rate_limit` 前必须配置可信代理 IP。
   - 生产环境默认关闭 `/docs`、`/redoc`、`/openapi.json`（除非显式设置 `DOCS_ENABLED=true`）。
   - `DB_URL` 可为空（此时进程仍可启动，`/api/v1/health` 返回 200，`/api/v1/health/ready` 返回 503）。

## 4. 部署拓扑

- **微信云托管**：以 `backend/` 为构建上下文构建 `Dockerfile`，端口 `8000`；存活探针 `/api/v1/health`，就绪探针 `/api/v1/health/ready`。
- **数据库初始化**：首次安装空库 `booking` 后手工完整执行 `backend/alembic/versions/1000_mysql_baseline.sql`（末尾自带 `alembic_version` 登记为 `1000_mysql_baseline`）。后续升级再运行 `alembic upgrade head`。
- **注意**：`1000_mysql_baseline.py` 的 `downgrade()` 直接抛错，基线迁移不可逆。
