"""PostgreSQL connection management."""

import psycopg2
import psycopg2.extras
from contextlib import contextmanager
from typing import Iterator, Optional

from pm_monitor.config import DatabaseConfig


def get_connection(config: Optional[DatabaseConfig] = None) -> psycopg2.extensions.connection:
    """Create a new PostgreSQL connection with RealDictCursor support.

    Args:
        config: Database configuration. Uses default config if None.

    Returns:
        A psycopg2 connection object.
    """
    if config is None:
        from pm_monitor.config import load_config
        config = load_config().db

    conn = psycopg2.connect(**config.as_psycopg2_kwargs())
    conn.autocommit = False
    return conn


@contextmanager
def db_connection(config: Optional[DatabaseConfig] = None) -> Iterator[psycopg2.extensions.connection]:
    """Context manager for database connections.

    Automatically commits on success, rolls back on error, and closes.

    Args:
        config: Database configuration.

    Yields:
        A psycopg2 connection.
    """
    conn = get_connection(config)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_dict_cursor(conn: psycopg2.extensions.connection):
    """Create a RealDictCursor for the given connection."""
    return conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
