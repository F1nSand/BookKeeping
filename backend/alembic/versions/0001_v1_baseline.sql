-- ============================================================================
-- 《快速记账助手》数据库建表脚本 (PostgreSQL 16+)
-- 对应 PRD 版本: v1.1 (已定稿)
-- 编码与时区要求: UTF-8, 应用与会话默认时区 Asia/Shanghai (UTC+8)
-- ============================================================================

-- 通用 updated_at 自动更新触发器函数
CREATE OR REPLACE FUNCTION trigger_set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- ============================================================================
-- 1. 用户表 (users)
-- ============================================================================
CREATE TABLE users (
    id          BIGSERIAL PRIMARY KEY,
    wx_openid   VARCHAR(64)  NOT NULL UNIQUE,
    wx_unionid  VARCHAR(64),
    nickname    VARCHAR(64)  NOT NULL DEFAULT '',
    avatar_url  VARCHAR(512) NOT NULL DEFAULT '',
    timezone    VARCHAR(64)  NOT NULL DEFAULT 'Asia/Shanghai',
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    deleted_at  TIMESTAMPTZ
);

COMMENT ON TABLE  users            IS '用户表（微信静默登录自动创建）';
COMMENT ON COLUMN users.wx_openid  IS '微信小程序 OpenID，全局唯一';
COMMENT ON COLUMN users.timezone   IS '用户所在时区，用于自然日 00:00 切分';

CREATE TRIGGER set_users_updated_at
    BEFORE UPDATE ON users
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();

-- ============================================================================
-- 2. 支出类型表 (categories) —— V1.0 支持系统默认大类 + 用户自定义大类
-- ============================================================================
CREATE TABLE categories (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT       REFERENCES users(id),
    name        VARCHAR(20)  NOT NULL,
    icon        VARCHAR(64)  NOT NULL DEFAULT 'tag-default',
    sort_order  INT          NOT NULL DEFAULT 100,
    is_system   BOOLEAN      NOT NULL DEFAULT FALSE,
    is_fallback BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    deleted_at  TIMESTAMPTZ,

    CONSTRAINT chk_categories_system_owner CHECK (
        (is_system = TRUE  AND user_id IS NULL) OR
        (is_system = FALSE AND user_id IS NOT NULL)
    )
);

COMMENT ON TABLE  categories             IS '支出类型大类表（系统默认 + 用户自定义）';
COMMENT ON COLUMN categories.user_id     IS '系统默认分类为 NULL；用户自定义分类为对应 user_id';
COMMENT ON COLUMN categories.is_fallback IS '是否为兜底“其他”分类（不可删除）';

-- 系统默认分类名称唯一（仅针对未删除记录）
CREATE UNIQUE INDEX uk_categories_system_name
    ON categories (LOWER(name))
    WHERE is_system = TRUE AND deleted_at IS NULL;

-- 同一用户下自定义分类名称唯一（仅针对未删除记录）
CREATE UNIQUE INDEX uk_categories_user_name
    ON categories (user_id, LOWER(name))
    WHERE is_system = FALSE AND deleted_at IS NULL;

-- 查询用户可见分类列表的辅助索引
CREATE INDEX idx_categories_user_sort
    ON categories (user_id, sort_order ASC, id ASC)
    WHERE deleted_at IS NULL;

CREATE TRIGGER set_categories_updated_at
    BEFORE UPDATE ON categories
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();

-- ============================================================================
-- 3. 系统默认标签模板表 (system_tag_templates)
-- 新用户首次静默登录注册时，由服务端按此模板批量初始化用户的初始标签
-- ============================================================================
CREATE TABLE system_tag_templates (
    id                  BIGSERIAL PRIMARY KEY,
    name                VARCHAR(24) NOT NULL UNIQUE,
    default_category_id BIGINT      REFERENCES categories(id),
    sort_order          INT         NOT NULL DEFAULT 100
);

COMMENT ON TABLE system_tag_templates IS '新用户注册时的默认标签初始化模板';

-- ============================================================================
-- 4. 用户标签表 (tags)
-- ============================================================================
CREATE TABLE tags (
    id                  BIGSERIAL PRIMARY KEY,
    user_id             BIGINT      NOT NULL REFERENCES users(id),
    name                VARCHAR(24) NOT NULL,
    default_category_id BIGINT      REFERENCES categories(id),
    usage_count         INT         NOT NULL DEFAULT 0 CHECK (usage_count >= 0),
    last_used_at        TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at          TIMESTAMPTZ
);

