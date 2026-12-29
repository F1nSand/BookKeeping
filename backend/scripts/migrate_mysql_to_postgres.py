"""Run as python -m scripts.migrate_mysql_to_postgres [--apply] from backend/."""
import argparse
import json
import os
import sys
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime
from decimal import Decimal

import psycopg
import pymysql
from psycopg import sql
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.config import Settings
from app.db.session import connection_args
from scripts.columns import COLUMNS

IGNORED = {
    "categories": {"scope_id", "active_name", "active_fallback"},
    "tags": {"category_scope_id", "active_name"},
    "expenses": {"category_scope_id"},
    "filter_presets": {"active_name"},
}


class MigrationError(Exception):
    """Only fixed diagnostic labels and allowlisted identifiers may appear here."""


def source_connection(dsn):
    url = make_url(dsn)
    if (url.drivername not in {"mysql", "mysql+pymysql", "mysql+asyncmy"}
            or url.host not in {"127.0.0.1", "localhost", "::1"} or not url.database
            or set(url.query) - {"charset"}):
        raise MigrationError("Use a loopback MySQL connection or local tunnel")
    return pymysql.connect(host=url.host, port=url.port or 3306, user=url.username,
                           password=url.password or "", database=url.database, charset="utf8mb4",
                           connect_timeout=5, read_timeout=120, autocommit=True)


def normalize(column, value):
    if value is None:
        return None
    if column in ("is_system", "is_fallback"):
        if value not in (0, 1):
            raise MigrationError("Invalid boolean")
        return bool(value)
    if column.endswith("_at") or column == "expense_time":
        if not isinstance(value, datetime):
            raise MigrationError("Invalid timestamp")
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    if column == "expense_date" and type(value) is not date:
        raise MigrationError("Invalid business date")
    if isinstance(value, str) and "\x00" in value:
        raise MigrationError("PostgreSQL text cannot contain NUL")
    return value


def snapshot(mysql):
    data = {}
    with mysql.cursor() as cur:
        cur.execute("SET time_zone = '+00:00'")
        cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        cur.execute("SELECT version_num FROM alembic_version")
        if cur.fetchall() != (("1001_api_token_default_ledger",),):
            raise MigrationError("Unexpected MySQL revision")
        cur.execute("SELECT table_name, engine FROM information_schema.tables WHERE table_schema=DATABASE()")
        if dict(cur.fetchall()) != dict.fromkeys([*COLUMNS, "alembic_version"], "InnoDB"):
            raise MigrationError("Unexpected MySQL tables or engines")
        for table, fields in COLUMNS.items():
            cur.execute(f"SHOW COLUMNS FROM {table}")
            if {row[0] for row in cur} != set(fields) | IGNORED.get(table, set()):
                raise MigrationError(f"{table}: unexpected MySQL columns")
            cur.execute(f"SELECT {', '.join(fields)} FROM {table}")
            data[table] = [tuple(normalize(k, v) for k, v in zip(fields, row, strict=True)) for row in cur]
    mysql.rollback()
    return data


def check_source(pg, data):
    shared = {row[0] for row in data["ledgers"] if row[1] == "shared"}
    if shared != {row[0] for row in data["ledger_roster_locks"]}:
        raise MigrationError("ledger_roster_locks: shared ledger mismatch")
    categories = [dict(zip(COLUMNS["categories"], row, strict=True)) for row in data["categories"]]
    if sum(c["is_fallback"] and c["deleted_at"] is None for c in categories) != 1:
        raise MigrationError("categories: expected one active fallback")
    for table in ("categories", "tags", "filter_presets"):
        fields = COLUMNS[table]
        names = set()
        for row in data[table]:
            item = dict(zip(fields, row, strict=True))
            if item["deleted_at"] is not None:
                continue
            key = item["ledger_id"], pg.execute("SELECT lower(%s::text)", (item["name"],)).fetchone()[0]
            if key in names:
                raise MigrationError(f"{table}: active name collision")
            names.add(key)
    for row in data["filter_presets"]:
        pg.execute("SELECT %s::jsonb IS NOT NULL", (row[3],))


def json_key(value):
    if isinstance(value, dict):
        return ("object", tuple(sorted((k, json_key(v)) for k, v in value.items())))
    if isinstance(value, list):
        return ("array", tuple(json_key(v) for v in value))
    return type(value), value


def comparable(table, row):
    if table != "filter_presets":
        return row
    parsed = json.loads(row[3], parse_float=Decimal, parse_int=Decimal)
    return (*row[:3], json_key(parsed), *row[4:])


