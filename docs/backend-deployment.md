# 后端部署与 Alembic 升级

后端使用 PostgreSQL 16 和单进程 Uvicorn。默认连接池常驻 4 个连接，最多额外打开 2 个连接。获取连接超时为 3 秒，连接回收时间为 900 秒，普通请求语句超时为 8000 毫秒。Alembic 使用独立连接。

## 新库

从 `backend/` 执行以下命令。Compose 项目名决定数据库数据卷名。首次启动时只有 Alembic 创建业务表和种子数据。

```bash
docker compose -p quick-bookkeeping -f compose.cloud.yaml build api
docker compose -p quick-bookkeeping -f compose.cloud.yaml up -d --wait postgres
docker compose -p quick-bookkeeping -f compose.cloud.yaml run --rm api alembic upgrade head
docker compose -p quick-bookkeeping -f compose.cloud.yaml up -d --wait api
```

使用离线导入的镜像时跳过构建，在启动 API 时加 `--no-build --pull never`。在 `backend/.env` 配置 `POSTGRES_PASSWORD`、`WX_APPID`、`WX_SECRET` 和至少 32 字节的随机 `JWT_SECRET`。云 Compose 默认启用生产环境，关闭 Swagger/OpenAPI。应用启动校验配置，存活探针 `/api/v1/health` 保持原响应，就绪探针 `/api/v1/health/ready` 检查数据库连接并在失败时返回 503。发布后检查两个探针。

本地开发从 `backend/` 运行 `docker compose up -d postgres`，复制 `.env.example` 为 `.env` 后执行 `python -m alembic upgrade head`。Windows 使用 `python -m uvicorn app.main:app --loop asyncio:SelectorEventLoop --reload`。如需生成离线 SQL，Windows 先设置 `$env:PYTHONUTF8='1'`，再运行 `python -m alembic upgrade head --sql`。

## 已有生产库

1. 保留原 Compose 项目名及数据卷。备份数据库并在副本演练。首次账本升级期间停止 API 写入，避免回填与约束校验之间出现数据变动。先构建或导入新镜像。
2. 旧库没有 Alembic 版本时，核对旧库与 `0001_v1_baseline` 的表、列、索引、约束、触发器和系统种子。可在空白验证库执行 `alembic upgrade 0001_v1_baseline` 生成参照，并与旧库的 `pg_dump --schema-only --no-owner --no-privileges` 对照。若只有 PATCH 去重表缺失，先应用 [原 PATCH 补丁](expense_patch_requests.sql) 后复核。
3. 核对等价后登记基线并升级。若库已登记版本，从 `alembic current` 确认位置后直接继续升级。

```bash
docker compose -p quick-bookkeeping -f compose.cloud.yaml stop api
docker compose -p quick-bookkeeping -f compose.cloud.yaml run --rm api alembic stamp 0001_v1_baseline
docker compose -p quick-bookkeeping -f compose.cloud.yaml run --rm api alembic upgrade head
docker compose -p quick-bookkeeping -f compose.cloud.yaml run --rm api alembic current
docker compose -p quick-bookkeeping -f compose.cloud.yaml up -d --wait api
```

修订依次创建基线、增加 PATCH 去重时间戳、扩展账本表和列、回填个人账本、验证并收紧约束，最后新增共享账本邀请表（`0006_ledger_invites`）。回填保留资源主键、关联、软删除和幂等键，也保留账单原有的更新时间。历史 PATCH 键的 `created_at` 代表迁移时间，之后新增的键记录真实插入时间。键保留至账单物理删除。遇到历史跨用户关联时回填会中止，应从副本查明归属后重试。

## 回滚

开放共享账本后，回滚镜像须使用已经按 `ledger_id` 隔离数据的版本。回滚到上一个账本底座版本时，共享数据和邀请保留在升级后的数据库中，等恢复新版后继续使用。回滚应用时停止新版 API，用升级前保存的镜像标签重新启动旧 API，并保留升级后的数据库和数据卷。旧列、旧索引和兼容触发器使旧镜像注册及写入的数据具有个人账本归属。修复后可重新启动新版并执行幂等的 `alembic upgrade head`。如果要撤销数据库结构，使用升级前备份并考虑恢复点之后的写入。Nginx 应对邀请预览与加入路径关闭访问日志或脱敏，因为路径包含邀请码。

## 反向代理和日志

Nginx 终结 HTTPS，云 Compose 将应用端口绑定到主机回环地址。网关应覆盖客户端的转发头并只传递可信的真实来源。在实际部署中确认 Uvicorn 看到的直连代理地址后，通过 `FORWARDED_ALLOW_IPS` 配置该地址或明确的网段，再将 `LOGIN_RATE_LIMIT` 设置为每 IP 每分钟允许的请求数。默认 `0` 关闭登录限流。触发限制时返回 HTTP 429 和业务码 `42901`。应用将校验后的 `X-Request-ID` 写入 JSON 响应和结构化日志。日志记录路由模板和堆栈位置。

## 测试

```powershell
python -m pip install -e '.[dev]'
python -m pytest tests/unit -q
$env:TEST_DB_URL='postgresql://ledger:ledger_local@127.0.0.1:5432/ledger'
python -m pytest tests/integration -q
python -m ruff check .
python -m mypy app
```

集成测试使用独立 schema，要求专用 PostgreSQL 库的账号可创建、删除测试 schema。批同步用 SAVEPOINT 隔离业务失败，已成功项统一提交。连接中断时，小程序使用原有请求键重试。

新修订使用 `python -m alembic revision -m "描述"` 创建。迁移脚本负责完整 DDL，应用的 Core 元数据只声明查询所需的表结构。

## 本次验收记录

2026-12-01 在隔离的 PostgreSQL 16 上验证新库迁移、旧库登记与回填、跨账本约束、共享成员退出、并发编辑版本冲突以及 V1 接口。另用重构前的应用源码演练了新版创建、回退版读取并修改、新版恢复后识别旧请求键。Python 3.12.14 镜像构建成功，迁移到 `0005_ledger_constraints`，存活和就绪探针均返回 200。原有 22 个 OpenAPI 操作及引用的模型精确匹配重构前快照。最终代码在 Python 3.12.14 与 PostgreSQL 16.15 上通过 22 项测试，其中单元测试与 PostgreSQL 集成测试各 11 项。Ruff 检查通过，mypy 检查了 48 个源文件，未发现问题。

本地分页对照使用 20,000 笔合成账单，每笔 5 个标签，PG16 执行 `EXPLAIN (ANALYZE, BUFFERS)`，比较相同账本条件下原查询形状和新版查询。数字为预热后的单机采样。

| 场景 | 原查询执行时间 | 新查询执行时间 | 共享缓冲区命中数 |
| --- | ---: | ---: | ---: |
| 空月份 | 0.057 ms | 0.044 ms | 2 → 2 |
| 典型月份首页 | 11.817 ms | 1.636 ms | 986 → 296 |
| 全年深分页（第 350 页） | 272.386 ms | 13.385 ms | 71,551 → 547 |

另对比了 50 和 200 条每页的相关标签聚合与批量标签聚合，结果记录一致。本次保留页内相关聚合。50 条时分别为 1.755 和 1.720 ms，缓冲区命中 296 和 846。200 条时分别为 3.803 和 3.533 ms，缓冲区命中 900 和 3,096。
