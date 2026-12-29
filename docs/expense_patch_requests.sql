-- [ARCHIVED / SUPERSEDED] 仅供历史查阅，请勿直接执行。
-- 当前权威数据库为 PostgreSQL 16，此表已合并入 ../backend/alembic/versions/2000_pg_baseline.sql
-- Apply once to existing PostgreSQL databases before using keyed expense edits.
CREATE TABLE IF NOT EXISTS expense_patch_requests (
    user_id BIGINT NOT NULL REFERENCES users(id),
    client_request_id VARCHAR(64) NOT NULL,
    expense_id BIGINT NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    PRIMARY KEY (user_id, client_request_id)
);
