ALTER TABLE categories DROP CONSTRAINT chk_categories_system_owner,
    ADD CONSTRAINT chk_categories_ledger_owner CHECK (is_system = (ledger_id IS NULL));
ALTER TABLE tags ALTER COLUMN ledger_id SET NOT NULL, ALTER COLUMN user_id DROP NOT NULL,
    ADD UNIQUE (ledger_id, id);
ALTER TABLE expenses ALTER COLUMN ledger_id SET NOT NULL, ALTER COLUMN user_id DROP NOT NULL,
    ALTER COLUMN created_by_user_id SET NOT NULL, ADD UNIQUE (ledger_id, id),
    ADD FOREIGN KEY (ledger_id, created_by_user_id) REFERENCES ledger_members(ledger_id, user_id);
ALTER TABLE expense_tags ALTER COLUMN ledger_id SET NOT NULL,
    ADD FOREIGN KEY (ledger_id, expense_id) REFERENCES expenses(ledger_id, id) ON DELETE CASCADE,
    ADD FOREIGN KEY (ledger_id, tag_id) REFERENCES tags(ledger_id, id);
ALTER TABLE expense_patch_requests DROP CONSTRAINT expense_patch_requests_pkey,
    ALTER COLUMN user_id DROP NOT NULL, ADD UNIQUE (user_id, client_request_id),
    ADD PRIMARY KEY (ledger_id, client_request_id),
    ADD FOREIGN KEY (ledger_id, expense_id) REFERENCES expenses(ledger_id, id) ON DELETE CASCADE;

CREATE UNIQUE INDEX uk_expenses_ledger_client_req ON expenses(ledger_id, client_request_id)
    WHERE client_request_id IS NOT NULL;
CREATE UNIQUE INDEX uk_categories_ledger_name ON categories(ledger_id, lower(name))
    WHERE NOT is_system AND deleted_at IS NULL;
CREATE UNIQUE INDEX uk_tags_ledger_name ON tags(ledger_id, lower(name)) WHERE deleted_at IS NULL;
CREATE INDEX idx_expenses_ledger_date_time ON expenses(ledger_id, expense_date DESC, expense_time DESC)
    WHERE deleted_at IS NULL;
CREATE INDEX idx_expenses_ledger_category_date ON expenses(ledger_id, category_id, expense_date DESC)
    WHERE deleted_at IS NULL;
CREATE INDEX idx_categories_ledger_order ON categories(ledger_id, sort_order, id) WHERE deleted_at IS NULL;
CREATE INDEX idx_tags_ledger_recent ON tags(ledger_id, last_used_at DESC NULLS LAST, usage_count DESC, id)
    WHERE deleted_at IS NULL;

CREATE FUNCTION enforce_category_ledger() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE category_key bigint;
BEGIN
    IF TG_TABLE_NAME = 'expenses' THEN
        category_key := NEW.category_id;
    ELSE
        category_key := NEW.default_category_id;
    END IF;
    IF category_key IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM categories WHERE id = category_key AND (is_system OR ledger_id = NEW.ledger_id)
    ) THEN
        RAISE EXCEPTION 'category outside ledger' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER z_enforce_category_ledger BEFORE INSERT OR UPDATE OF category_id, ledger_id ON expenses
    FOR EACH ROW EXECUTE FUNCTION enforce_category_ledger();
CREATE TRIGGER z_enforce_category_ledger BEFORE INSERT OR UPDATE OF default_category_id, ledger_id ON tags
    FOR EACH ROW EXECUTE FUNCTION enforce_category_ledger();

CREATE FUNCTION prevent_category_ledger_move() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.ledger_id, NEW.is_system) IS DISTINCT FROM (OLD.ledger_id, OLD.is_system) THEN
        RAISE EXCEPTION 'category ownership is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER prevent_category_ledger_move AFTER UPDATE OF ledger_id, user_id, is_system ON categories
    FOR EACH ROW EXECUTE FUNCTION prevent_category_ledger_move();

CREATE FUNCTION prevent_expense_owner_move() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.ledger_id, NEW.created_by_user_id) IS DISTINCT FROM (OLD.ledger_id, OLD.created_by_user_id) THEN
        RAISE EXCEPTION 'expense ownership is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER prevent_expense_owner_move AFTER UPDATE OF ledger_id, user_id, created_by_user_id ON expenses
    FOR EACH ROW EXECUTE FUNCTION prevent_expense_owner_move();
