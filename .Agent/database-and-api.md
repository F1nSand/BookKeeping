# 数据库与 REST API 规范

## 1. MySQL 8.0 数据模型（基线：`1000_mysql_baseline`，当前 head：`1001_api_token_default_ledger`）

字符集 `utf8mb4`，排序规则 `utf8mb4_0900_bin`，所有 `DATETIME(6)` 均为 UTC。

| 表名 | 状态 | 核心作用与关键约束 |
| --- | --- | --- |
| `users` | 在用 | 微信账号（`wx_openid` UNIQUE、`wx_unionid`、`nickname`、`avatar_url`、`timezone` 默认 `Asia/Shanghai`、`deleted_at` 软删） |
| `ledgers` | 在用 | 账本（`kind` ∈ `personal`/`shared`；`CHECK ((kind='personal') = (personal_owner_user_id IS NOT NULL))`） |
| `ledger_members` | 在用 | 成员关系（PK `(ledger_id, user_id)`、`role` ∈ `admin`/`member`、`left_at` 软退组，重入时更新同行的 `left_at=NULL, role='member'`） |
| `ledger_roster_locks` | 在用 | 共享账本名册变更互斥锁表（创建共享账本时写入一行，管理操作 `FOR UPDATE`） |
| `categories` | 在用 | 系统分类（`ledger_id IS NULL, is_system=1`，9 条种子，其中 `id=9「其他」` 为唯一 `is_fallback=1`）+ 账本自定义分类。生成列 `scope_id = COALESCE(ledger_id, 0)`、`active_name`、`active_fallback` 配合唯一索引实现软删友好唯一性 |
| `system_tag_templates` | 在用 | 17 条系统标签模板，新用户首次登录创建个人账本时复制到 `tags`（共享账本不自动复制） |
| `tags` | 在用 | 账本标签（复合 FK `(default_category_id, category_scope_id) -> categories(id, scope_id)`；`usage_count >= 0`；`active_name` 软删友好唯一） |
| `expenses` | 在用 | 账单（`amount_cents` CHECK `1..99999999`；`source` ∈ `miniprogram`/`mcp`/`import`；`version >= 1` 乐观锁；`UNIQUE (ledger_id, client_request_id)`；复合 FK 引用 `ledger_members` 与 `categories`） |
| `expense_tags` | 在用 | 账单-标签多对多（PK `(ledger_id, expense_id, tag_id)`，复合 FK 保证同账本，`expense` 级联删除） |
| `expense_patch_requests` | 在用 | 编辑幂等去重表（PK `(ledger_id, client_request_id)`） |
| `ledger_invites` | 在用 | 共享账本邀请码（`code` UNIQUE、`expires_at`、`max_uses`、`used_count`、`revoked_at`；签发者退出/被移出/降权时自动撤销其签发邀请） |
| `filter_presets` | **预留未启用** | 筛选预设（JSON `filter_config`），当前无 API 暴露 |
| `api_tokens` | **在用** | MCP 个人访问密钥 PAT 表（`token_prefix`、`token_hash` UNIQUE、`scopes` ∈ `read`/`read,write`、`default_ledger_id` 可空默认账本、`expires_at`、`last_used_at`、`revoked_at`） |

### 关键查询/统计口径
- **归属日期 `expense_date`**：按账本时区由 `expense_time` 换算；创建/更新同时传时若不一致返回 `400 / 40001`。修改共享账本时区**不重算**历史 `expense_date`。
- **统计排除语义 (`repositories/statistics.py`)**：通过 `matched` CTE 先按日期/分类/包含标签过滤，再用 `tag_match(exclude_tag_ids)` 标记 `excluded`。`net_total_cents = raw_total_cents - excluded_total_cents`（按账单去重）；`daily_avg_cents` 按已过去天数 `elapsed`（`min(end, today) - start + 1`）四舍五入整除；`member_breakdown` 仅在共享账本统计概览返回非空（按创建者聚合，含已退组历史成员），个人账本返回 `[]`。
- **软删与恢复**：账单软删可于 24 小时内调用 `/restore` 恢复；分类删除默认保留历史关联，传 `reassign_to_fallback=true` 会将历史账单改归「其他」并 `version = version + 1`；标签删除默认保留历史关联，传 `remove_from_history=true` 删除 `expense_tags` 关联。
- **标签数量上限**：每笔账单最多关联 **5 个**标签。

## 2. 统一响应包与错误码

所有 JSON 响应均为：

```json
{ "code": 0, "message": "ok", "data": ..., "request_id": "req_..." }
```

