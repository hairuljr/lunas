"""Small Postgres helpers shared by the stores, the CLI and the tests."""

import re

import psycopg


def identifier(name: str) -> str:
    """A table name or prefix that is safe to put in SQL: lowercase letters, digits, _."""
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", name):
        raise ValueError(f"invalid SQL identifier {name!r}")
    return name


def database_up(url: str, timeout: int = 3) -> psycopg.OperationalError | None:
    """None when Postgres answers at `url`, else the error."""
    try:
        psycopg.connect(url, connect_timeout=timeout).close()
    except psycopg.OperationalError as error:
        return error
    return None
