"""Database access with psycopg2 and raw SQL.

One connection is opened per request, kept in flask.g and closed when the
request ends. Values are always passed as parameters (%s placeholders),
never concatenated into the SQL text (NFR-03).
"""

from contextlib import contextmanager

import psycopg2
import psycopg2.extras
from flask import current_app, g


def get_db():
    """Return the connection of the current request, opening it if needed."""
    if "db" not in g:
        cfg = current_app.config
        g.db = psycopg2.connect(
            host=cfg["DB_HOST"],
            port=cfg["DB_PORT"],
            dbname=cfg["DB_NAME"],
            user=cfg["DB_USER"],
            password=cfg["DB_PASSWORD"],
        )
    return g.db


def close_db(exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def query(sql, params=(), one=False):
    """Run a SELECT and return rows as dicts (or a single dict with one=True)."""
    with get_db().cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    if one:
        return rows[0] if rows else None
    return rows


def execute(sql, params=(), returning=False):
    """Run INSERT / UPDATE / DELETE in its own transaction.

    Commits on success and rolls back on any error, so a failed statement
    never leaves half-written data. With returning=True the first row of a
    RETURNING clause is returned as a dict.
    """
    conn = get_db()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(sql, params)
            row = cur.fetchone() if returning else None
        conn.commit()
        return row
    except Exception:
        conn.rollback()
        raise


@contextmanager
def transaction():
    """Run several statements as one transaction.

    Yields a cursor that returns rows as dicts. Everything commits together
    when the block ends and rolls back together if any statement or check in
    the block raises, so a multi-step change (e.g. a trip and its organizer)
    is never half-written.
    """
    conn = get_db()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_app(app):
    app.teardown_appcontext(close_db)
