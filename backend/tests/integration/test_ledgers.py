import asyncio
from datetime import date
from uuid import uuid4

from psycopg import IntegrityError
from psycopg.errors import CheckViolation
from sqlalchemy import text

from app.core.exceptions import ApiError
from app.core.principal import Principal
from app.db.expense_filter import ExpenseFilter
from app.db.uow import ledger_read
from app.repositories.ledgers import authorize, leave
from app.schemas.expense import ExpenseCreate, ExpenseUpdate, SharedExpense
from app.services import expense_service, stats_service

from .support import PostgresCase


class LedgerTests(PostgresCase):
    def test_shared_isolation_version_and_revocation(self):
        self.runner.run(self.check_shared())

    async def check_shared(self):
        ledger_id = self.sql.execute("INSERT INTO ledgers(kind) VALUES ('shared') RETURNING id").fetchone()[0]
        self.sql.execute(
            "INSERT INTO ledger_members(ledger_id, user_id, role) VALUES (%s, %s, 'admin'), (%s, %s, 'member')",
            (ledger_id, self.user_id, ledger_id, self.other_id),
        )
        first, second = Principal(self.user_id), Principal(self.other_id)
        body = ExpenseCreate.model_validate({
            "client_request_id": str(uuid4()), "amount_cents": 199,
            "category_id": self.fallback_id, "expense_date": "2026-11-30",
            "expense_time": "2026-11-30T12:00:00+08:00", "tag_names": ["共同"],
        })

        async def create(actor, ledger):
            async with self.sessions() as db:
                return await expense_service.create_expense(db, actor, ledger, body)

        shared, replay = await asyncio.gather(create(first, ledger_id), create(second, ledger_id))
        self.assertIsInstance(shared, SharedExpense)
        self.assertEqual(shared.version, 1)
        self.assertEqual(shared.id, replay.id)
        third_user = self.user("shared-observer")
        self.sql.execute(
            "INSERT INTO ledger_members (ledger_id, user_id, role) VALUES (%s, %s, 'member')",
            (ledger_id, third_user),
        )
        async with self.sessions() as db:
            with self.assertRaises(ApiError) as forbidden:
                await expense_service.delete_expense(db, Principal(third_user), ledger_id, shared.id)
            self.assertEqual(forbidden.exception.status, 403)
        personal = await create(first, None)
        self.assertNotEqual(personal.id, shared.id)
        page = (await self.request("GET", "expenses"))["data"]
        self.assertEqual([item["id"] for item in page["items"]], [personal.id])
        self.assertEqual(self.sql.execute(
            "SELECT count(*) FROM expenses WHERE ledger_id = %s", (ledger_id,),
        ).fetchone()[0], 1)

        async def edit(actor, request, expected):
            async with self.sessions() as db:
                return await expense_service.update_expense(
                    db, actor, ledger_id, shared.id, request, expected_version=expected,
                )

        edits = [ExpenseUpdate(client_request_id=uuid4(), amount_cents=300 + offset) for offset in range(2)]
        results = await asyncio.gather(edit(first, edits[0], 1), edit(second, edits[1], 1), return_exceptions=True)
        winner = next(index for index, result in enumerate(results) if isinstance(result, SharedExpense))
        self.assertEqual(results[1 - winner].status, 409)
        self.assertEqual((await edit(first, edits[winner], 1)).version, 2)

        authorized = asyncio.Event()
        release = asyncio.Event()

        async def in_flight():
            async with self.sessions() as db, db.begin():
                await authorize(db, second, ledger_id, write=True)
                authorized.set()
                await release.wait()
                await db.execute(text("UPDATE expenses SET amount_cents = 777 WHERE id = :id"), {"id": shared.id})

        async def revoke():
            await authorized.wait()
            async with self.sessions() as db, db.begin():
                await leave(db, ledger_id, second.user_id)

        pending_write = asyncio.create_task(in_flight())
        await authorized.wait()
        pending_leave = asyncio.create_task(revoke())
        try:
            done, _ = await asyncio.wait({pending_leave}, timeout=0.1)
            self.assertFalse(done)
        finally:
            release.set()
            await asyncio.gather(pending_write, pending_leave)
        for write in (False, True):
            async with self.sessions() as db, db.begin():
                with self.assertRaises(ApiError) as rejected:
                    await authorize(db, second, ledger_id, write=write)
                self.assertEqual(rejected.exception.status, 403)
        with self.assertRaises(ApiError) as rejected:
            await edit(second, edits[winner], 1)
        self.assertEqual(rejected.exception.status, 403)
        async with self.sessions() as db, ledger_read(db, first, ledger_id) as ledger:
            overview = await stats_service.overview(
                db, ledger, ExpenseFilter(date(2026, 11, 30), date(2026, 11, 30)),
            )
        self.assertEqual(overview.summary.net_total_cents, 777)
        self.assertEqual(overview.summary.net_count, 1)

    def test_empty_updates_and_cross_ledger_link(self):
        self.runner.run(self.check_links())

    async def check_links(self):
        category = (await self.request("POST", "categories", 201, json={"name": "私有"}))["data"]
        self.assertEqual((await self.request("PATCH", f"categories/{category['id']}", json={}))["data"], category)
        await self.request("PATCH", f"categories/{self.fallback_id}", 403, json={})
        tag = (await self.request("POST", "tags", json={"name": "私有"}))["data"]
        read = (await self.request("PATCH", f"tags/{tag['id']}", json={}))["data"]
        self.assertEqual(read["id"], tag["id"])
        other_expense_id = self.expense(self.fallback_id, self.other_id)
        for scope in (self.personal(self.other_id), self.personal(self.user_id)):
            with self.assertRaises(IntegrityError):
                self.sql.execute(
                    "INSERT INTO expense_tags (ledger_id, expense_id, tag_id) VALUES (%s, %s, %s)",
                    (scope, other_expense_id, tag["id"]),
                )
        with self.assertRaises(CheckViolation) as invalid_scope:
            self.expense(category["id"], self.other_id)
        self.assertEqual(invalid_scope.exception.sqlstate, "23514")

    def test_same_actor_can_write_two_unrelated_expenses(self):
        self.runner.run(self.check_independent_writes())

    async def check_independent_writes(self):
        actor = Principal(self.user_id)
        base = {
            "amount_cents": 250, "category_id": self.fallback_id,
            "expense_date": "2026-11-30", "expense_time": "2026-11-30T11:00:00+08:00",
        }

        async def create():
            async with self.sessions() as db:
                body = ExpenseCreate.model_validate({**base, "client_request_id": str(uuid4())})
                return await expense_service.create_expense(db, actor, None, body)

        first = await create()
        async with self.sessions() as db, db.begin():
            ledger = await authorize(db, actor, write=True)
            await db.execute(text("SELECT id FROM expenses WHERE id = :id AND ledger_id = :ledger FOR UPDATE"),
                             {"id": first.id, "ledger": ledger.id})
            other = await asyncio.wait_for(create(), timeout=3)
            self.assertNotEqual(first.id, other.id)

        key = str(uuid4())
        await self.request("PATCH", f"expenses/{first.id}", json={"client_request_id": key, "amount_cents": 123})
        conflict = await self.request(
            "PATCH", f"expenses/{other.id}", 409, json={"client_request_id": key, "amount_cents": 456},
        )
        self.assertEqual(conflict["code"], 40901)