响应头同时回传 `X-Request-ID`（仅接受合法 `[A-Za-z0-9_.-]{1,96}`）。401 响应自动附带 `WWW-Authenticate: Bearer`。

| HTTP | 业务码 `code` | 含义与客户端策略 |
| --- | --- | --- |
| 400 | `40001` | 参数校验失败 / 日期范围非法 / 微信 `code` 无效（40029, 40163） / 标签超过 5 个 |
| 400 | `40002` | 邀请已过期、撤销或次数耗尽 |
| 401 | `40101` | 未登录、JWT 无效/过期、用户已删除（小程序自动重登一次） |
| 403 | `40301` | 角色权限不足（如非管理员改共享分类/标签/名册、非创建者且非管理员删/恢复共享账单、改删系统分类） |
| 403 | `40302` | 非有效共享账本成员（小程序**停止自动重试离线队列**，归档为退组草稿） |
| 404 | `40401` | 资源或邀请码不存在 |
| 409 | `40901` | 重名冲突、编辑 `client_request_id` 用于另一笔账单、共享编辑 `expected_version` 冲突（保留编辑内容并提示刷新） |
| 409 | `40902` | 共享账本最后一位管理员尝试降权或退出（需先转让管理员） |
| 429 | `42901` | 登录限流或微信 `45011` 频控 |
| 500 | `50000` | 服务/数据库/上游微信异常 |
| 503 | `50000` | `/health/ready` 数据库未就绪或未配置 |

## 3. REST API 路由矩阵（前缀 `/api/v1`）

### 3.1 健康、认证与用户
| 方法与路径 | 鉴权 | 说明 |
| --- | --- | --- |
| `GET /health` | 无 | 存活探针，不查库 |
| `GET /health/ready` | 无 | 就绪探针，执行 `SELECT 1` |
| `POST /auth/wx-login` | 无（受 `LOGIN_RATE_LIMIT`） | 传 `{ code }`（1..256），首次登录创建账号+个人账本+17 个默认标签，返回 `access_token`（7天）、`is_new_user`、`user` |
| `GET /users/me` | Bearer | 返回 `UserProfile` |
| `PATCH /users/me` | Bearer | 更新 `nickname`(≤64)、`avatar_url`(HttpUrl 或空串, ≤512)、`timezone`(IANA) |
| `GET /api-tokens` | Bearer (仅微信 JWT) | 列出当前用户 PAT（不含明文/hash）及 `mcp_endpoint`，`Cache-Control: no-store` |
| `POST /api-tokens` | Bearer (仅微信 JWT) | `201`，创建 PAT（最多 10 个有效），仅此次返回明文 `qb_pat_...`，支持绑定 `default_ledger_id` |
| `PATCH /api-tokens/{id}` | Bearer (仅微信 JWT) | 修改名称或随时切换 `default_ledger_id`（可置 `null` 切回智能自动） |
| `DELETE /api-tokens/{id}` | Bearer (仅微信 JWT) | 软吊销 PAT，立即失效 |

### 3.1.1 MCP Streamable HTTP 入口（`/mcp`）
- 鉴权：仅接受 `Authorization: Bearer qb_pat_...`（拒绝微信 JWT）；按 `token_id` 限流（`MCP_RATE_LIMIT`，默认 60 次/分）。
- 协议：官方 `mcp` Python SDK `FastMCP(stateless_http=True, json_response=True)`，兼容 `/mcp` 与 `/mcp/` 无 307 重定向。
- 默认账本解析：显式 `ledger_id` / `ledger`（支持 `"personal"`） > Token 绑定 `default_ledger_id`（若已退组则报错不静默降级） > 唯一共享账本智能优先 > 个人账本。
- 工具清单：`list_ledgers`、`get_categories`、`get_tags`、`get_today_expenses`、`query_expenses`、`get_expense_statistics`、`get_monthly_calendar`、`create_expense`、`update_expense`（`delete_expense` / `restore_expense` 仅当 `MCP_ALLOW_DELETE=true` 时注册，默认关闭）。

