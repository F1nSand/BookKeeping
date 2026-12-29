from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.principal import Principal
from app.db.uow import ledger_read, ledger_write

from .support import PostgresCase


class TransactionTests(PostgresCase):
    def test_only_transient_sqlstates_are_retried(self):
        async def scenario():
            async with self.sessions() as db:
                for state, expected in (("40P01", 3), ("23505", 1), ("57014", 1)):
                    calls = 0

                    @ledger_write
                    async def fail(session, ledger, code):
                        nonlocal calls
                        calls += 1
                        await session.execute(text(
                            f"DO $$ BEGIN RAISE EXCEPTION 'fixture' USING ERRCODE='{code}'; END $$"
                        ))

                    with self.assertRaises(DBAPIError) as caught:
                        await fail(db, Principal(self.user_id), None, state)
                    self.assertEqual(caught.exception.orig.sqlstate, state)
                    self.assertEqual(calls, expected)
                    self.assertFalse(db.in_transaction())

        self.runner.run(scenario())

    def test_exact_restore_window(self):
        from app.repositories.expenses_write import restore_expense

        ledger_id = self.personal(self.user_id)
        expense_id = self.expense(self.fallback_id)

        async def check():
            async with self.sessions() as db, db.begin():
                for hours, expected in [(24, expense_id), (25, None)]:
                    await db.execute(text("""
                        UPDATE expenses SET deleted_at=now()-:hours*interval '1 hour' WHERE id=:id
                    """), {"hours": hours, "id": expense_id})
                    self.assertEqual(await restore_expense(db, ledger_id, expense_id), expected)

        self.runner.run(check())

    def test_lock_and_snapshot(self):
        self.runner.run(self.check_transactions())

    async def check_transactions(self):
        actor = Principal(self.user_id)
        expense_id = self.expense(self.fallback_id)
        calls = 0

        @ledger_write
        async def operation(db, ledger, release):
            nonlocal calls
            calls += 1
            if release and calls == 2:
                self.sql.execute("ROLLBACK")
            await db.execute(text("SET LOCAL lock_timeout='40ms'"))
            await db.execute(text("UPDATE expenses SET version=version+1 WHERE id=:id"), {"id": expense_id})

        async with self.sessions() as db:
            for release in (True, False):
                calls = 0
                self.sql.execute("BEGIN")
                self.sql.execute("SELECT id FROM expenses FOR UPDATE")
                if release:
                    await operation(db, actor, None, True)
                    self.assertEqual(calls, 2)
                else:
                    with self.assertRaises(DBAPIError) as error:
                        await operation(db, actor, None, False)
                    self.assertEqual(error.exception.orig.sqlstate, "55P03")
                    self.assertEqual(calls, 3)
                    self.sql.execute("ROLLBACK")
            async with ledger_read(db, actor):
                self.assertEqual(await db.scalar(text("SHOW transaction_isolation")), "repeatable read")
                self.assertEqual(await db.scalar(text("SELECT version FROM expenses")), 2)
                self.sql.execute("UPDATE expenses SET version=3")
                self.assertEqual(await db.scalar(text("SELECT version FROM expenses")), 2)
            async with db.begin():
                self.assertEqual(await db.scalar(text("SHOW transaction_isolation")), "read committed")
                self.assertEqual(await db.scalar(text("SHOW timezone")), "UTC")
                self.assertEqual(await db.scalar(text("SHOW lock_timeout")), "5s")
                self.assertEqual(await db.scalar(text("SHOW statement_timeout")), "8s")
                self.assertEqual(await db.scalar(text("SELECT version FROM expenses")), 3)
