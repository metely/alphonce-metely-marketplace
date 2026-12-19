import json
import logging
import os
import sqlite3
from decimal import Decimal
from pathlib import Path

import mysql.connector
from dotenv import load_dotenv


PROJECT_DIR = Path(__file__).resolve().parent
load_dotenv(PROJECT_DIR / ".env")
logger = logging.getLogger(__name__)

MYSQL_COLUMNS = {
    "listings": (
        "id",
        "title",
        "category",
        "seller_name",
        "phone",
        "price",
        "location",
        "description",
        "is_active",
        "created_at",
        "image_filename",
    ),
    "admin_users": ("id", "username", "password_hash", "created_at"),
    "seller_users": (
        "id",
        "username",
        "password_hash",
        "display_name",
        "phone",
        "created_at",
    ),
}

SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS listings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL CHECK(length(title) BETWEEN 1 AND 120),
    category TEXT NOT NULL CHECK(category IN ('kompyuta', 'magari', 'urembo', 'vito')),
    seller_name TEXT NOT NULL CHECK(length(seller_name) BETWEEN 1 AND 100),
    phone TEXT NOT NULL CHECK(length(phone) BETWEEN 7 AND 15),
    price TEXT NOT NULL CHECK(CAST(price AS NUMERIC) > 0),
    location TEXT NOT NULL CHECK(length(location) BETWEEN 1 AND 120),
    description TEXT NOT NULL DEFAULT '' CHECK(length(description) <= 2000),
    image_filename TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_listings_category_created
    ON listings(category, created_at);
CREATE INDEX IF NOT EXISTS idx_listings_active_created
    ON listings(is_active, created_at);
CREATE TABLE IF NOT EXISTS admin_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS seller_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 100),
    phone TEXT NOT NULL CHECK(length(phone) BETWEEN 7 AND 15),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS customer_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL CHECK(length(display_name) BETWEEN 1 AND 100),
    phone TEXT NOT NULL CHECK(length(phone) BETWEEN 7 AND 15),
    payment_reference TEXT NOT NULL UNIQUE
        CHECK(length(payment_reference) BETWEEN 4 AND 50),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'approved')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    approved_at TEXT
);
CREATE TABLE IF NOT EXISTS mysql_sync_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entity TEXT NOT NULL CHECK(entity IN ('listings', 'admin_users', 'seller_users')),
    entity_id INTEGER NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_mysql_sync_outbox_created
    ON mysql_sync_outbox(created_at, id);
