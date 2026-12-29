-- MySQL 8.0.17+. Select an empty database before executing. All application timestamps are UTC.
SET NAMES utf8mb4;
SET time_zone = '+00:00';

CREATE TABLE users (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    wx_openid VARCHAR(128) NOT NULL UNIQUE,
    wx_unionid VARCHAR(128),
    nickname VARCHAR(64) NOT NULL DEFAULT '',
    avatar_url VARCHAR(512) NOT NULL DEFAULT '',
    timezone VARCHAR(64) NOT NULL DEFAULT 'Asia/Shanghai',
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    deleted_at DATETIME(6)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE ledgers (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    kind VARCHAR(8) NOT NULL,
    personal_owner_user_id BIGINT UNIQUE,
    name VARCHAR(64) NOT NULL DEFAULT '',
    timezone VARCHAR(64) NOT NULL DEFAULT 'Asia/Shanghai',
    CHECK (kind IN ('personal', 'shared')),
    CHECK ((kind = 'personal') = (personal_owner_user_id IS NOT NULL)),
    FOREIGN KEY (personal_owner_user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE ledger_members (
    ledger_id BIGINT NOT NULL,
    user_id BIGINT NOT NULL,
    role VARCHAR(8) NOT NULL,
    left_at DATETIME(6),
    PRIMARY KEY (ledger_id, user_id),
    KEY ix_members_user (user_id, left_at, ledger_id),
    CHECK (role IN ('admin', 'member')),
    FOREIGN KEY (ledger_id) REFERENCES ledgers(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE ledger_roster_locks (
    ledger_id BIGINT PRIMARY KEY,
    FOREIGN KEY (ledger_id) REFERENCES ledgers(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE categories (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    ledger_id BIGINT,
    name VARCHAR(64) NOT NULL,
    icon VARCHAR(64) NOT NULL DEFAULT 'tag-default',
    sort_order INT NOT NULL DEFAULT 100,
    is_system BOOLEAN NOT NULL DEFAULT FALSE,
    is_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    deleted_at DATETIME(6),
    scope_id BIGINT GENERATED ALWAYS AS (COALESCE(ledger_id, 0)) STORED,
    active_name VARCHAR(64) GENERATED ALWAYS AS (CASE WHEN deleted_at IS NULL THEN LOWER(name) END),
    active_fallback TINYINT GENERATED ALWAYS AS (CASE WHEN is_fallback AND deleted_at IS NULL THEN 1 END),
    UNIQUE KEY uk_categories_scope (id, scope_id),
    UNIQUE KEY uk_categories_active_name (scope_id, active_name),
    UNIQUE KEY uk_categories_fallback (active_fallback),
    KEY ix_categories_list (ledger_id, deleted_at, sort_order, id),
    CHECK (is_system = (ledger_id IS NULL)),
    CHECK (is_fallback IN (0, 1) AND (NOT is_fallback OR is_system)),
    FOREIGN KEY (ledger_id) REFERENCES ledgers(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE system_tag_templates (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(64) NOT NULL UNIQUE,
    default_category_id BIGINT,
    sort_order INT NOT NULL DEFAULT 100,
    FOREIGN KEY (default_category_id) REFERENCES categories(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE tags (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    ledger_id BIGINT NOT NULL,
    name VARCHAR(64) NOT NULL,
    default_category_id BIGINT,
    category_scope_id BIGINT NOT NULL DEFAULT 0,
    usage_count INT NOT NULL DEFAULT 0,
    last_used_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    deleted_at DATETIME(6),
    active_name VARCHAR(64) GENERATED ALWAYS AS (CASE WHEN deleted_at IS NULL THEN LOWER(name) END),
    UNIQUE KEY uk_tags_scope (ledger_id, id),
    UNIQUE KEY uk_tags_ledger_name (ledger_id, active_name),
    KEY ix_tags_recent (ledger_id, deleted_at, last_used_at DESC, usage_count DESC, id),
    CHECK (usage_count >= 0),
    CHECK (category_scope_id = 0 OR category_scope_id = ledger_id),
    FOREIGN KEY (ledger_id) REFERENCES ledgers(id),
    FOREIGN KEY (default_category_id, category_scope_id) REFERENCES categories(id, scope_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE expenses (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    ledger_id BIGINT NOT NULL,
    created_by_user_id BIGINT NOT NULL,
    category_id BIGINT NOT NULL,
    category_scope_id BIGINT NOT NULL DEFAULT 0,
    amount_cents BIGINT NOT NULL,
    expense_date DATE NOT NULL,
    expense_time DATETIME(6) NOT NULL,
    note VARCHAR(120) NOT NULL DEFAULT '',
    source VARCHAR(20) NOT NULL DEFAULT 'miniprogram',
    client_request_id VARCHAR(64),
    version BIGINT NOT NULL DEFAULT 1,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    deleted_at DATETIME(6),
    UNIQUE KEY uk_expenses_scope (ledger_id, id),
    UNIQUE KEY uk_expenses_ledger_client_req (ledger_id, client_request_id),
    KEY ix_expenses_date (ledger_id, deleted_at, expense_date, expense_time DESC, id DESC),
    KEY ix_expenses_category_date (ledger_id, deleted_at, category_id, expense_date),
    KEY ix_expenses_creator_date (ledger_id, created_by_user_id, deleted_at, expense_date),
    CHECK (amount_cents BETWEEN 1 AND 99999999),
    CHECK (source IN ('miniprogram', 'mcp', 'import')),
    CHECK (version >= 1),
    CHECK (category_scope_id = 0 OR category_scope_id = ledger_id),
    FOREIGN KEY (ledger_id, created_by_user_id) REFERENCES ledger_members(ledger_id, user_id),
    FOREIGN KEY (category_id, category_scope_id) REFERENCES categories(id, scope_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE expense_tags (
    ledger_id BIGINT NOT NULL,
    expense_id BIGINT NOT NULL,
    tag_id BIGINT NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (ledger_id, expense_id, tag_id),
    KEY ix_expense_tags_tag (ledger_id, tag_id, expense_id),
    FOREIGN KEY (ledger_id, expense_id) REFERENCES expenses(ledger_id, id) ON DELETE CASCADE,
    FOREIGN KEY (ledger_id, tag_id) REFERENCES tags(ledger_id, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE expense_patch_requests (
    ledger_id BIGINT NOT NULL,
    client_request_id VARCHAR(64) NOT NULL,
    expense_id BIGINT NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    PRIMARY KEY (ledger_id, client_request_id),
    KEY ix_patch_created_at (created_at),
    FOREIGN KEY (ledger_id, expense_id) REFERENCES expenses(ledger_id, id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE ledger_invites (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    ledger_id BIGINT NOT NULL,
    created_by_user_id BIGINT NOT NULL,
    code VARCHAR(64) NOT NULL UNIQUE,
    expires_at DATETIME(6) NOT NULL,
    max_uses INT,
    used_count INT NOT NULL DEFAULT 0,
    revoked_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY ix_invites_active (ledger_id, revoked_at),
    CHECK (max_uses > 0),
    CHECK (used_count >= 0 AND (max_uses IS NULL OR used_count <= max_uses)),
    FOREIGN KEY (ledger_id, created_by_user_id) REFERENCES ledger_members(ledger_id, user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE filter_presets (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    ledger_id BIGINT NOT NULL,
    name VARCHAR(64) NOT NULL,
    filter_config JSON NOT NULL DEFAULT (JSON_OBJECT()),
    sort_order INT NOT NULL DEFAULT 100,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    updated_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
    deleted_at DATETIME(6),
    active_name VARCHAR(64) GENERATED ALWAYS AS (CASE WHEN deleted_at IS NULL THEN LOWER(name) END),
    UNIQUE KEY uk_filter_presets_name (ledger_id, active_name),
    FOREIGN KEY (ledger_id) REFERENCES ledgers(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

CREATE TABLE api_tokens (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    user_id BIGINT NOT NULL,
    name VARCHAR(64) NOT NULL,
    token_prefix VARCHAR(16) NOT NULL,
    token_hash VARCHAR(128) NOT NULL UNIQUE,
    scopes VARCHAR(64) NOT NULL DEFAULT 'read,write',
    default_ledger_id BIGINT,
    expires_at DATETIME(6),
    last_used_at DATETIME(6),
    revoked_at DATETIME(6),
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    KEY ix_api_tokens_active (user_id, revoked_at, expires_at),
    FOREIGN KEY (user_id) REFERENCES users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;

INSERT INTO categories (id, name, icon, sort_order, is_system, is_fallback) VALUES
    (1, '餐饮', 'food', 10, TRUE, FALSE),
    (2, '交通', 'transit', 20, TRUE, FALSE),
    (3, '购物', 'shopping', 30, TRUE, FALSE),
    (4, '娱乐', 'game', 40, TRUE, FALSE),
    (5, '日用品', 'daily', 50, TRUE, FALSE),
    (6, '居住', 'home', 60, TRUE, FALSE),
    (7, '医疗', 'medical', 70, TRUE, FALSE),
    (8, '学习', 'study', 80, TRUE, FALSE),
    (9, '其他', 'other', 999, TRUE, TRUE);

INSERT INTO system_tag_templates (name, default_category_id, sort_order) VALUES
    ('早餐', 1, 10), ('午餐', 1, 20), ('晚餐', 1, 30), ('外卖', 1, 40), ('水果', 1, 50),
    ('蔬菜', 1, 60), ('肉类', 1, 70), ('奶茶', 1, 80), ('零食', 1, 90),
    ('地铁', 2, 100), ('公交', 2, 110), ('打车', 2, 120), ('高铁', 2, 130),
    ('房租', 6, 140), ('水电', 6, 150), ('超市', 5, 160), ('网购', 3, 170);

-- Alembic stamp for manual installation
CREATE TABLE alembic_version (
    version_num VARCHAR(32) NOT NULL PRIMARY KEY
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_bin;
INSERT INTO alembic_version (version_num) VALUES ('1001_api_token_default_ledger');
COMMIT;
