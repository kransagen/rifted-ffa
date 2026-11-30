from __future__ import annotations

import logging
import re
from pathlib import Path

from .config import Config

log = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent / "sql" / "schema.sql"
_DOLLAR_TAG = re.compile(r"\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$")
# Arbitrary but stable key used to serialise schema setup between bot instances.
_ADVISORY_LOCK_KEY = 726143001


def load_schema() -> str:
    """Return the bundled, idempotent database schema."""
    return SCHEMA_PATH.read_text(encoding="utf-8")


def split_sql(script: str) -> list[str]:
    """Split a SQL script into single statements.

    Semicolons inside strings, quoted identifiers, comments and dollar-quoted
    blocks (used by PL/pgSQL functions and DO blocks) are preserved.
    """
    statements: list[str] = []
    buf: list[str] = []
    dollar_tag: str | None = None
    i = 0
    length = len(script)

    while i < length:
        char = script[i]

        if dollar_tag is not None:
            if script.startswith(dollar_tag, i):
                buf.append(dollar_tag)
                i += len(dollar_tag)
                dollar_tag = None
            else:
                buf.append(char)
                i += 1
            continue

        if char == "'":
            buf.append(char)
            i += 1
            while i < length:
                current = script[i]
                buf.append(current)
                i += 1
                if current == "'":
                    if i < length and script[i] == "'":
                        buf.append(script[i])
                        i += 1
                    else:
                        break
            continue

        if char == '"':
            buf.append(char)
            i += 1
            while i < length:
                current = script[i]
                buf.append(current)
                i += 1
                if current == '"':
                    if i < length and script[i] == '"':
                        buf.append(script[i])
                        i += 1
                    else:
                        break
            continue

        if char == "-" and script.startswith("--", i):
            i += 2
            while i < length and script[i] != "\n":
                i += 1
            buf.append(" ")
            continue

        if char == "/" and script.startswith("/*", i):
            i += 2
            depth = 1
            while i < length and depth:
                if script.startswith("/*", i):
                    depth += 1
                    i += 2
                elif script.startswith("*/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            buf.append(" ")
            continue

        if char == "$":
            match = _DOLLAR_TAG.match(script, i)
            if match:
                dollar_tag = match.group(0)
                buf.append(dollar_tag)
                i = match.end()
                continue

        if char == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf = []
            i += 1
            continue

        buf.append(char)
        i += 1

    statement = "".join(buf).strip()
    if statement:
        statements.append(statement)
    return statements


async def ensure_database(config: Config) -> bool:
    """Create or upgrade the Supabase schema when a direct DB URL is configured.

    Returns ``True`` when the schema is ready, ``False`` when automatic setup is
    disabled or failed. Failures are logged and never prevent the bot from
    starting with an already configured database.
    """
    if not config.supabase_db_url:
        log.info("SUPABASE_DB_URL is not set - skipping automatic database setup.")
        return False

    try:
        import psycopg
    except ImportError:
        log.error(
            "psycopg is not installed - automatic database setup is unavailable. "
            "Install the dependencies from requirements.txt."
        )
        return False

    try:
        statements = split_sql(load_schema())
    except OSError as exc:
        log.error("Could not read the bundled database schema: %s", exc)
        return False

    log.info("Configuring Supabase database schema (%s statements)...", len(statements))
    try:
        async with await psycopg.AsyncConnection.connect(
            config.supabase_db_url,
            connect_timeout=15,
            application_name="rifted-ffa-bot",
            prepare_threshold=None,
        ) as conn:
            async with conn.cursor() as cursor:
                await cursor.execute("set local statement_timeout = '120s'")
                await cursor.execute(
                    "select pg_advisory_xact_lock(%s)", (_ADVISORY_LOCK_KEY,)
                )
                for statement in statements:
                    await cursor.execute(statement)
            await conn.commit()
    except Exception as exc:
        log.error("Automatic database setup failed: %s", exc)
        log.error(
            "Check that SUPABASE_DB_URL is the direct Postgres connection string "
            "from Supabase (Project Settings -> Database) and that the password is correct."
        )
        return False

    log.info("Supabase database schema is ready.")
    return True
