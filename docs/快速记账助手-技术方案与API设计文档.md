# 《快速记账助手》技术方案、数据库设计与 REST API 接口文档

| 文档属性 | 内容 |
| :--- | :--- |
| **对应 PRD** | `快速记账助手-产品需求文档.md`（v1.1 定稿） |
| **文档版本** | v1.0 |
| **配套 SQL** | `schema.sql`（PostgreSQL 16+ 可直接执行） |
| **适用阶段** | V1.0 微信小程序与云端后端研发（预留 V2.0 云端 MCP 与 V3.0 AI Agent 扩展位） |
| **更新日期** | 2026-11-30 |

---

## 一、技术栈选型与架构设计

### 1.1 推荐技术栈总览

结合本项目**“微信小程序正式上架 + 轻量云服务器部署 + 后期云端 MCP Server 与微信/QQ 机器人 Agent 接入”**的全周期路线，推荐以下高性价比、前后端边界清晰、AI 生态契合度最高的技术组合：

| 层级 | 推荐选型 | 核心选型理由 | 备选方案 |
| :--- | :--- | :--- | :--- |
| **微信小程序端** | **微信原生小程序（TypeScript + WXML/WXSS）** + **Vant Weapp**（基础组件） + **ECharts for Weixin**（图表） | 1. 启动最快、包体积最小，完美契合冷启动 ≤ 1.5s 与极速记账定位；<br>2. 无跨端框架适配坑，自定义数字键盘、安全区、弱网监听与微信提审最稳妥。 | `uni-app (Vue 3 + TS)`（仅当未来明确要发 H5/App 时选用） |
| **后端 API 服务** | **Python 3.12 + FastAPI + SQLAlchemy 2.0 (Async) + Pydantic v2 + Alembic** | 1. **与 V2/V3 生态无缝衔接**：官方 Python MCP SDK（支持 Streamable HTTP）及 V3 AI Agent / QQ & 微信机器人插件生态均以 Python 为绝对主力；<br>2. **复用领域服务层**：未来 MCP Server 可直接挂在同一 FastAPI 工程中，复用 `ExpenseService` / `StatService`，零重复开发；<br>3. 自带 Swagger OpenAPI 文档（`/docs`），个人/本科项目开发效率极高。 | `Node.js (TS) + Fastify/NestJS + Prisma`（若更熟悉全栈 TS） |
| **主数据库** | **PostgreSQL 16** | 1. 支持**部分唯一索引（Partial Unique Index）**，从数据库层彻底解决“软删除 + 同名唯一约束”冲突（MySQL 需额外生成列绕路）；<br>2. 原生 `TIMESTAMPTZ` 时区支持与 `JSONB`（V2 排除预设）；<br>3. 复杂 `NOT EXISTS` 排除聚合与 CTE 查询性能极佳。 | `MySQL 8.0`（若云服务器已有现成实例，文末附兼容注意点） |
| **缓存/队列（V1）** | **暂不引入 Redis** | V1.0 采用无状态 JWT 鉴权，单用户万级流水在 PG 复合索引下查询耗时 < 10ms，省去额外运维与内存开销（2C2G 服务器轻松运行）。V2/V3 按需引入。 | V2/V3 可选 `Redis 7`（限流、Agent 对话状态缓存） |
| **部署与网关** | **Docker + Docker Compose + Nginx + HTTPS SSL** | 1. 一键启停 `nginx + api + postgres`，迁移云服务器零成本；<br>2. Nginx 终结 HTTPS（满足微信小程序强制 HTTPS + ICP 备案域名要求），后续直接通过路径 `/mcp` 反代 Streamable HTTP 长连接。 | Caddy（自动续签 SSL 证书） |

### 1.2 云服务器部署拓扑

