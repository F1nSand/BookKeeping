# 后端部署与 MySQL 8.0

## 微信云托管

1. 在微信云托管同一个环境开通 MySQL 8.0（8.0.17 或更新版本），选中应用数据库 `booking`。首次安装时确认库内尚未创建项目表。
2. 打开数据库 SQL 控制台，复制并执行 [MySQL 建表脚本](../backend/alembic/versions/1000_mysql_baseline.sql) 的完整内容。脚本建立外键、账本索引、系统分类和标签模板，并在末尾登记 Alembic 版本。请等待全部语句执行成功，再发布后端。
3. 在已有的 `quick-bookkeeping` 服务中新建流水线，选择 GitHub 仓库 `F1nSand/BookKeeping` 和待发布分支。目标目录填 `backend`，Dockerfile 相对于该目录为 `Dockerfile`，容器端口设为 `8000`。
4. 在云托管服务的环境变量中配置以下值，然后启动流水线。数据库地址和端口取控制台提供的内网连接信息。连接串中的用户名或密码如包含 `@`、`#`、`%` 等字符，需要 URL 编码。

| 变量 | 值 |
| --- | --- |
| `ENV` | `production` |
| `DB_URL` | `mysql+asyncmy://用户:密码@内网地址:端口/booking?charset=utf8mb4` |
| `WX_APPID` | 与发布的小程序匹配的 App ID |
| `WX_SECRET` | 对应小程序的 AppSecret |
| `JWT_SECRET` | 新生成的随机签名密钥，至少 32 字节 |

生成签名密钥可用 `python -c "import secrets; print(secrets.token_urlsafe(32))"`。新库应使用独立的签名密钥，防止其他数据库签发的旧令牌继续使用相同的数字用户 ID。

发布后的存活探针为 `GET /api/v1/health`，就绪探针为 `GET /api/v1/health/ready`，就绪探针检查 MySQL 连通性。完成后用小程序验证登录、记账、编辑、共享账本及统计。小程序默认通过 `wx.cloud.callContainer` 调用 `quick-bookkeeping`。在微信开发者工具中选用本机真实 App ID，仓库项目配置使用占位符。

以下 SQL 可核对建库结果。

```sql
SELECT VERSION();
SELECT version_num FROM alembic_version;
SELECT COUNT(*) AS system_categories FROM categories WHERE is_system;
SELECT COUNT(*) AS tag_templates FROM system_tag_templates;
```

预期版本号为 `1000_mysql_baseline`，系统分类 9 条，标签模板 17 条。新用户首次登录时会创建个人账本，并复制标签模板。

## 本地 Docker

在 `backend/` 执行以下命令。

```powershell
docker compose up -d --wait mysql
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m pip install -e '.[dev]'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

首次安装前可按 README 建立虚拟环境。已有 `.env` 时只替换 `DB_URL`，本机连接串见 `.env.example`。Docker 将 MySQL 映射到 `127.0.0.1:13306`，使用独立的 `mysql_data` 卷。使用旧项目目录时，Compose 可能提示保留的 PostgreSQL 容器是孤立容器。用 `docker compose up -d mysql` 启动，保留该容器和卷。旧 PostgreSQL 数据和 MySQL 数据各自保存在原来的卷和新卷中。

小程序在开发者工具中联调本机服务时，将 `miniprogram/src/config.ts` 的 `API_TRANSPORT.mode` 设为 `local`。云托管版应使用 `cloud`。两者分别保存本地数据，旧数据库的缓存及离线记录保留在原有存储分区。

## 版本与验证

MySQL 基线和手工建表使用同一份 SQL。手工完成建表后，后续运行 `python -m alembic upgrade head` 会从已记录的版本继续。MySQL DDL 会隐式提交。首次安装中断时，先核对已完成的语句；新建环境可改用另一空库重新安装。正式库应备份后再升级，应用回退应使用与目标数据库架构匹配的镜像。历史 PostgreSQL 脚本见 Git 历史及 `docs/`，此版本使用独立的新库。

```powershell
$env:TEST_DB_URL = 'mysql+pymysql://root:ledger_root_local@127.0.0.1:13306'
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy app
```

集成测试账号需要能创建并清理独立的 `test_ledger_*` 数据库。测试连接串只用于本机 Docker。生产后端运行账号应使用云数据库分配的应用账号，数据库密码和微信凭证仅在服务端配置。
