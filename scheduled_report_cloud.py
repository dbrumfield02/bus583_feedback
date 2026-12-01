"""Create pending feedback report drafts from GitHub Actions.

Place this file beside database.py, ai_report.py, and report_storage.py.
The default run processes saved batch snapshots that have no report yet.
"""

import argparse
import logging
import os
import re
from database import DatabaseError
import sys
import time
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


PROJECT_FOLDER = Path(__file__).resolve().parent
FEEDBACK_COLUMNS = ("response_id", "batch_id", "rating", "feedback")
SUGGESTED_TIMING = (
    "Scheduled for Mondays at 8:00 AM America/New_York through GitHub Actions. "
    "Review each draft within one business day and before finalization."
)
LOGGER = logging.getLogger("scheduled_feedback_report")
CONNECTION_ATTEMPTS = 3
CONNECTION_RETRY_SECONDS = 20


def safe_error_summary(error):
    """Include nested connection causes while masking API credentials."""
    parts = []
    seen = set()
    current = error
    while current is not None and id(current) not in seen and len(parts) < 6:
        seen.add(id(current))
        parts.append(f"{type(current).__name__}: {current}")
        current = current.__cause__ or current.__context__
    summary = " <- ".join(parts)
    for variable in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "DATABASE_URL"):
        secret = os.environ.get(variable)
        if secret:
            summary = summary.replace(secret, "[REDACTED]")
    summary = re.sub(
        r"(?i)\b((?:api[_-]?key|key|x-goog-api-key)\s*[:=]\s*)([^\s&\"'<>]+)",
        r"\1[REDACTED]", summary,
    )
    return summary.replace("\r", " ").replace("\n", " ")[:3000]


def generate_with_connection_retries(records, generate):
    # SDK transport packages vary. Match their connection exception classes
    # without requiring another HTTP client package to be installed.
    connection_classes = {
        "ConnectError", "ConnectTimeout", "ConnectionError", "TimeoutError",
    }
    for attempt in range(1, CONNECTION_ATTEMPTS + 1):
        try:
            return generate(records)
        except Exception as error:
            is_connection_failure = any(
                error_class.__name__ in connection_classes
                for error_class in type(error).__mro__
            )
            if not is_connection_failure or attempt == CONNECTION_ATTEMPTS:
                raise
            LOGGER.warning(
                "CONNECTION RETRY | batch=%s | attempt=%s/%s | wait_seconds=%s | %s",
                records[0]["batch_id"], attempt, CONNECTION_ATTEMPTS,
                CONNECTION_RETRY_SECONDS, safe_error_summary(error),
            )
            time.sleep(CONNECTION_RETRY_SECONDS)