```mermaid
flowchart LR
    WX["微信小程序\n(正式版)"] -->|HTTPS /api/v1/*| NGINX["Nginx 反向代理\n(ICP 备案域名 + SSL)"]
    BOT["V3: 云端 AI Agent\n+ 微信/QQ 机器人插件"] -->|V2/V3: HTTPS /mcp\nStreamable HTTP| NGINX

    subgraph ECS["单台云服务器 (Docker Compose · 2C2G 起步)"]
        NGINX --> API["FastAPI 应用容器\nREST API + V2 MCP Server"]
        API --> PG[("PostgreSQL 16 容器\n数据卷持久化 + 每日 pg_dump")]
    end
```

### 1.3 推荐后端目录结构（前瞻性分层）

通过将业务逻辑沉淀在 `services/` 层，V1.0 的 REST 路由与 V2.0 的 MCP Tools 共享完全一致的鉴权后业务代码与校验规则：

```text
quick-bookkeeping-api/
├── app/
│   ├── main.py                  # FastAPI 入口，挂载 /api/v1 路由（V2 挂载 /mcp）
│   ├── core/
│   │   ├── config.py            # 环境变量配置（WX_APPID, WX_SECRET, JWT_SECRET, DB_URL）
│   │   ├── security.py          # JWT 签发/验签、PAT SHA-256 校验
│   │   └── exceptions.py        # 全局异常与统一错误码处理
│   ├── db/
│   │   ├── session.py           # AsyncSession 管理
│   │   └── models.py            # SQLAlchemy 2.0 ORM 模型
│   ├── schemas/                 # Pydantic 请求/响应 DTO
│   ├── services/                # 核心领域服务（REST 与 MCP 共用）
│   │   ├── auth_service.py      # 微信登录 + 新用户初始化默认标签
│   │   ├── category_service.py  # 系统+自定义分类管理
│   │   ├── tag_service.py       # 标签 CRUD、频次更新、智能排序
│   │   ├── expense_service.py   # 幂等记账、离线批量同步、编辑、软删除与撤销
│   │   └── stats_service.py     # 统一四维筛选引擎 + 标签排除去重统计
│   ├── api/v1/                  # V1.0 REST 路由层
│   └── mcp/                     # V2.0 预留：MCP Server 与 7 个 Tools 适配器
├── migrations/                  # Alembic 数据库迁移脚本
├── docker-compose.yml
└── Dockerfile
```

---

## 二、数据库设计与核心查询规范

