# 后端部署与 PostgreSQL 16

以下命令均从 `backend/` 运行，使用 Python 3.12+ 虚拟环境。先选一种建库方式。生产迁移前完整阅读[迁移方案](plans/mysql-to-postgresql-16.md)，保留原 MySQL 镜像、数据卷和环境变量。新版本只连接 PostgreSQL。

## 本地开发与全新安装

```powershell
python -m pip install -e ".[dev]"
docker compose up -d --wait postgres
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$env:DB_URL = 'postgresql+psycopg://ledger:ledger_local@127.0.0.1:15432/ledger'
$env:DB_SSL_MODE = 'disabled'
python -m alembic upgrade head
python -m uvicorn app.main:app --reload
```

已有 .env 时保留微信和 JWT 密钥，仅替换数据库配置，清除旧的 charset 和 TLS 参数。Compose 使用独立的 pg16_ledger_data 卷。Windows 上 psycopg 异步连接需要 SelectorEventLoop，开发时使用上述 reload 启动方式。小程序本地联调使用 local 模式，云端使用 cloud，保留原缓存和离线队列的命名空间。

全新数据库默认初始化 9 个系统分类和 17 个模板。也可在空 PG 16 数据库用 psql 执行[完整基线 SQL](../backend/alembic/versions/2000_pg_baseline.sql)，脚本包含事务和版本登记。两种方式任选其一。迁移现有业务数据请使用下节的无种子方式。

## 迁移专用环境

在服务器受控目录使用后端源码和独立虚拟环境。运行镜像不包含迁移工具或 MySQL 驱动。使用专属只读 MySQL 账号和拥有目标表的 PG 迁移账号。PG 目标为全新的独立数据库，使用 public schema。先在恢复副本上演练。

| 环境变量 | 用途 |
|---|---|
| `SOURCE_MYSQL_URL` | `mysql+pymysql://<只读用户>:<密码>@127.0.0.1:<本地端口>/<源库>`。通过本机映射或受保护的本地隧道连接，数据库必须是 1001 版本，账号需能读全部表和列 |
| `TARGET_PG_URL` | `postgresql+psycopg://<迁移用户>:<密码>@<主机>:<端口>/<目标库>`。禁止指向默认管理库 |
| `DB_URL` | Alembic 建库时在同一临时 shell 中设为 TARGET_PG_URL。上线应用改用受限业务账号 |
| `DB_SSL_MODE`、`DB_SSL_CA` | 在进程环境中显式提供。远程 PG 必须使用 verify_identity 和可信 CA。本机回环端口可在隔离迁移环境用 disabled。迁移工具不从 .env 读取连接信息 |

连接串用户名、密码须做 URL 编码。通过受保护的环境注入变量，不在命令行参数、日志或仓库保存真实密钥。以下为服务器 Bash 命令，每一步成功后再继续。

```bash
python -m pip install -e '.[migration]'
export DB_URL="${TARGET_PG_URL:?set TARGET_PG_URL}"
python -m alembic -x skip_seed=1 upgrade head
python -m alembic current
python -m scripts.migrate_mysql_to_postgres
```

核对 current 为 `2000_pg_baseline`，业务表全部为空。skip_seed 只在首次运行根迁移时生效。已初始化种子的库请换新空库。预检只读，检查版本、字段、InnoDB、锁行、有效名称、兜底分类、日期和 JSON。工具针对本项目小库使用内存快照。

在演练副本或已完成停写、排空和最终备份的正式库上执行。

```bash
python -m scripts.migrate_mysql_to_postgres --apply
python -m scripts.verify_mysql_to_postgres
```

退出码 0 代表成功，1 代表检查或执行失败，2 代表参数错误。正式导入锁定 13 张目标表并拒绝非空目标，保留原始 ID 和 UTC 微秒时间。使用事务内 ALTER COLUMN RESTART WITH 校准 identity 序列，空表从 1 起。提交前逐行对比并核对账本、分类、月份及删除状态的数量和金额。独立校验重新读取两库，须在恢复写入前通过。若导入中断，先独立校验确认提交状态，禁止自动清表或覆盖差异。导入与核对期间保护源库停写。

## 微信云托管

以 `backend/` 构建 Dockerfile，端口 8000，保留 quick-bookkeeping 服务和 wx.cloud.callContainer 调用。新版本在切流前不得接受业务请求。云托管控制台需直接设置变量，compose.cloud.yaml 仅供外部部署参考。

| 变量 | 值 |
|---|---|
| ENV | production |
| DB_URL | postgresql+psycopg://<业务用户>:<密码>@<证书匹配主机>:<端口>/booking |
| DB_SSL_MODE | verify_identity，对应 libpq verify-full。旧 required 不能直接沿用 |
| DB_SSL_CA | CA 证书文件路径或公有 PEM 文本，支持字面量 `\n` 转义。不要上传 CA 或服务器私钥 |
| CONNECT_TIMEOUT / POOL_TIMEOUT | 默认 5 秒 / 3 秒，分别控制建立连接、等待连接池 |
| POOL_SIZE / MAX_OVERFLOW | 默认 4 / 2，按实例数和数据库内存压测调整 |
| WX_APPID / WX_SECRET / JWT_SECRET | 同一业务库保留原配置。独立新环境使用独立 JWT 随机密钥，至少 32 字节 |

生产从实际出站网络验证 SAN 和 CA，检查明文、错误 CA 和错误主机名均被拒绝。应用角色由管理端授予必要的库连接、schema、业务表和序列权限。建表和迁移仅由迁移角色执行。检查 `/api/v1/health`、`/api/v1/health/ready` 后按方案 C 验收业务。

```sql
SELECT version_num FROM alembic_version;
SELECT count(*) FROM categories WHERE is_system;
SELECT count(*) FROM system_tag_templates;
SELECT ssl, version FROM pg_stat_ssl WHERE pid = pg_backend_pid();
```

## 开发验证

在隔离环境安装 `python -m pip install -e ".[dev,migration]"`，设置 TEST_DB_URL 为本地 PG 开发 URL。跨库测试另设 TEST_MYSQL_URL 为本地临时 MySQL 8 的 mysql+pymysql URL。两端测试账户需能创建、使用和删除 test_ledger_* 临时库。禁止使用生产连接。

```powershell
python -m ruff check .
python -m mypy app
python -m pytest -q -rs
```

核对跳过数。未注入测试 URL 时，对应集成测试会跳过。