### 3.2 账本与邀请管理
| 方法与路径 | 权限 | 说明 |
| --- | --- | --- |
| `GET /ledgers` | 有效用户 | `{ items: LedgerSummary[] }`，个人账本排最前 |
| `POST /ledgers` | 有效用户 | 传 `name`(1..32)、`timezone`(默认 `Asia/Shanghai`)，创建者为 `admin` |
| `GET /ledgers/{ledger_id}` | 有效成员 | `{ ledger, members }`（成员含 `role`, `is_self`） |
| `PATCH /ledgers/{ledger_id}` | 共享 `admin` | 更新 `name` / `timezone` |
| `POST /ledgers/{ledger_id}/invites` | 共享 `admin` | `expires_in_hours`(1..720，默认 72)、`max_uses`(null 或正整数)；响应头 `Cache-Control: no-store` |
| `GET /ledger-invites/{code}` | 有效用户 | 预览邀请（不消耗次数），`code` 正则 `^[A-Za-z0-9_-]{1,64}$`，`Cache-Control: no-store` |
| `POST /ledger-invites/{code}/join` | 有效用户 | 加入账本；已在组内重复加入不消耗次数；退组重入恢复为 `member` |
| `PATCH /ledgers/{ledger_id}/members/{user_id}` | 共享 `admin` | 改角色 `{ role: "admin" \| "member" }`；最后管理员不能降权（40902）；降权撤销其邀请 |
| `DELETE /ledgers/{ledger_id}/members/{user_id}` | 共享 `admin` | 移除成员（不能移除自己，40301），撤销其邀请 |
| `POST /ledgers/{ledger_id}/leave` | 共享成员 | 最后管理员需先转让（40902）；最后一位成员可直接退出并撤销账本全部邀请 |

### 3.3 业务路由（两套路径）
- **旧 V1 兼容路径**（隐式指向个人账本，受 `openapi-v1.json` 基线保护）
- **显式账本路径**：在以下路径前加 `/ledgers/{ledger_id}`，响应升级为 `SharedExpense`（新增 `version`, `created_by: { user_id, nickname }`）和 `SharedStatisticsOverview`（新增 `member_breakdown`）

| 业务路径（不含前缀） | 权限（共享账本） | 关键参数与约束 |
| --- | --- | --- |
| `GET /categories` | 有效成员 | 返回系统 9 条 + 自定义分类，按 `sort_order, id` |
| `POST /categories` | `admin` | `201`，`name`(1..10)、`icon`(≤64)、`sort_order` |
| `PATCH /categories/{id}` | `admin` | 禁止改系统分类；字段禁传 `null` |
| `DELETE /categories/{id}` | `admin` | 查询参数 `reassign_to_fallback=false` |
| `GET /tags` | 有效成员 | `sort` (`recent`/`frequent`)、`category_id`、`keyword`(≤120)、`limit`(1..200，默认 50) |
| `POST /tags` | 有效成员 | `name`(1..12)、`default_category_id`；同名返回已有标签且 `created: false` |
| `PATCH /tags/{id}` | `admin` | `name` 禁 `null`，`default_category_id` 可置 `null` |
| `DELETE /tags/{id}` | `admin` | 查询参数 `remove_from_history=false` |
| `GET /expenses/today` | 有效成员 | 可选 `?date=YYYY-MM-DD`，默认账本时区今日；返回合计、分类摘要、`recent_tags`、`items` |
| `GET /expenses` | 有效成员 | `start_date`, `end_date`, `category_ids`, `include_tag_ids`, `exclude_tag_ids`（逗号分隔 ID，最长 2000 字符）, `include_mode="or"`, `page`, `page_size`(1..200)；显式路径额外支持 `created_by_user_id` |
| `POST /expenses` | 有效成员 | `client_request_id`(UUID), `amount_cents`(1..99999999), `category_id`, `tag_ids`/`tag_names`, `expense_date`, `expense_time`(带时区 AwareDatetime), `note`(≤100) |
| `POST /expenses/batch-sync` | 有效成员 | `items`(1..100)，逐条 `SAVEPOINT` 独立成败，返回 `{ results: [{ client_request_id, status, expense_id?, code?, message? }] }` |
| `PATCH /expenses/{id}` | 有效成员 | 可选 `client_request_id`(UUID) 去重；显式共享路径**必须**传匹配的 `expected_version`（个人可省略）；先校验成员再按请求键重放 |
| `DELETE /expenses/{id}` | 创建者或 `admin` | 软删并 `version + 1` |
| `POST /expenses/{id}/restore` | 创建者或 `admin` | 仅限 24 小时内软删记录 |
| `GET /calendar/month` | 有效成员 | `year`(1..9999), `month`(1..12) |
| `GET /statistics/overview` | 有效成员 | `start_date`, `end_date`（1..366 天）, `category_ids`, `include_tag_ids`, `exclude_tag_ids` |
| `GET /statistics/tags/{tag_id}` | 有效成员 | 同统计筛选 + `page`, `page_size`(1..200)；可查已软删历史标签 |