> 完整可执行建表 DDL 与初始化种子数据已单独输出至：**[schema.sql](file:///C:/Users/Admin1/Desktop/schema.sql)**

### 2.1 表清单与启用阶段

| 表名 | 职责说明 | 启用阶段 | 核心设计亮点 |
| :--- | :--- | :---: | :--- |
| `users` | 微信用户与时区配置 | V1.0 | `wx_openid` 唯一约束，支持静默注册 |
| `categories` | 系统默认 9 大类 + 用户自定义分类 | V1.0 | `is_system` + `user_id` 约束检查；部分唯一索引支持删后重建同名分类 |
| `system_tag_templates` | 新用户初始标签模板（17 个常用标签） | V1.0 | 首次登录自动复制到 `tags`，开箱即用 |
| `tags` | 用户细分标签 | V1.0 | 维护 `usage_count` 与 `last_used_at`，软删除不破坏历史关联 |
| `expenses` | 支出账单主表 | V1.0 | `amount_cents` 整型分存储；`client_request_id` 唯一索引防重；`source` 区分来源 |
| `expense_tags` | 账单-标签多对多关联 | V1.0 | 联合主键 + 反向索引 `(tag_id, expense_id)` 加速排除计算 |
| `filter_presets` | 常用统计排除预设组 | V2.0 | `JSONB` 灵活存储排除组合 |
| `api_tokens` | MCP Server 访问令牌（PAT） | V2.0 | 仅存 SHA-256 哈希与展示前缀，支持随时吊销 |

### 2.2 核心统计 SQL 示例（统一四维筛选 + 多标签排除去重）

本项目最核心的算法是**“排除优先于包含、多标签排除去重不双扣”**。在 `stats_service.py` 中建议按以下 SQL 范式实现（一次扫描即可算清原始总额、已排除总额与净支出）：

```sql
-- 参数示例：
-- :user_id = 1
-- :start_date = '2026-11-01', :end_date = '2026-11-30'
-- :category_ids = NULL (或 ARRAY[1, 2])
-- :include_tag_ids = NULL (或 ARRAY[5])
-- :exclude_tag_ids = ARRAY[10, 14]  -- 例如排除 #地铁、#房租

WITH base_expenses AS (
    -- 第一步：按时间、分类、包含标签筛选出“原始候选账单集合”
    SELECT
        e.id,
        e.category_id,
        e.amount_cents,
        e.expense_date,
        -- 标记该笔账单是否命中任意一个排除标签（天然去重，命中 2 个排除标签也只算 1 次）
        EXISTS (
            SELECT 1
            FROM expense_tags et_ex
            WHERE et_ex.expense_id = e.id
              AND :exclude_tag_ids IS NOT NULL
              AND et_ex.tag_id = ANY(:exclude_tag_ids)
        ) AS is_excluded
    FROM expenses e
    WHERE e.user_id = :user_id
      AND e.deleted_at IS NULL
      AND e.expense_date BETWEEN :start_date AND :end_date
      AND (:category_ids IS NULL OR e.category_id = ANY(:category_ids))
      AND (
          :include_tag_ids IS NULL
          OR EXISTS (
              SELECT 1
              FROM expense_tags et_in
              WHERE et_in.expense_id = e.id
                AND et_in.tag_id = ANY(:include_tag_ids)
          )
      )
)
-- 第二步：单次聚合同时输出原始总支出、已排除总额、排除后净支出
SELECT
    COALESCE(SUM(amount_cents), 0)                                     AS raw_total_cents,
    COALESCE(SUM(amount_cents) FILTER (WHERE is_excluded), 0)          AS excluded_total_cents,
    COALESCE(SUM(amount_cents) FILTER (WHERE NOT is_excluded), 0)      AS net_total_cents,
    COUNT(*) FILTER (WHERE NOT is_excluded)                            AS net_count
FROM base_expenses;
```

> **MySQL 8.0 迁移提示**：如后续改用 MySQL 8.0，需将部分唯一索引改为“生成列 + 联合唯一索引”（如 `active_flag TINYINT GENERATED ALWAYS AS (IF(deleted_at IS NULL, 1, NULL)) STORED`），并将 `FILTER (WHERE ...)` 改写为 `SUM(CASE WHEN ... THEN amount_cents ELSE 0 END)`。

---

## 三、REST API 接口规范

### 3.1 全局协议约定

- **Base URL**：`https://<your-domain>/api/v1`
- **数据格式**：请求与响应统一使用 `Content-Type: application/json; charset=utf-8`
- **认证方式**：除登录接口外，均在请求头携带：
  ```http
  Authorization: Bearer <access_token>
  ```
- **金额规范**：全接口统一以整型 **分（`amount_cents`）** 传输与计算（例：`¥12.50` 传 `1250`），杜绝浮点精度误差；前端负责格式化展示 `¥12.50`。
- **日期与时间规范**：
  - `expense_date`：`YYYY-MM-DD`（自然日归属）
  - `expense_time` / `created_at`：ISO 8601 带时区字符串（例：`2026-11-30T12:10:00+08:00`）

#### 统一响应体结构

```json
{
  "code": 0,
  "message": "ok",
  "data": {},
  "request_id": "req_9f2a1c8e4b7d"
}
```

#### 标准业务错误码

| HTTP Status | `code` | 含义与前端处理建议 |
| :---: | :---: | :--- |
| `200` / `201` | `0` | 成功 |
| `400` | `40001` | 请求参数校验失败（金额越界、日期非法、标签超上限等） |
| `401` | `40101` | JWT 缺失或已过期（前端静默重新调用 `wx.login` 换取新 Token 并重放一次请求） |
| `403` | `40301` | 无权访问或操作非本人数据 / 系统保留分类不可删 |
| `404` | `40401` | 资源不存在或已删除 |
| `409` | `40901` | 名称冲突（自定义分类或标签重名） |
| `429` | `42901` | 请求过于频繁（触发限流） |
| `500` | `50000` | 服务器内部异常（写入类请求保留在本地离线队列，稍后自动重试） |

---

### 3.2 认证与用户模块（V1.0 · P0）

#### 1. 微信小程序静默登录
- `POST /auth/wx-login`（无需 Token）
- **逻辑**：后端用 `code` 调用微信 `jscode2session` 获取 `openid`；若为新用户，在同一事务内创建 `users` 记录并按 `system_tag_templates` 批量初始化默认标签。

**Request**
```json
{
  "code": "0a1b2c3d4e5f..."
}
```

**Response (`200`)**
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "access_token": "eyJhbGciOiJIUzI1NiIs...",
    "token_type": "Bearer",
    "expires_in": 604800,
    "is_new_user": true,
    "user": {
      "id": 10001,
      "nickname": "",
      "timezone": "Asia/Shanghai"
    }
  }
}
```

#### 2. 获取 / 更新当前用户信息
- `GET /users/me`：返回 `{ id, nickname, avatar_url, timezone, created_at }`
- `PATCH /users/me`：可选更新 `{ nickname, avatar_url, timezone }`

---

### 3.3 支出类型模块（V1.0 · P0，系统默认 + 自定义）

#### 1. 获取分类列表
- `GET /categories`
- **逻辑**：返回系统默认未删除分类 + 当前用户自定义未删除分类，按 `sort_order ASC, id ASC` 排序。

**Response (`200`)**
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "items": [
      { "id": 1, "name": "餐饮", "icon": "food", "sort_order": 10, "is_system": true, "is_fallback": false },
      { "id": 101, "name": "宠物", "icon": "pet", "sort_order": 85, "is_system": false, "is_fallback": false },
      { "id": 9, "name": "其他", "icon": "other", "sort_order": 999, "is_system": true, "is_fallback": true }
    ]
  }
}
```