COMMENT ON TABLE  tags                     IS '用户消费标签表（支持多标签细分与排除统计）';
COMMENT ON COLUMN tags.default_category_id IS '可选关联默认大类，用于按分类推荐标签';
COMMENT ON COLUMN tags.usage_count         IS '累计使用次数（用于常用排序）';
COMMENT ON COLUMN tags.last_used_at        IS '最近一次使用时间（用于首页最近标签排序）';

-- 同一用户下未删除标签名称唯一（忽略大小写）
CREATE UNIQUE INDEX uk_tags_user_name
    ON tags (user_id, LOWER(name))
    WHERE deleted_at IS NULL;

-- 首页“最近使用标签”与“常用标签”高效排序索引
CREATE INDEX idx_tags_user_recent
    ON tags (user_id, last_used_at DESC NULLS LAST, usage_count DESC, id ASC)
    WHERE deleted_at IS NULL;

CREATE TRIGGER set_tags_updated_at
    BEFORE UPDATE ON tags
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();

-- ============================================================================
-- 5. 支出记录表 (expenses)
-- ============================================================================
CREATE TABLE expenses (
    id                BIGSERIAL PRIMARY KEY,
    user_id           BIGINT       NOT NULL REFERENCES users(id),
    category_id       BIGINT       NOT NULL REFERENCES categories(id),
    amount_cents      BIGINT       NOT NULL CHECK (amount_cents > 0 AND amount_cents <= 99999999),
    expense_date      DATE         NOT NULL,
    expense_time      TIMESTAMPTZ  NOT NULL,
    note              VARCHAR(120) NOT NULL DEFAULT '',
    source            VARCHAR(20)  NOT NULL DEFAULT 'miniprogram'
                      CHECK (source IN ('miniprogram', 'mcp', 'import')),
    client_request_id VARCHAR(64),
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    deleted_at        TIMESTAMPTZ
);

COMMENT ON TABLE  expenses                   IS '支出账单主表';
COMMENT ON COLUMN expenses.amount_cents      IS '消费金额（整型，单位：分；如 ¥12.50 存为 1250）';
COMMENT ON COLUMN expenses.expense_date      IS '账单归属自然日（按用户时区计算，YYYY-MM-DD）';
COMMENT ON COLUMN expenses.expense_time      IS '消费实际发生时间（含时区）';
COMMENT ON COLUMN expenses.source            IS '记录来源：miniprogram / mcp / import';
COMMENT ON COLUMN expenses.client_request_id IS '客户端幂等请求 UUID，防止弱网/Agent 重试重复入账';

-- 弱网重试与 MCP 写入幂等唯一索引（涵盖已软删除记录，防止延迟重试复活）
CREATE UNIQUE INDEX uk_expenses_user_client_req
    ON expenses (user_id, client_request_id)
    WHERE client_request_id IS NOT NULL;

-- 核心查询索引：今日账单、历史单日、周/月统计范围扫描
CREATE INDEX idx_expenses_user_date_time
    ON expenses (user_id, expense_date DESC, expense_time DESC)
    WHERE deleted_at IS NULL;

-- 分类筛选与统计索引
CREATE INDEX idx_expenses_user_category_date
    ON expenses (user_id, category_id, expense_date DESC)
    WHERE deleted_at IS NULL;

CREATE TRIGGER set_expenses_updated_at
    BEFORE UPDATE ON expenses
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();

