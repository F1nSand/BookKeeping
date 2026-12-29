"""Explicit 1001 → 2000 fields in foreign-key order. Identifiers never come from user input."""

COLUMNS = {
    "users": ["id", "wx_openid", "wx_unionid", "nickname", "avatar_url", "timezone", "created_at", "updated_at", "deleted_at"],
    "ledgers": ["id", "kind", "personal_owner_user_id", "name", "timezone"],
    "ledger_members": ["ledger_id", "user_id", "role", "left_at"],
    "ledger_roster_locks": ["ledger_id"],
    "categories": ["id", "ledger_id", "name", "icon", "sort_order", "is_system", "is_fallback", "created_at", "updated_at", "deleted_at"],
    "system_tag_templates": ["id", "name", "default_category_id", "sort_order"],
    "tags": ["id", "ledger_id", "name", "default_category_id", "usage_count", "last_used_at", "created_at", "updated_at", "deleted_at"],
    "expenses": ["id", "ledger_id", "created_by_user_id", "category_id", "amount_cents", "expense_date", "expense_time", "note", "source", "client_request_id", "version", "created_at", "updated_at", "deleted_at"],
    "expense_tags": ["ledger_id", "expense_id", "tag_id", "created_at"],
    "expense_patch_requests": ["ledger_id", "client_request_id", "expense_id", "created_at"],
    "ledger_invites": ["id", "ledger_id", "created_by_user_id", "code", "expires_at", "max_uses", "used_count", "revoked_at", "created_at"],
    "filter_presets": ["id", "ledger_id", "name", "filter_config", "sort_order", "created_at", "updated_at", "deleted_at"],
    "api_tokens": ["id", "user_id", "name", "token_prefix", "token_hash", "scopes", "default_ledger_id", "expires_at", "last_used_at", "revoked_at", "created_at"],
}