#### 2. 新建自定义分类
- `POST /categories`
- **校验**：`name` 去除首尾空格后长度 `1–10` 字符；不可与系统分类或本人已有未删除分类重名（冲突返回 `40901`）。

**Request**
```json
{
  "name": "宠物",
  "icon": "pet",
  "sort_order": 85
}
```

#### 3. 编辑自定义分类
- `PATCH /categories/{category_id}`（仅允许修改本人的非系统分类）
- **Request**：`{ "name"?: "猫狗宠物", "icon"?: "pet", "sort_order"?: 82 }`

#### 4. 删除自定义分类（软删除保护）
- `DELETE /categories/{category_id}?reassign_to_fallback=false`
- **规则**：
  - 系统分类（`is_system = true`）不可删除，返回 `40301`。
  - 默认 `reassign_to_fallback=false`：仅软删除该分类，新建记账时隐藏，历史账单仍保留原分类名称展示。
  - 若传 `reassign_to_fallback=true`：将关联历史账单批量改归至系统兜底「其他」分类（`is_fallback = true`）后再软删除。

---

### 3.4 标签模块（V1.0 · P0）

#### 1. 获取标签列表（支持首页最近/常用推荐与搜索）
- `GET /tags?sort=recent&category_id=1&keyword=&limit=50`
- **参数说明**：
  - `sort`：`recent`（默认，按 `last_used_at DESC, usage_count DESC`）| `frequent`（按 `usage_count DESC`）
  - `category_id`（可选）：传入时优先排列 `default_category_id` 匹配的标签
  - `keyword`（可选）：模糊搜索标签名

