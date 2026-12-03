from __future__ import annotations

from types import SimpleNamespace

import pytest

from rifted.db_setup import ensure_database, load_schema, split_sql

EXPECTED_TABLES = (
    "discord_links",
    "link_codes",
    "reports",
    "tickets",
    "polls",
    "poll_votes",
    "role_mappings",
    "role_sync_log",
    "player_stats",
    "player_stats_weekly",
    "player_playtime",
    "bot_state",
    "weekly_periods",
    "weekly_rewards",
)


def test_bundled_schema_creates_every_table():
    schema = load_schema()
    for table in EXPECTED_TABLES:
        assert f"public.{table}" in schema
    assert "reports_one_open_discord" in schema
    assert "reports_one_open_uuid" in schema
    assert "alter column status set default 'new'" in schema
    assert "pg_advisory_xact_lock" not in schema


def test_schema_does_not_shadow_week_start_column():
    schema = load_schema()
    # A PL/pgSQL variable named week_start makes ON CONFLICT (week_start, ...)
    # ambiguous at runtime ("column reference week_start is ambiguous").
    assert "week_start date :=" not in schema
    assert "current_week date :=" in schema


def test_split_sql_keeps_dollar_quoted_blocks_intact():
    script = """
    create table if not exists demo (id int);
    create or replace function demo_fn()
    returns trigger
    language plpgsql
    as $$
    begin
        new.id = 1;
        return new;
    end;
    $$;
    do $$
    begin
        execute 'select 1; select 2';
    end
    $$;
    """

    statements = split_sql(script)

    assert len(statements) == 3
    assert statements[1].startswith("create or replace function")
    assert statements[1].endswith("$$")
    assert "new.id = 1;" in statements[1]
    assert statements[2].startswith("do $$")
    assert "execute 'select 1; select 2';" in statements[2]


def test_split_sql_ignores_comments_and_string_semicolons():
    script = """
    -- leading comment; with semicolon
    select 'a;b'; /* block; comment */
    select "weird;name" from demo; -- trailing
    """

    statements = split_sql(script)

    assert statements == ["select 'a;b'", 'select "weird;name" from demo']


def test_split_sql_bundled_schema_has_no_empty_statements():
    statements = split_sql(load_schema())

    assert len(statements) > 20
    assert all(statement.strip() for statement in statements)
    assert any(statement.startswith("do $$") for statement in statements)
    assert not any(statement.endswith(";") for statement in statements)


@pytest.mark.asyncio
async def test_ensure_database_is_skipped_without_url():
    config = SimpleNamespace(supabase_db_url="")
    assert await ensure_database(config) is False


class FakeCursor:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple | None]] = []

    async def execute(self, sql: str, params: tuple | None = None) -> None:
        self.executed.append((sql, params))

    async def __aenter__(self) -> FakeCursor:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False


class FakeConnection:
    def __init__(self) -> None:
        self.fake_cursor = FakeCursor()
        self.committed = False

    def cursor(self) -> FakeCursor:
        return self.fake_cursor

    async def commit(self) -> None:
        self.committed = True

    async def __aenter__(self) -> FakeConnection:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False


@pytest.mark.asyncio
async def test_ensure_database_applies_bundled_schema(monkeypatch):
    import psycopg

    connection = FakeConnection()

    async def fake_connect(cls, *args, **kwargs):
        return connection

    monkeypatch.setattr(psycopg.AsyncConnection, "connect", classmethod(fake_connect))

    config = SimpleNamespace(supabase_db_url="postgresql://user:pass@localhost:5432/db")
    assert await ensure_database(config) is True

    executed = [sql for sql, _ in connection.fake_cursor.executed]
    assert executed[0] == "set local statement_timeout = '120s'"
    assert "pg_advisory_xact_lock" in executed[1]
    assert executed[2:] == split_sql(load_schema())
    assert connection.committed is True


@pytest.mark.asyncio
async def test_ensure_database_reports_connection_errors(monkeypatch):
    import psycopg

    async def failing_connect(cls, *args, **kwargs):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(
        psycopg.AsyncConnection, "connect", classmethod(failing_connect)
    )

    config = SimpleNamespace(supabase_db_url="postgresql://user:pass@localhost:5432/db")
    assert await ensure_database(config) is False
