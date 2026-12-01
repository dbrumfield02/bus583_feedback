"""Feedback storage for the hosted version, using a shared PostgreSQL database."""

from contextlib import contextmanager
import os


class DatabaseError(RuntimeError):
    """A safe message that can be displayed without exposing credentials."""


class DuplicateFeedbackError(DatabaseError):
    """An import contains a response that already exists in its batch."""


def normalize_feedback(records):
    """Apply the Build 7 ID rule while preserving ratings and comment text."""
    normalized = []
    keys = set()
    for response_id, batch_id, rating, feedback in records:
        if not isinstance(response_id, str) or not response_id.strip():
            raise ValueError("A response ID is missing or blank.")
        if not isinstance(batch_id, str) or not batch_id.strip():
            raise ValueError("A batch ID is missing or blank.")
        if not isinstance(feedback, str) or not feedback.strip():
            raise ValueError("A feedback comment is missing or blank.")

        response_id = response_id.strip()
        batch_id = batch_id.strip()
        key = (batch_id, response_id)
        if key in keys:
            raise DuplicateFeedbackError(
                "Nothing was saved. A response ID repeats within a batch after "
                "removing whitespace from the start and end of IDs."
            )
        keys.add(key)
        normalized.append((response_id, batch_id, rating, feedback))
    return normalized, keys


@contextmanager
def database_connection():
    """Open one transaction; commit on success and roll back on failure."""
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise DatabaseError(
            "DATABASE_URL is not configured. The app owner needs to add the "
            "cloud database connection in the host's secret settings."
        )

    import psycopg
    from psycopg.rows import dict_row

    try:
        with psycopg.connect(url, connect_timeout=20, row_factory=dict_row) as connection:
            connection.execute("SET statement_timeout = '20s'")
            connection.execute("SET lock_timeout = '10s'")
            yield connection
    except psycopg.Error:
        raise DatabaseError(
            "The cloud database operation could not finish. The app owner "
            "should check its connection, availability, and usage limits."
        ) from None


def initialize_database():
    with database_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS feedback_entries (
                response_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                rating TEXT,
                feedback TEXT NOT NULL,
                PRIMARY KEY (batch_id, response_id)
            )
            """
        )


def save_feedback(records):
    normalized, incoming_keys = normalize_feedback(records)
    if not normalized:
        return

    with database_connection() as connection:
        # Serialize imports so the check and insert are atomic across app users.
        connection.execute("LOCK TABLE feedback_entries IN SHARE ROW EXCLUSIVE MODE")
        existing_keys = {
            (row["batch_id"].strip(), row["response_id"].strip())
            for row in connection.execute(
                "SELECT batch_id, response_id FROM feedback_entries"
            ).fetchall()
        }
        if incoming_keys.intersection(existing_keys):
            raise DuplicateFeedbackError(
                "Nothing was saved. A response ID already exists within this "
                "batch after removing whitespace from the start and end of IDs."
            )

        with connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO feedback_entries (response_id, batch_id, rating, feedback)
                VALUES (%s, %s, %s, %s)
                """,
                normalized,
            )


def load_feedback():
    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT response_id, batch_id, rating, feedback
            FROM feedback_entries
            ORDER BY batch_id COLLATE "C", response_id COLLATE "C"
            """
        ).fetchall()
    return [
        (row["response_id"], row["batch_id"], row["rating"], row["feedback"])
        for row in rows
    ]