**Response (`200`)**
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "items": [
      { "id": 5, "name": "水果", "default_category_id": 1, "usage_count": 18, "last_used_at": "2026-11-30T20:32:00+08:00" },
      { "id": 10, "name": "地铁", "default_category_id": 2, "usage_count": 42, "last_used_at": "2026-11-30T08:15:00+08:00" }
    ]
  }
}
```

#### 2. 创建标签（支持幂等复用）
- `POST /tags`
- **Request**：`{ "name": "咖啡", "default_category_id": 1 }`
- **规则**：`name` 去空格后 `1–12` 字符。若当前用户已存在同名未删除标签，直接返回已有标签对象（`created: false`），避免前端快捷新建时报错中断记账流。

#### 3. 重命名标签
- `PATCH /tags/{tag_id}`
- **Request**：`{ "name": "现磨咖啡", "default_category_id": 1 }`

#### 4. 删除标签（保护历史账单）
- `DELETE /tags/{tag_id}?remove_from_history=false`
- **规则**：软删除标签，绝不删除历史账单；默认保留历史账单关联以便回溯，若传 `remove_from_history=true` 则同时清理 `expense_tags` 中的对应关联行。

---

### 3.5 账单模块（V1.0 · P0，极速记账 / 自动保存 / 离线同步 / 撤销删除）

#### 1. 首页聚合接口：获取今日账单工作台（冷启动首屏 1 次请求）
- `GET /expenses/today?date=2026-11-30`
- **说明**：`date` 可选，不传时按用户时区自动取服务端当日自然日。合并返回今日总支出、大类简略占比、今日流水列表与 Top 12 最近标签，显著降低小程序冷启动等待。

**Response (`200`)**
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "date": "2026-11-30",
    "total_cents": 4300,
    "count": 3,
    "category_summary": [
      { "category_id": 1, "category_name": "餐饮", "amount_cents": 4000, "ratio": 0.9302 },
      { "category_id": 2, "category_name": "交通", "amount_cents": 300, "ratio": 0.0698 }
    ],
    "recent_tags": [
      { "id": 5, "name": "水果", "default_category_id": 1 },
      { "id": 10, "name": "地铁", "default_category_id": 2 }
    ],
    "items": [
      {
        "id": 90012,
        "amount_cents": 1800,
        "category": { "id": 1, "name": "餐饮", "icon": "food" },
        "tags": [{ "id": 3, "name": "晚餐" }],
        "expense_date": "2026-11-30",
        "expense_time": "2026-11-30T20:30:00+08:00",
        "note": "",
        "source": "miniprogram",
        "client_request_id": "550e8400-e29b-41d4-a716-446655440000"
      }
    ]
  }
}
```

#### 2. 快速新增一笔支出（幂等）
- `POST /expenses`
- **校验与行为**：
  - `amount_cents`：`1` – `99999999`
  - `tag_ids` 与 `tag_names` 可混用或二选一，合并去重后最多 5 个；`tag_names` 中不存在的标签自动创建
  - 自动累加关联标签的 `usage_count + 1` 并更新 `last_used_at`
  - **幂等保障**：若同一用户的 `client_request_id` 已存在，直接返回首次创建的记录（HTTP `200`），绝不重复记账

**Request**
```json
{
  "client_request_id": "550e8400-e29b-41d4-a716-446655440001",
  "amount_cents": 1200,
  "category_id": 1,
  "tag_ids": [5],
  "tag_names": ["超市现切"],
  "expense_date": "2026-11-30",
  "expense_time": "2026-11-30T20:32:00+08:00",
  "note": "买苹果"
}
```

#### 3. 弱网离线队列批量同步
- `POST /expenses/batch-sync`
- **场景**：小程序断网期间用户连续记了多笔账，联网恢复后一次性按顺序提交，服务端逐条执行幂等写入并返回每条的处理映射结果。

**Request**
```json
{
  "items": [
    {
      "client_request_id": "uuid-1",
      "amount_cents": 500,
      "category_id": 2,
      "tag_ids": [10],
      "expense_date": "2026-11-30",
      "expense_time": "2026-11-30T08:10:00+08:00",
      "note": ""
    }
  ]
}
```

