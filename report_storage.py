"""Store report drafts and human decisions in the same hosted database."""

import hashlib
import json
from datetime import datetime, timezone
from uuid import uuid4

from database import database_connection


def source_fingerprint(batch_id, records):
    source_json = json.dumps(
        {"batch_id": batch_id, "records": records},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(source_json.encode("utf-8")).hexdigest()


def initialize_report_storage():
    with database_connection() as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS report_drafts (
                report_id TEXT PRIMARY KEY,
                saved_order BIGSERIAL UNIQUE NOT NULL,
                batch_id TEXT NOT NULL,
                source_hash TEXT NOT NULL,
                created_at TEXT NOT NULL,
                report_json TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('Pending review', 'Approved', 'Rejected')
                ),
                reviewer TEXT,
                decision_at TEXT,
                decision_note TEXT
            )
            """
        )
        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS report_drafts_source_lookup
            ON report_drafts (batch_id, source_hash)
            """
        )


def _source_records(connection, batch_id):
    return connection.execute(
        """
        SELECT response_id, batch_id, rating, feedback
        FROM feedback_entries WHERE batch_id = %s
        ORDER BY response_id COLLATE "C"
        """,
        (batch_id,),
    ).fetchall()


def save_report_draft(packet, *, skip_existing=False):
    expected_hash = source_fingerprint(packet["batch_id"], packet["source_records"])
    if packet["source_hash"] != expected_hash:
        raise ValueError("The draft's source records do not match its fingerprint.")

    stored = dict(packet)
    stored.update(
        report_id=str(uuid4()), status="Pending review",
        reviewer=None, decision_at=None, decision_note=None,
    )

    with database_connection() as connection:
        # Keep a source upload from changing the batch during this final check.
        connection.execute("LOCK TABLE feedback_entries IN SHARE MODE")
        current = _source_records(connection, packet["batch_id"])
        if source_fingerprint(packet["batch_id"], current) != expected_hash:
            raise ValueError("The saved source batch changed. Generate a new draft.")

        # Make the scheduler's final duplicate check and insertion atomic.
        connection.execute("LOCK TABLE report_drafts IN SHARE ROW EXCLUSIVE MODE")
        if skip_existing:
            existing = connection.execute(
                "SELECT report_id FROM report_drafts WHERE batch_id = %s AND source_hash = %s LIMIT 1",
                (packet["batch_id"], expected_hash),
            ).fetchone()
            if existing:
                return None

        connection.execute(
            """
            INSERT INTO report_drafts (
                report_id, batch_id, source_hash, created_at, report_json, status
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                stored["report_id"], stored["batch_id"], expected_hash,
                stored["created_at"], json.dumps(stored, ensure_ascii=False),
                "Pending review",
            ),
        )
    return stored


def load_reports(batch_id, source_hash):
    with database_connection() as connection:
        rows = connection.execute(
            """
            SELECT * FROM report_drafts
            WHERE batch_id = %s AND source_hash = %s
            ORDER BY saved_order DESC
            """,
            (batch_id, source_hash),
        ).fetchall()

    reports = []
    for row in rows:
        packet = json.loads(row["report_json"])
        for field in ("report_id", "status", "reviewer", "decision_at", "decision_note"):
            packet[field] = row[field]
        reports.append(packet)
    return reports


def record_decision(report_id, decision, reviewer, note="", review_confirmed=False):
    if decision not in ("Approved", "Rejected"):
        raise ValueError("Choose Approved or Rejected.")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Enter your reviewer name.")
    if decision == "Approved" and review_confirmed is not True:
        raise ValueError("Confirm that you reviewed the source comments and draft.")

    with database_connection() as connection:
        connection.execute("LOCK TABLE feedback_entries IN SHARE MODE")
        report = connection.execute(
            "SELECT * FROM report_drafts WHERE report_id = %s FOR UPDATE",
            (report_id,),
        ).fetchone()
        if report is None:
            raise ValueError("The report could not be found.")
        if report["status"] != "Pending review":
            raise ValueError("This report already has a recorded decision.")

        if decision == "Approved":
            current = _source_records(connection, report["batch_id"])
            if source_fingerprint(report["batch_id"], current) != report["source_hash"]:
                raise ValueError("The saved batch changed. Generate and review a new draft.")

        connection.execute(
            """
            UPDATE report_drafts
            SET status = %s, reviewer = %s, decision_at = %s, decision_note = %s
            WHERE report_id = %s AND status = 'Pending review'
            """,
            (
                decision, reviewer.strip(), datetime.now(timezone.utc).isoformat(timespec="seconds"),
                note.strip(), report_id,
            ),
        )