def configure_logging():
    log_folder = PROJECT_FOLDER / "logs"
    log_folder.mkdir(exist_ok=True)
    LOGGER.setLevel(logging.INFO)
    LOGGER.handlers.clear()
    formatter = logging.Formatter("%(asctime)s | %(levelname)s | %(message)s")
    for handler in (
        logging.FileHandler(log_folder / "scheduled_report.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ):
        handler.setFormatter(formatter)
        LOGGER.addHandler(handler)


def classify_rating(value):
    if value is None or str(value).strip() == "":
        return "Missing rating"
    try:
        rating = Decimal(str(value).strip())
    except InvalidOperation:
        return "Invalid rating"
    if not rating.is_finite() or rating not in (1, 2, 3, 4, 5):
        return "Invalid rating"
    return "Low rating" if rating <= 2 else "No rating flag"


def count_ratings(records):
    flags = [classify_rating(row["rating"]) for row in records]
    return {
        "entries": len(records),
        "low_ratings": flags.count("Low rating"),
        "missing_ratings": flags.count("Missing rating"),
        "invalid_ratings": flags.count("Invalid rating"),
    }


def group_feedback(rows):
    batches = defaultdict(list)
    for row in rows:
        record = dict(zip(FEEDBACK_COLUMNS, row))
        batches[record["batch_id"]].append(record)
    for records in batches.values():
        records.sort(key=lambda record: record["response_id"])
    return dict(sorted(batches.items()))


def run_reports(args):
    # These imports are inside the logged run so missing dependencies are logged.
    from ai_report import MODEL_NAME, generate_ai_draft
    from database import initialize_database, load_feedback
    from report_storage import (
        initialize_report_storage,
        load_reports,
        save_report_draft,
        source_fingerprint,
    )

    initialize_database()
    initialize_report_storage()
    batches = group_feedback(load_feedback())
    if args.batch_id is not None:
        if args.batch_id not in batches:
            LOGGER.error("The requested batch was not found: %s", args.batch_id)
            return 1
        batches = {args.batch_id: batches[args.batch_id]}

    LOGGER.info("RUN START | mode=%s | saved_batches=%s | runner_version=cloud-1",
                "check only" if args.check_only else "generate drafts", len(batches))
    if not batches:
        LOGGER.info("No saved feedback is available. No Gemini request was made.")

    eligible = generated = skipped = failed = 0
    for batch_id, records in batches.items():
        try:
            source_hash = source_fingerprint(batch_id, records)
            existing = load_reports(batch_id, source_hash)
            if existing:
                skipped += 1
                LOGGER.info(
                    "SKIP | batch=%s | a report already exists for these exact "
                    "source records | latest_status=%s",
                    batch_id, existing[0]["status"],
                )
                continue

            eligible += 1
            counts = count_ratings(records)
            LOGGER.info("READY | batch=%s | entries=%s | low=%s | missing=%s | invalid=%s",
                        batch_id, counts["entries"], counts["low_ratings"],
                        counts["missing_ratings"], counts["invalid_ratings"])
            if args.check_only:
                continue

            analysis = generate_with_connection_retries(records, generate_ai_draft)

            # Do not store a draft for source records that changed during the call.
            current = group_feedback(load_feedback()).get(batch_id, [])
            if source_fingerprint(batch_id, current) != source_hash:
                raise ValueError(
                    "The source batch changed during generation. Run again to "
                    "analyze its current records."
                )
            if load_reports(batch_id, source_hash):
                skipped += 1
                LOGGER.info("SKIP | batch=%s | another run saved a report meanwhile",
                            batch_id)
                continue

            packet = {
                "batch_id": batch_id,
                "model": MODEL_NAME,
                "method": "Scheduled Gemini API routine",
                "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "source_hash": source_hash,
                "source_records": records,
                "input_counts": counts,
                "suggested_timing": SUGGESTED_TIMING,
                "analysis": analysis,
            }
            stored = save_report_draft(packet, skip_existing=True)
            if stored is None:
                skipped += 1
                LOGGER.info("SKIP | batch=%s | another run saved a report meanwhile", batch_id)
                continue
            generated += 1
            LOGGER.info("SAVED | batch=%s | report_id=%s | status=%s",
                        batch_id, stored["report_id"], stored["status"])

        except Exception as error:
            failed += 1
            code = getattr(error, "code", None)
            if code in (429, 503):
                LOGGER.error(
                    "FAILED | batch=%s | Gemini API %s | no new draft was saved; "
                    "this batch remains eligible for a later run", batch_id, code,
                )
            elif isinstance(error, (ValueError, DatabaseError)):
                LOGGER.error("FAILED | batch=%s | %s", batch_id, safe_error_summary(error))
            else:
                LOGGER.error("FAILED | batch=%s | %s | no draft saved",
                             batch_id, safe_error_summary(error))

    LOGGER.info("RUN END | eligible=%s | generated=%s | skipped=%s | failed=%s",
                eligible, generated, skipped, failed)
    if args.check_only:
        LOGGER.info("CHECK ONLY | no feedback was sent to Gemini and no draft was generated.")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-only", action="store_true",
        help="Show eligible batches and rating counts without calling Gemini.",
    )
    parser.add_argument(
        "--batch-id", help="Optionally check/process one named batch only.",
    )
    args = parser.parse_args(argv)
    configure_logging()
    try:
        return run_reports(args)
    except ImportError as error:
        LOGGER.error(
            "Required project file or package is unavailable (%s). Install "
            "requirements.txt and keep the helper files together.",
            getattr(error, "name", None) or type(error).__name__,
        )
        return 1
    except Exception as error:
        LOGGER.error("The scheduled run could not start: %s", safe_error_summary(error))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