**Response (`200`)**
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "results": [
      { "client_request_id": "uuid-1", "status": "synced", "expense_id": 90015 }
    ]
  }
}
```

#### 4. 查询账单列表（支撑历史单日、多维筛选与搜索）
- `GET /expenses`
- **Query 参数**：

| 参数名 | 类型 | 说明 |
| :--- | :--- | :--- |
| `start_date` | `YYYY-MM-DD` | 开始日期（含） |
| `end_date` | `YYYY-MM-DD` | 结束日期（含）；查单日时与 `start_date` 相同 |
| `category_ids` | 逗号分隔 ID | 如 `1,2` |
| `include_tag_ids` | 逗号分隔 ID | 包含标签（默认 `OR` 语义） |
| `include_mode` | `or` \| `and` | 默认 `or`（V2.0 开放 `and`） |
| `exclude_tag_ids` | 逗号分隔 ID | **排除标签（并集排除，且优先级高于包含）** |
| `keyword` | `string` | 匹配备注或标签名（V2.0 增强搜索） |
| `page` / `page_size` | `int` | 默认 `page=1, page_size=50`（上限 200） |

**Response (`200`)**：返回 `{ total_count, total_cents, page, page_size, items: [...] }`。

#### 5. 行内修改账单（自动保存）
- `PATCH /expenses/{expense_id}`
- **说明**：部分更新（仅提交变更字段）。若传入 `tag_ids` / `tag_names` 则以传入集合全量替换该笔账单的标签关联。

**Request**
```json
{
  "amount_cents": 1500,
  "category_id": 1,
  "tag_ids": [5, 8],
  "expense_date": "2026-11-28",
  "expense_time": "2026-11-28T12:30:00+08:00",
  "note": "改成了 15 元"
}
```

#### 6. 软删除与 3 秒撤销恢复
- `DELETE /expenses/{expense_id}`：标记 `deleted_at = NOW()`，返回 `{ "deleted": true, "expense_id": 90012 }`。
- `POST /expenses/{expense_id}/restore`：撤销误删，将 `deleted_at` 置回 `NULL`（限制仅允许恢复 24 小时内软删除的本人记录），返回恢复后的账单对象。

---

### 3.6 日历与数据看板模块（V1.0 · P0，含统计排除引擎）

#### 1. 历史月历每日消费概览
- `GET /calendar/month?year=2026&month=11`
- **用途**：渲染历史日历上的消费标记点与单日简略金额。

**Response (`200`)**
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "year": 2026,
    "month": 11,
    "month_total_cents": 238500,
    "days": [
      { "date": "2026-11-28", "total_cents": 6900, "count": 5 },
      { "date": "2026-11-30", "total_cents": 4300, "count": 3 }
    ]
  }
}
```

#### 2. 统一数据看板接口（周统计 / 月统计 / 排除标签全局重算）
- `GET /statistics/overview`
- **Query 参数**：
  - `start_date`（必填，如本周一 `2026-11-23` 或月初 `2026-11-01`）
  - `end_date`（必填，如本周日 `2026-11-29` 或月末 `2026-11-30`）
  - `category_ids`（可选，逗号分隔）
  - `include_tag_ids`（可选，逗号分隔）
  - `exclude_tag_ids`（可选，逗号分隔，如 `10,14` 表示排除 `#地铁` 和 `#房租`）

**Response (`200`)**
```json
{
  "code": 0,
  "message": "ok",
  "data": {
    "range": {
      "start_date": "2026-11-01",
      "end_date": "2026-11-30",
      "days_count": 30
    },
    "summary": {
      "raw_total_cents": 300000,
      "excluded_total_cents": 18000,
      "net_total_cents": 282000,
      "net_count": 78,
      "daily_avg_cents": 9400
    },
    "excluded_tags": [
      { "tag_id": 10, "tag_name": "地铁", "amount_cents": 18000, "count": 30 }
    ],
    "daily_series": [
      { "date": "2026-11-01", "amount_cents": 5500, "count": 3 },
      { "date": "2026-11-02", "amount_cents": 8200, "count": 4 }
    ],
    "category_breakdown": [
      { "category_id": 1, "category_name": "餐饮", "icon": "food", "amount_cents": 95000, "count": 42, "ratio": 0.3369 },
      { "category_id": 3, "category_name": "购物", "icon": "shopping", "amount_cents": 50000, "count": 8, "ratio": 0.1773 }
    ],
    "tag_ranking": [
      { "tag_id": 5, "tag_name": "水果", "amount_cents": 18600, "count": 9 },
      { "tag_id": 8, "tag_name": "奶茶", "amount_cents": 11200, "count": 6 }
    ]
  }
}
```

