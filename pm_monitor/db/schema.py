"""Database schema initialization.

Loads the frozen R5.4 schema from schema_final.sql.

SAFETY: This module NEVER automatically drops or recreates the public
schema.  Destructive operations require explicit confirmation via the
``force`` parameter.  A safe ``init_schema`` creates the schema only
when it does not already exist, preserving any existing data.
"""

import os
import logging
from typing import Optional

from pm_monitor.db.connection import db_connection
from pm_monitor.config import DatabaseConfig

logger = logging.getLogger(__name__)

# Path to the schema SQL file (relative to this file's location)
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schema_final.sql")


def _schema_exists(config: Optional[DatabaseConfig]) -> bool:
    """Check whether the monitoring schema already exists in the database."""
    with db_connection(config) as conn:
        cur = conn.cursor()
        cur.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = 'markets'
            )
        """)
        return cur.fetchone()[0]


def init_schema(config: Optional[DatabaseConfig] = None, force: bool = False) -> None:
    """Initialize the database schema from schema_final.sql.

    By default this is **safe**: it checks whether the schema already
    exists and skips creation if it does, logging a warning.

    If ``force=True`` is passed, the public schema is dropped and
    recreated (destructive).  This requires explicit confirmation from
    the caller and logs a prominent warning before proceeding.

    Args:
        config: Database configuration. Uses default config if None.
        force: If True, drop and recreate the schema. Requires explicit
             confirmation. Defaults to False (safe mode).
    """
    if _schema_exists(config) and not force:
        logger.warning(
            "Schema already exists in the database. "
            "Skipping initialization to avoid data loss. "
            "Pass force=True to drop and recreate (destructive)."
        )
        return

    if force:
        logger.warning(
            "=" * 70
        )
        logger.warning(
            "DESTRUCTIVE OPERATION: About to DROP SCHEMA public CASCADE "
            "and recreate it. ALL EXISTING DATA WILL BE LOST."
        )
        logger.warning(
            "Ensure this is a dedicated monitoring database, NOT a "
            "database containing Phase 2 research data or any other data."
        )
        logger.warning("=" * 70)

    with open(SCHEMA_PATH, "r") as f:
        schema_sql = f.read()

    with db_connection(config) as conn:
        cur = conn.cursor()

        if force:
            # Explicit destructive operation — only when confirmed
            cur.execute("DROP SCHEMA IF EXISTS public CASCADE;")
            cur.execute("CREATE SCHEMA public;")
            logger.warning("Schema dropped and recreated (force=True)")

        # Load schema
        cur.execute(schema_sql)

    logger.info("Schema initialized successfully from %s (force=%s)", SCHEMA_PATH, force)


def drop_schema(config: Optional[DatabaseConfig] = None, force: bool = False) -> None:
    """Drop the entire public schema.

    This is a **destructive** operation.  It requires ``force=True``
    and logs a prominent warning before proceeding.

    Args:
        config: Database configuration.
        force: Must be True to proceed. Defaults to False.
    """
    if not force:
        logger.warning(
            "drop_schema() called without force=True. "
            "Refusing to drop schema. Pass force=True to confirm."
        )
        return

    logger.warning(
        "=" * 70
    )
    logger.warning(
        "DESTRUCTIVE OPERATION: About to DROP SCHEMA public CASCADE. "
        "ALL EXISTING DATA WILL BE LOST."
    )
    logger.warning("=" * 70)

    with db_connection(config) as conn:
        cur = conn.cursor()
        cur.execute("DROP SCHEMA IF EXISTS public CASCADE;")
        cur.execute("CREATE SCHEMA public;")
        logger.warning("Schema dropped and recreated (force=True)")


def verify_schema(config: Optional[DatabaseConfig] = None) -> dict:
    """Verify the schema is loaded correctly.

    Returns:
        Dict with table, index, and view counts.
    """
    from pm_monitor.db.connection import get_dict_cursor
    with db_connection(config) as conn:
        cur = get_dict_cursor(conn)

        cur.execute("""
            SELECT COUNT(*) AS cnt FROM information_schema.tables
            WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
        """)
        tables = cur.fetchone()["cnt"]

        cur.execute("""
            SELECT COUNT(*) AS cnt FROM pg_indexes
            WHERE schemaname = 'public'
        """)
        indexes = cur.fetchone()["cnt"]

        cur.execute("""
            SELECT COUNT(*) AS cnt FROM information_schema.views
            WHERE table_schema = 'public'
        """)
        views = cur.fetchone()["cnt"]

        return {"tables": tables, "indexes": indexes, "views": views}
