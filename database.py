"""SQLite connection and schema helpers for the ticket booking application."""

import os
import sqlite3
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATABASE = BASE_DIR / "data" / "ticket_booking.db"
SCHEMA_FILE = BASE_DIR / "schema.sql"


def get_database_path(database_path=None):
    """Return the configured database path without creating the database."""
    return Path(database_path or os.environ.get("TICKET_BOOKING_DB", DEFAULT_DATABASE))


def get_connection(database_path=None):
    """Open a configured SQLite connection with foreign keys and lock waiting."""
    path = get_database_path(database_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def initialize_database(database_path=None):
    """Create all tables and indexes if they do not already exist."""
    connection = get_connection(database_path)
    try:
        connection.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
        show_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(shows)")
        }
        if "ticket_price_cents" in show_columns and "ticket_price_paise" not in show_columns:
            connection.execute(
                "ALTER TABLE shows RENAME COLUMN ticket_price_cents TO ticket_price_paise"
            )
        booking_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(bookings)")
        }
        if "total_cents" in booking_columns and "total_paise" not in booking_columns:
            connection.execute(
                "ALTER TABLE bookings RENAME COLUMN total_cents TO total_paise"
            )
    finally:
        connection.close()