> **口径说明**：
> - `daily_series` 会由服务端自动补全日期范围内无消费的日期（`amount_cents: 0`），前端图表可直接渲染连续的周一至周日或 1–30 日坐标轴。
> - `daily_avg_cents` 按所选区间已发生天数或总天数计算（若为当月/当周，默认除以**截至今日的天数**，历史整月/整周除以总天数）。
> - `category_breakdown`、`daily_series` 与 `tag_ranking` 全部基于**排除后的净账单集合**计算。

#### 3. 单标签消费明细查询
- `GET /statistics/tags/{tag_id}?start_date=2026-11-01&end_date=2026-11-30&exclude_tag_ids=&page=1&page_size=50`
- **Response (`200`)**：返回 `{ tag: { id, name }, total_cents, count, items: [...] }`，直接支撑“本月买水果花了多少钱”明细页。

---

### 3.7 V2.0 预留扩展接口（待 V1.0 小程序上线后开发）

| 模块 | 接口路径 | 说明 |
| :--- | :--- | :--- |
| **排除预设组** | `GET /filter-presets`<br>`POST /filter-presets`<br>`DELETE /filter-presets/{id}` | 保存/一键应用如“排除固定支出（#房租 #地铁 #水电）” |
| **数据导出** | `GET /expenses/export?start_date=...&end_date=...&format=csv\|xlsx` | 导出带 UTF-8 BOM 的 CSV 或 Excel 账单文件 |
| **MCP Token 管理** | `GET /api-tokens`<br>`POST /api-tokens`<br>`DELETE /api-tokens/{id}` | 创建（仅返回一次明文 Token）、列表查看与吊销 PAT |
| **云端 MCP 入口** | `POST /mcp`（Streamable HTTP） | 暴露 7 个标准 MCP Tools，直接复用 `services/` 层供云端 AI Agent 与微信/QQ 机器人调用 |

---

## 四、微信小程序端弱网与本地缓存设计

为确保 PRD 中的“无感自动保存”落地无死角，小程序端 `wx.setStorageSync` 维护 3 个本地命名空间：

| Storage Key | 内容 | 生命周期与策略 |
| :--- | :--- | :--- |
| `qb_draft_current` | 未提交的输入草稿（金额、选中分类、标签、备注） | 每次输入实时写入；提交成功后清空；小程序被回收重进时自动回填 |
| `qb_offline_queue` | 弱网/断网提交失败的待同步请求列表（每项带 `client_request_id` 与本地临时 ID） | 监听 `wx.onNetworkStatusChange` 及 `App.onShow` 自动调用 `/expenses/batch-sync`；成功后清除并替换为服务端 `expense_id` |
| `qb_today_cache` | 今日账单与分类/标签列表最近一次快照 | 冷启动瞬间先渲染本地缓存（< 100ms），后台静默拉取 `/expenses/today` 覆盖刷新 |

---

## 五、研发推进建议（V1.0 落地顺序）

1. **Step 1（后端基座）**：使用 [schema.sql](file:///C:/Users/Admin1/Desktop/schema.sql) 初始化 PostgreSQL，搭建 FastAPI 工程并完成登录、分类、标签、账单、日历与统计接口（含单测覆盖多标签排除去重逻辑）。
2. **Step 2（微信小程序端）**：先完成核心三屏（今日记账工作台、历史日历与补记、周/月统计与排除筛选）及离线队列、自定义数字键盘。
3. **Step 3（云服务器联调与微信提审）**：云服务器部署 Docker Compose + Nginx HTTPS 合法域名，真机联调弱网与跨日场景后提交微信小程序审核发布。
4. **Step 4（V2/V3 扩展）**：小程序稳定运行后，在同仓库 `app/mcp/` 下增加 Streamable HTTP MCP Server，再对接云端 AI Agent 与微信/QQ 机器人插件。
