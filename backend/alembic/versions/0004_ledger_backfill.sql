INSERT INTO ledgers(kind, personal_owner_user_id)
SELECT 'personal', id FROM users
ON CONFLICT (personal_owner_user_id) WHERE personal_owner_user_id IS NOT NULL DO NOTHING;
INSERT INTO ledger_members(ledger_id, user_id, role)
SELECT id, personal_owner_user_id, 'admin' FROM ledgers WHERE kind = 'personal'
ON CONFLICT DO NOTHING;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM expenses e JOIN categories c ON c.id = e.category_id
               WHERE NOT c.is_system AND e.user_id IS DISTINCT FROM c.user_id)
        OR EXISTS (SELECT 1 FROM tags t JOIN categories c ON c.id = t.default_category_id
                   WHERE NOT c.is_system AND t.user_id IS DISTINCT FROM c.user_id)
        OR EXISTS (SELECT 1 FROM expense_tags l JOIN expenses e ON e.id = l.expense_id
                   JOIN tags t ON t.id = l.tag_id WHERE e.user_id IS DISTINCT FROM t.user_id)
        OR EXISTS (SELECT 1 FROM expense_patch_requests p JOIN expenses e ON e.id = p.expense_id
                   WHERE p.user_id IS DISTINCT FROM e.user_id) THEN
        RAISE EXCEPTION 'legacy data has cross-owner associations';
    END IF;
END;
$$;

-- Preserve the existing updated_at values during backfill.
ALTER TABLE categories DISABLE TRIGGER set_categories_updated_at;
ALTER TABLE tags DISABLE TRIGGER set_tags_updated_at;
ALTER TABLE expenses DISABLE TRIGGER set_expenses_updated_at;
UPDATE categories c SET ledger_id = l.id FROM ledgers l WHERE c.user_id = l.personal_owner_user_id;
UPDATE tags t SET ledger_id = l.id FROM ledgers l WHERE t.user_id = l.personal_owner_user_id;
UPDATE expenses e SET ledger_id = l.id, created_by_user_id = e.user_id
FROM ledgers l WHERE e.user_id = l.personal_owner_user_id;
UPDATE expense_tags et SET ledger_id = e.ledger_id FROM expenses e WHERE e.id = et.expense_id;
UPDATE expense_patch_requests p SET ledger_id = l.id FROM ledgers l WHERE p.user_id = l.personal_owner_user_id;
ALTER TABLE categories ENABLE TRIGGER set_categories_updated_at;
ALTER TABLE tags ENABLE TRIGGER set_tags_updated_at;
ALTER TABLE expenses ENABLE TRIGGER set_expenses_updated_at;