-- ============================================================================
-- 6. 账单-标签关联表 (expense_tags) —— N:M 多标签关系
-- ============================================================================
CREATE TABLE expense_tags (
    expense_id BIGINT      NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    tag_id     BIGINT      NOT NULL REFERENCES tags(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (expense_id, tag_id)
);

COMMENT ON TABLE expense_tags IS '支出记录与标签多对多关联表';

-- 反向索引：加速标签明细查询与 NOT EXISTS 排除标签统计
CREATE INDEX idx_expense_tags_tag_expense
    ON expense_tags (tag_id, expense_id);

-- ============================================================================
-- 7. 常用筛选/排除预设表 (filter_presets) —— V2.0 启用
-- ============================================================================
CREATE TABLE filter_presets (
    id            BIGSERIAL PRIMARY KEY,
    user_id       BIGINT      NOT NULL REFERENCES users(id),
    name          VARCHAR(32) NOT NULL,
    filter_config JSONB       NOT NULL DEFAULT '{}'::jsonb,
    sort_order    INT         NOT NULL DEFAULT 100,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    deleted_at    TIMESTAMPTZ
);

COMMENT ON TABLE  filter_presets               IS '用户保存的常用统计筛选/排除预设组（V2.0）';
COMMENT ON COLUMN filter_presets.filter_config IS 'JSON 配置，如 {"exclude_tag_ids":[1,3,5],"category_ids":[]}';

CREATE UNIQUE INDEX uk_filter_presets_user_name
    ON filter_presets (user_id, LOWER(name))
    WHERE deleted_at IS NULL;

CREATE TRIGGER set_filter_presets_updated_at
    BEFORE UPDATE ON filter_presets
    FOR EACH ROW EXECUTE FUNCTION trigger_set_updated_at();

-- ============================================================================
-- 8. MCP / 外部接入令牌表 (api_tokens) —— V2.0 启用
-- ============================================================================
CREATE TABLE api_tokens (
    id           BIGSERIAL PRIMARY KEY,
    user_id      BIGINT      NOT NULL REFERENCES users(id),
    name         VARCHAR(40) NOT NULL,
    token_prefix VARCHAR(16) NOT NULL,
    token_hash   CHAR(64)    NOT NULL UNIQUE,
    scopes       VARCHAR(64) NOT NULL DEFAULT 'read,write',
    last_used_at TIMESTAMPTZ,
    expires_at   TIMESTAMPTZ,
    revoked_at   TIMESTAMPTZ,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE  api_tokens              IS '个人访问令牌表（供云端 MCP Server / AI Agent 鉴权）';
COMMENT ON COLUMN api_tokens.token_prefix IS '令牌明文前缀（如 qba_live_a1b2），用于前端展示识别';
COMMENT ON COLUMN api_tokens.token_hash   IS '原始令牌的 SHA-256 哈希值，服务端绝不存明文';

CREATE INDEX idx_api_tokens_user_active
    ON api_tokens (user_id, created_at DESC)
    WHERE revoked_at IS NULL;

-- ============================================================================
-- 9. 初始化种子数据：9 个系统默认支出类型 + 常用标签模板
-- ============================================================================
INSERT INTO categories (user_id, name, icon, sort_order, is_system, is_fallback) VALUES
    (NULL, '餐饮',   'food',      10, TRUE, FALSE),
    (NULL, '交通',   'transit',   20, TRUE, FALSE),
    (NULL, '购物',   'shopping',  30, TRUE, FALSE),
    (NULL, '娱乐',   'game',      40, TRUE, FALSE),
    (NULL, '日用品', 'daily',     50, TRUE, FALSE),
    (NULL, '居住',   'home',      60, TRUE, FALSE),
    (NULL, '医疗',   'medical',   70, TRUE, FALSE),
    (NULL, '学习',   'study',     80, TRUE, FALSE),
    (NULL, '其他',   'other',    999, TRUE, TRUE);

INSERT INTO system_tag_templates (name, default_category_id, sort_order)
SELECT v.tag_name, c.id, v.sort_order
FROM (VALUES
    ('早餐',   '餐饮',   10),
    ('午餐',   '餐饮',   20),
    ('晚餐',   '餐饮',   30),
    ('外卖',   '餐饮',   40),
    ('水果',   '餐饮',   50),
    ('蔬菜',   '餐饮',   60),
    ('肉类',   '餐饮',   70),
    ('奶茶',   '餐饮',   80),
    ('零食',   '餐饮',   90),
    ('地铁',   '交通',  100),
    ('公交',   '交通',  110),
    ('打车',   '交通',  120),
    ('高铁',   '交通',  130),
    ('房租',   '居住',  140),
    ('水电',   '居住',  150),
    ('超市',   '日用品', 160),
    ('网购',   '购物',  170)
) AS v(tag_name, cat_name, sort_order)
JOIN categories c ON c.name = v.cat_name AND c.is_system = TRUE;

-- Apply once to existing PostgreSQL databases before using keyed expense edits.
CREATE TABLE IF NOT EXISTS expense_patch_requests (
    user_id BIGINT NOT NULL REFERENCES users(id),
    client_request_id VARCHAR(64) NOT NULL,
    expense_id BIGINT NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, client_request_id)
);