def verify(pg, data):
    for table, fields in COLUMNS.items():
        columns = ", ".join("filter_config::text" if k == "filter_config" else k for k in fields)
        rows = pg.execute(f"SELECT {columns} FROM public.{table}").fetchall()
        if Counter(comparable(table, r) for r in rows) != Counter(comparable(table, r) for r in data[table]):
            raise MigrationError(f"{table}: row mismatch")
        if "id" in fields:
            sequence = pg.execute(
                "SELECT pg_get_serial_sequence(%s, 'id')::regclass::oid", ("public." + table,)
            ).fetchone()[0]
            name = pg.execute("SELECT relname FROM pg_class WHERE oid=%s", (sequence,)).fetchone()[0]
            last, called = pg.execute(sql.SQL("SELECT last_value, is_called FROM public.{}").format(
                sql.Identifier(name))).fetchone()
            if last + int(called) <= max((r[0] for r in rows), default=0):
                raise MigrationError(f"{table}: unsafe sequence")
    # Individual rows cover all dates, flags, relationships and permissions.
    for group in ("ledger_id", "category_id", "to_char(expense_date, 'YYYY-MM')"):
        actual = pg.execute(f"""
            SELECT {group}, deleted_at IS NULL, count(*), sum(amount_cents)
            FROM public.expenses GROUP BY 1, 2
        """).fetchall()
        expected = {}
        for values in data["expenses"]:
            row = dict(zip(COLUMNS["expenses"], values, strict=True))
            key = row.get(group, row["expense_date"].isoformat()[:7]), row["deleted_at"] is None
            count, amount = expected.get(key, (0, 0))
            expected[key] = count + 1, amount + row["amount_cents"]
        if {(g, active): (n, total) for g, active, n, total in actual} != expected:
            raise MigrationError("expenses: aggregate mismatch")


def transfer(pg, mysql, mode):
    if mode not in {"check", "apply", "verify"}:
        raise MigrationError("Unknown operation")
    if pg.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise MigrationError("Target connection must be idle")
    with pg.transaction():
        pg.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ" +
                   (", READ ONLY" if mode != "apply" else ""))
        pg.execute("SET LOCAL search_path = pg_catalog, public")
        if pg.info.server_version // 10000 != 16:
            raise MigrationError("Expected PostgreSQL 16")
        if mode == "apply":
            # Lock before the first snapshot-taking SELECT, including the version check.
            pg.execute("LOCK TABLE " + ", ".join("public." + t for t in COLUMNS) + " IN ACCESS EXCLUSIVE MODE NOWAIT")
        if pg.execute("SELECT version_num FROM public.alembic_version").fetchall() != [("2000_pg_baseline",)]:
            raise MigrationError("Unexpected PG revision")
        for table, fields in COLUMNS.items():
            result = pg.execute(f"SELECT * FROM public.{table} LIMIT 1")
            if [c.name for c in result.description] != fields:
                raise MigrationError(f"{table}: unexpected PG columns")
            if mode != "verify" and result.fetchone() is not None:
                raise MigrationError(f"{table}: expected empty target")
        data = snapshot(mysql)
        check_source(pg, data)
        for table, rows in data.items():
            print(f"{table}: {len(rows)}")
        if mode == "check":
            return
        if mode == "apply":
            for table, fields in COLUMNS.items():
                query = f"INSERT INTO public.{table} ({', '.join(fields)}) VALUES ({', '.join(['%s'] * len(fields))})"
                with pg.cursor() as cur:
                    cur.executemany(query, data[table])
            for table, fields in COLUMNS.items():
                if "id" not in fields:
                    continue
                next_id = max((row[0] for row in data[table]), default=0) + 1
                # Transactional RESTART also rolls back if final reconciliation fails.
                pg.execute(sql.SQL("ALTER TABLE public.{} ALTER COLUMN id RESTART WITH {}").format(
                    sql.Identifier(table), sql.Literal(next_id)))
        verify(pg, data)


def run(mode):
    try:
        settings = Settings(_env_file=None, db_url=os.environ["TARGET_PG_URL"])
        url = make_url(settings.db_url.get_secret_value())
        if not url.database or not url.host or url.database in {"postgres", "template0", "template1"}:
            raise MigrationError("Use a dedicated target database")
        if url.host not in {"localhost", "127.0.0.1", "::1"} and settings.db_ssl_mode != "verify_identity":
            raise MigrationError("Remote target requires verify_identity")
        with connection_args(settings, migration=True) as args, closing(
            source_connection(os.environ["SOURCE_MYSQL_URL"])
        ) as mysql, psycopg.connect(
            url.set(drivername="postgresql").render_as_string(hide_password=False), **args
        ) as pg:
            transfer(pg, mysql, mode)
    except (MigrationError, psycopg.Error, pymysql.MySQLError, ArgumentError, KeyError,
            RuntimeError, OSError, ValueError, TypeError, OverflowError) as error:
        reason = str(error) if isinstance(error, MigrationError) else type(error).__name__
        print(f"{mode} failed: {reason}", file=sys.stderr)
        return 1
    print(f"{mode} OK")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Write to an empty, unseeded PG 16 database")
    sys.exit(run("apply" if parser.parse_args().apply else "check"))
