"""Small, versioned, idempotent schema migrations for the existing SQLAlchemy database.

Base.metadata.create_all creates new tables; these revisions upgrade columns on tables
that already existed before a model gained new fields.
"""
from datetime import datetime, timezone

from sqlalchemy import inspect, text

from app.db import Base
from app import models as _models  # noqa: F401 - register every model before create_all


def _ensure_columns(connection, table_name: str, columns: tuple[tuple[str, str], ...]) -> None:
    present = {column["name"] for column in inspect(connection).get_columns(table_name)}
    for name, ddl in columns:
        if name not in present:
            connection.exec_driver_sql(
                f'ALTER TABLE "{table_name}" ADD COLUMN "{name}" {ddl}'
            )


def _messages_metadata(connection) -> None:
    _ensure_columns(connection, "messages", (
        ("external_id", "VARCHAR(255) NOT NULL DEFAULT ''"),
        ("reaction", "VARCHAR(32) NOT NULL DEFAULT ''"),
        ("pinned", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("saved", "BOOLEAN NOT NULL DEFAULT FALSE"),
    ))


def _contact_automation_and_inbox_fields(connection) -> None:
    _ensure_columns(connection, "contacts", (
        ("bot_enabled", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("auto_reactions_enabled", "BOOLEAN NOT NULL DEFAULT TRUE"),
        ("delay_enabled", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ("delay_min_seconds", "INTEGER NOT NULL DEFAULT 3"),
        ("delay_max_seconds", "INTEGER NOT NULL DEFAULT 12"),
        ("memory_summary", "TEXT NOT NULL DEFAULT ''"),
        ("chat_style", "VARCHAR(32) NOT NULL DEFAULT 'global'"),
        ("last_read_message_id", "INTEGER NOT NULL DEFAULT 0"),
        ("priority", "VARCHAR(12) NOT NULL DEFAULT 'normal'"),
        ("snoozed_until", "TIMESTAMP NULL"),
        ("follow_up_at", "TIMESTAMP NULL"),
    ))


def _scheduled_post_leases_and_retries(connection) -> None:
    _ensure_columns(connection, "scheduled_posts", (
        ("attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("next_attempt_at", "TIMESTAMP NULL"),
        ("locked_until", "TIMESTAMP NULL"),
    ))


def _query_indexes(connection) -> None:
    # IF NOT EXISTS works on the supported SQLite and PostgreSQL backends.
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_messages_external_id ON messages (external_id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_scheduled_posts_next_attempt_at ON scheduled_posts (next_attempt_at)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_instagram_webhook_jobs_user_id ON instagram_webhook_jobs (user_id)"
    )


def _safepay_webhook_queue(connection) -> None:
    _ensure_columns(connection, "safepay_webhook_events", (
        ("status", "VARCHAR(16) NOT NULL DEFAULT 'pending'"),
        ("next_attempt_at", "TIMESTAMP NULL"),
        ("locked_until", "TIMESTAMP NULL"),
    ))
    connection.exec_driver_sql(
        "UPDATE safepay_webhook_events SET status='processed' WHERE processed_at IS NOT NULL"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_safepay_webhook_events_status ON safepay_webhook_events (status)"
    )


MIGRATIONS = (
    ("20261223_0001_messages_metadata", _messages_metadata),
    ("20261223_0002_contact_inbox_fields", _contact_automation_and_inbox_fields),
    ("20261223_0003_scheduled_post_retries", _scheduled_post_leases_and_retries),
    ("20261223_0004_query_indexes", _query_indexes),
    ("20261223_0005_safepay_webhook_queue", _safepay_webhook_queue),
)


def run_migrations(bind) -> list[str]:
    """Create missing tables and apply unapplied revisions under one startup lock.

    SQLite uses BEGIN IMMEDIATE to serialize schema writers. PostgreSQL uses a
    transaction-scoped advisory lock so multiple app instances cannot inspect the
    same old schema and race to add the same column.
    """
    applied_now = []
    with bind.connect() as connection:
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            transaction = connection.get_transaction()
        else:
            transaction = connection.begin()
            if connection.dialect.name == "postgresql":
                connection.execute(
                    text("SELECT pg_advisory_xact_lock(:lock_key)"),
                    {"lock_key": 781420261223},
                )
        try:
            Base.metadata.create_all(bind=connection)
            connection.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version VARCHAR(100) PRIMARY KEY, applied_at TIMESTAMP NOT NULL)"
            )
            already_applied = {
                row[0] for row in connection.exec_driver_sql(
                    "SELECT version FROM schema_migrations"
                ).fetchall()
            }
            for version, upgrade in MIGRATIONS:
                if version in already_applied:
                    continue
                upgrade(connection)
                connection.execute(
                    text(
                        "INSERT INTO schema_migrations (version, applied_at) "
                        "VALUES (:version, :applied_at)"
                    ),
                    {
                        "version": version,
                        "applied_at": datetime.now(timezone.utc).replace(tzinfo=None),
                    },
                )
                applied_now.append(version)
            transaction.commit()
        except Exception:
            transaction.rollback()
            raise
    return applied_now