"""


def _ensure_sqlite_schema(connection):
    connection.executescript(SQLITE_SCHEMA)
    listing_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(listings)")
    }
    if "image_filename" not in listing_columns:
        connection.execute("ALTER TABLE listings ADD COLUMN image_filename TEXT")
    connection.commit()


def get_sqlite_path():
    configured_path = Path(
        os.getenv("SQLITE_PATH", "database/alphonce_market.sqlite3")
    )
    if not configured_path.is_absolute():
        configured_path = PROJECT_DIR / configured_path
    return configured_path


def initialize_sqlite_database():
    path = get_sqlite_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    try:
        _ensure_sqlite_schema(connection)
    finally:
        connection.close()
    return path


def get_sqlite_connection():
    path = get_sqlite_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        listing_columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(listings)")
        }
        if (
            not {
                "listings",
                "admin_users",
                "seller_users",
                "customer_users",
                "mysql_sync_outbox",
            }.issubset(tables)
            or "image_filename" not in listing_columns
        ):
            _ensure_sqlite_schema(connection)
        return connection
    except sqlite3.Error:
        connection.close()
        raise


def get_mysql_connection():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        database=os.getenv("DB_NAME", "alphonce_market"),
        user=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        connection_timeout=2,
    )


def _enqueue_mysql_sync(connection, entity, entity_id, payload):
    connection.execute(
        "INSERT INTO mysql_sync_outbox (entity, entity_id, payload) "
        "VALUES (?, ?, ?)",
        (
            entity,
            entity_id,
            json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        ),
    )


def insert_listing(
    title,
    category,
    seller_name,
    phone,
    price,
    location,
    description,
    image_filename=None,
):
    connection = get_sqlite_connection()
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO listings "
                "(title, category, seller_name, phone, price, location, "
                "description, image_filename) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    title,
                    category,
                    seller_name,
                    phone,
                    format(price, "f"),
                    location,
                    description,
                    image_filename,
                ),
            )
            listing = dict(
                connection.execute(
                    "SELECT id, title, category, seller_name, phone, price, location, "
                    "description, image_filename, is_active, created_at "
                    "FROM listings WHERE id = ?",
                    (cursor.lastrowid,),
                ).fetchone()
            )
            _enqueue_mysql_sync(connection, "listings", listing["id"], listing)
            return listing["id"]
    finally:
        connection.close()


def get_homepage_images(featured_limit=4):
    connection = get_sqlite_connection()
    try:
        featured_rows = connection.execute(
            "SELECT id, title, category, image_filename FROM listings "
            "WHERE is_active = 1 AND image_filename IS NOT NULL "
            "AND TRIM(image_filename) <> '' "
            "ORDER BY created_at DESC, id DESC LIMIT ?",
            (featured_limit,),
        ).fetchall()
        category_rows = connection.execute(
            "SELECT id, title, category, image_filename FROM listings AS listing "
            "WHERE listing.is_active = 1 AND listing.image_filename IS NOT NULL "
            "AND TRIM(listing.image_filename) <> '' "
            "AND listing.id = ("
            "SELECT candidate.id FROM listings AS candidate "
            "WHERE candidate.is_active = 1 "
            "AND candidate.category = listing.category "
            "AND candidate.image_filename IS NOT NULL "
            "AND TRIM(candidate.image_filename) <> '' "
            "ORDER BY candidate.created_at DESC, candidate.id DESC LIMIT 1"
            ") ORDER BY listing.created_at DESC, listing.id DESC"
        ).fetchall()
        return {
            "featured": [dict(row) for row in featured_rows],
            "by_category": {
                row["category"]: dict(row) for row in category_rows
            },
        }
    finally:
        connection.close()


def get_listings(category="", search=""):
    conditions = ["is_active = 1"]
    values = []
    if category:
        conditions.append("category = ?")
        values.append(category)
    if search:
        conditions.append(
            "(title LIKE ? OR description LIKE ? OR location LIKE ?)"
        )
        term = f"%{search}%"
        values.extend((term, term, term))

    query = (
        "SELECT id, title, category, seller_name, phone, price, location, "
        "description, image_filename, created_at FROM listings WHERE "
        + " AND ".join(conditions)
        + " ORDER BY created_at DESC LIMIT 100"
    )
    connection = get_sqlite_connection()
    try:
        rows = connection.execute(query, values).fetchall()
        listings = [dict(row) for row in rows]
        for listing in listings:
            listing["price"] = Decimal(listing["price"])
        return listings
    finally:
        connection.close()


def get_admin_listings():
    connection = get_sqlite_connection()
    try:
        rows = connection.execute(
            "SELECT id, title, category, seller_name, phone, price, location, "
            "image_filename, is_active, created_at FROM listings "
            "ORDER BY created_at DESC LIMIT 100"
        ).fetchall()
        listings = [dict(row) for row in rows]
        for listing in listings:
            listing["price"] = Decimal(listing["price"])
            listing["is_active"] = bool(listing["is_active"])
        return listings
    finally:
        connection.close()


def get_admin_by_username(username):
    connection = get_sqlite_connection()
    try:
        row = connection.execute(
            "SELECT id, username, password_hash FROM admin_users WHERE username = ?",
            (username,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def get_admin_count():
    connection = get_sqlite_connection()
    try:
        row = connection.execute("SELECT COUNT(*) AS count FROM admin_users").fetchone()
        return row["count"]
    finally:
        connection.close()


def insert_admin(username, password_hash):
    connection = get_sqlite_connection()
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO admin_users (username, password_hash) VALUES (?, ?)",
                (username, password_hash),
            )
            admin = dict(
                connection.execute(
                    "SELECT id, username, password_hash, created_at "
                    "FROM admin_users WHERE id = ?",
                    (cursor.lastrowid,),
                ).fetchone()
            )
            _enqueue_mysql_sync(connection, "admin_users", admin["id"], admin)
            return admin["id"]
    finally:
        connection.close()


def get_seller_by_username(username):
    connection = get_sqlite_connection()
    try:
        row = connection.execute(
            "SELECT id, username, password_hash, display_name, phone "
            "FROM seller_users WHERE username = ?",
            (username,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def insert_seller(username, password_hash, display_name, phone):
    connection = get_sqlite_connection()
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO seller_users "
                "(username, password_hash, display_name, phone) "
                "VALUES (?, ?, ?, ?)",
                (username, password_hash, display_name, phone),
            )
            seller = dict(
                connection.execute(
                    "SELECT id, username, password_hash, display_name, phone, created_at "
                    "FROM seller_users WHERE id = ?",
                    (cursor.lastrowid,),
                ).fetchone()
            )
            _enqueue_mysql_sync(connection, "seller_users", seller["id"], seller)
            return seller["id"]
    finally:
        connection.close()


def insert_customer(
    username,
    password_hash,
    display_name,
    phone,
    payment_reference,
):
    connection = get_sqlite_connection()
    try:
        with connection:
            cursor = connection.execute(
                "INSERT INTO customer_users "
                "(username, password_hash, display_name, phone, payment_reference) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    username,
                    password_hash,
                    display_name,
                    phone,
                    payment_reference,
                ),
            )
            return cursor.lastrowid
    finally:
        connection.close()


def get_customer_by_username(username):
    connection = get_sqlite_connection()
    try:
        row = connection.execute(
            "SELECT id, username, password_hash, display_name, phone, "
            "payment_reference, status, created_at, approved_at "
            "FROM customer_users WHERE username = ?",
            (username,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def get_customer_by_id(customer_id):
    connection = get_sqlite_connection()
    try:
        row = connection.execute(
            "SELECT id, username, display_name, phone, payment_reference, "
            "status, created_at, approved_at FROM customer_users WHERE id = ?",
            (customer_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        connection.close()


def update_customer_payment_reference(customer_id, payment_reference):
    connection = get_sqlite_connection()
    try:
        with connection:
            cursor = connection.execute(
                "UPDATE customer_users SET payment_reference = ? "
                "WHERE id = ? AND status = 'pending'",
                (payment_reference, customer_id),
            )
            return cursor.rowcount == 1
    finally:
        connection.close()


def get_customer_applications():
    connection = get_sqlite_connection()
    try:
        rows = connection.execute(
            "SELECT id, username, display_name, phone, payment_reference, "
            "status, created_at, approved_at FROM customer_users "
            "ORDER BY created_at DESC, id DESC"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def approve_customer(customer_id):
    connection = get_sqlite_connection()
    try:
        with connection:
            cursor = connection.execute(
                "UPDATE customer_users SET status = 'approved', "
                "approved_at = CURRENT_TIMESTAMP "
                "WHERE id = ? AND status = 'pending'",
                (customer_id,),
            )
            return cursor.rowcount == 1
    finally:
        connection.close()


def get_seller_count():
    connection = get_sqlite_connection()
    try:
        row = connection.execute("SELECT COUNT(*) AS count FROM seller_users").fetchone()
        return row["count"]
    finally:
        connection.close()


def get_pending_mysql_sync_count():
    connection = get_sqlite_connection()
    try:
        row = connection.execute(
            "SELECT COUNT(*) AS pending FROM mysql_sync_outbox"
        ).fetchone()
        return row["pending"]
    finally:
        connection.close()


def _record_sync_failure(connection, event_id, error):
    connection.execute(
        "UPDATE mysql_sync_outbox SET attempts = attempts + 1, last_error = ? "
        "WHERE id = ?",
        (str(error)[:500], event_id),
    )
    connection.commit()


def sync_pending_to_mysql(batch_size=100):
    local_connection = get_sqlite_connection()
    mysql_connection = None
    synced = 0
    try:
        events = local_connection.execute(
            "SELECT id, entity, payload FROM mysql_sync_outbox "
            "ORDER BY id LIMIT ?",
            (batch_size,),
        ).fetchall()
        if not events:
            return 0

        try:
            mysql_connection = get_mysql_connection()
        except mysql.connector.Error as error:
            logger.warning(
                "MySQL mirror is unavailable; changes remain queued: %s",
                error,
            )
            return 0

        for event in events:
            columns = MYSQL_COLUMNS.get(event["entity"])
            try:
                payload = json.loads(event["payload"])
                if columns is None:
                    raise ValueError("Invalid queued database record.")
                if event["entity"] == "listings":
                    payload.setdefault("image_filename", None)
                if any(column not in payload for column in columns):
                    raise ValueError("Invalid queued database record.")
            except (json.JSONDecodeError, ValueError) as error:
                _record_sync_failure(local_connection, event["id"], error)
                logger.error(
                    "Could not read MySQL sync event %s: %s",
                    event["id"],
                    error,
                )
                continue

            column_list = ", ".join(columns)
            placeholders = ", ".join("%s" for _ in columns)
            updates = ", ".join(
                f"{column} = VALUES({column})"
                for column in columns
                if column != "id"
            )
            query = (
                f"INSERT INTO {event['entity']} ({column_list}) "
                f"VALUES ({placeholders}) ON DUPLICATE KEY UPDATE {updates}"
            )
            values = tuple(payload[column] for column in columns)
            try:
                with mysql_connection.cursor() as cursor:
                    cursor.execute(query, values)
                mysql_connection.commit()
            except mysql.connector.Error as error:
                mysql_connection.rollback()
                _record_sync_failure(local_connection, event["id"], error)
                logger.warning(
                    "MySQL sync event %s failed and remains queued: %s",
                    event["id"],
                    error,
                )
                break

            local_connection.execute(
                "DELETE FROM mysql_sync_outbox WHERE id = ?",
                (event["id"],),
            )
            local_connection.commit()
            synced += 1
        return synced
    finally:
        if mysql_connection is not None:
            mysql_connection.close()
        local_connection.close()
