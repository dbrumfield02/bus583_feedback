"""Test cloud storage against a disposable PostgreSQL database, never Neon.

CI supplies BUS583_TEST_DATABASE_URL for its local container. These tests make
no Gemini requests and must never be pointed at the deployed app's database.
"""

import csv
import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import database
import report_storage


class InputRuleTests(unittest.TestCase):
    def test_same_trap_is_rejected_before_opening_a_database_connection(self):
        with (ROOT / 'examples/build7_trap.csv').open(encoding='utf-8-sig', newline='') as file:
            records = [tuple(row[key] for key in ('response_id', 'batch_id', 'rating', 'feedback')) for row in csv.DictReader(file)]
        with patch.object(database, 'database_connection') as connect:
            with self.assertRaises(database.DuplicateFeedbackError):
                database.save_feedback(records)
            connect.assert_not_called()

    def test_identifiers_are_trimmed_but_comments_and_ratings_are_preserved(self):
        rows, _ = database.normalize_feedback([(' A1\t', ' BATCH ', ' 2 ', '  Comment.  ')])
        self.assertEqual(rows, [('A1', 'BATCH', ' 2 ', '  Comment.  ')])

    def test_same_id_in_different_batches_remains_valid(self):
        rows, _ = database.normalize_feedback([('A1', 'B1', '1', 'One.'), ('A1', 'B2', '', 'Two.')])
        self.assertEqual(len(rows), 2)


class SourceValidationTests(unittest.TestCase):
    def setUp(self):
        from ai_report import DraftAnalysis, validate_against_source
        self.schema = DraftAnalysis
        self.validate = validate_against_source
        self.packet = json.loads((ROOT / 'examples/original_gemini_draft.json').read_text(encoding='utf-8-sig'))

    def test_original_saved_gemini_output_passes_source_checks(self):
        self.validate(self.schema.model_validate(self.packet['analysis']), self.packet['source_records'])

    def test_altered_quote_is_rejected(self):
        changed = copy.deepcopy(self.packet['analysis'])
        changed['reviews'][0]['evidence'] = 'This quotation does not appear in the comment.'
        with self.assertRaises(ValueError):
            self.validate(self.schema.model_validate(changed), self.packet['source_records'])

    def test_missing_response_is_rejected(self):
        changed = copy.deepcopy(self.packet['analysis'])
        changed['reviews'].pop()
        with self.assertRaises(ValueError):
            self.validate(self.schema.model_validate(changed), self.packet['source_records'])

    def test_string_instead_of_boolean_is_rejected(self):
        changed = copy.deepcopy(self.packet['analysis'])
        changed['reviews'][0]['suggested_review'] = 'true'
        with self.assertRaises(ValueError):
            self.schema.model_validate(changed)


@unittest.skipUnless(os.environ.get('BUS583_TEST_DATABASE_URL'), 'A disposable local PostgreSQL test database is required.')
class PostgreSQLStorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from psycopg.conninfo import conninfo_to_dict
        url = os.environ['BUS583_TEST_DATABASE_URL']
        settings = conninfo_to_dict(url)
        host = settings.get('host', '')
        if not settings.get('dbname', '').startswith('bus583_test'):
            raise RuntimeError('Refusing to reset a database whose name is not bus583_test*.')
        if host not in ('localhost', '127.0.0.1', '::1') and not host.startswith('/'):
            raise RuntimeError('Refusing to test against a remote database.')
        cls.env = patch.dict(os.environ, {'DATABASE_URL': url})
        cls.env.start()
        database.initialize_database()
        report_storage.initialize_report_storage()

    @classmethod
    def tearDownClass(cls):
        cls.env.stop()

    def setUp(self):
        with database.database_connection() as connection:
            connection.execute('TRUNCATE TABLE report_drafts, feedback_entries RESTART IDENTITY')

    def create_report(self):
        packet = json.loads((ROOT / 'examples/original_gemini_draft.json').read_text(encoding='utf-8-sig'))
        records = packet['source_records']
        database.save_feedback([(r['response_id'], r['batch_id'], r['rating'], r['feedback']) for r in records])
        saved = report_storage.save_report_draft(packet)
        return saved

    def test_clean_import_including_missing_ratings(self):
        rows = [('A1', 'B', '1', 'Complaint.'), ('A2', 'B', '', 'Unrated comment.')]
        database.save_feedback(rows)
        self.assertEqual(database.load_feedback(), rows)

    def test_duplicate_whitespace_import_saves_zero_rows(self):
        with self.assertRaises(database.DuplicateFeedbackError):
            database.save_feedback([('A1', 'B', '5', 'Positive.'), ('A2', 'B', '1', 'Complaint.'), ('A2 ', 'B', '1', 'Complaint.')])
        self.assertEqual(database.load_feedback(), [])

    def test_collision_with_saved_record_preserves_existing_data(self):
        old = [('A1', 'B', '1', 'Original.')]
        database.save_feedback(old)
        with self.assertRaises(database.DuplicateFeedbackError):
            database.save_feedback([('A2', 'B', '5', 'New.'), (' A1 ', ' B ', '1', 'Repeated.')])
        self.assertEqual(database.load_feedback(), old)

    def test_concurrent_imports_cannot_save_the_same_response_twice(self):
        def attempt():
            try:
                database.save_feedback([('A1', 'B', '1', 'Complaint.')])
                return 'saved'
            except database.DuplicateFeedbackError:
                return 'duplicate'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: attempt(), range(2)))
        self.assertCountEqual(results, ['saved', 'duplicate'])
        self.assertEqual(len(database.load_feedback()), 1)

    def test_legacy_whitespace_is_detected_without_rewriting_history(self):
        with database.database_connection() as connection:
            connection.execute('INSERT INTO feedback_entries VALUES (%s, %s, %s, %s)', (' A1 ', ' B ', '1', 'Original.'))
        with self.assertRaises(database.DuplicateFeedbackError):
            database.save_feedback([('A1', 'B', '1', 'Repeated.')])
        self.assertEqual(database.load_feedback()[0][0], ' A1 ')

    def test_original_actual_gemini_example_restores_as_pending(self):
        saved = self.create_report()
        found = report_storage.load_reports(saved['batch_id'], saved['source_hash'])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]['status'], 'Pending review')
        self.assertIsNone(found[0]['reviewer'])
        self.assertEqual(len(database.load_feedback()), 25)

    def test_imported_approval_metadata_cannot_approve_a_new_draft(self):
        saved = self.create_report()
        saved.update(status='Approved', reviewer='Untrusted imported name')
        restored = report_storage.save_report_draft(saved)
        self.assertEqual(restored['status'], 'Pending review')
        self.assertIsNone(restored['reviewer'])

    def test_runner_check_only_makes_no_ai_call(self):
        import ai_report
        import scheduled_report_cloud as runner
        database.save_feedback([('A1', 'B', '1', 'Complaint.')])
        with patch.object(ai_report, 'generate_ai_draft') as generate:
            result = runner.run_reports(argparse.Namespace(check_only=True, batch_id=None))
        self.assertEqual(result, 0)
        generate.assert_not_called()

    def test_runner_saves_pending_draft_and_skips_an_existing_report(self):
        import ai_report
        import scheduled_report_cloud as runner
        packet = json.loads((ROOT / 'examples/original_gemini_draft.json').read_text(encoding='utf-8-sig'))
        database.save_feedback([(r['response_id'], r['batch_id'], r['rating'], r['feedback']) for r in packet['source_records']])
        with patch.object(ai_report, 'generate_ai_draft', return_value=packet['analysis']) as generate:
            result = runner.run_reports(argparse.Namespace(check_only=False, batch_id=None))
            self.assertEqual(result, 0)
            self.assertEqual(generate.call_count, 1)
            saved = report_storage.load_reports(packet['batch_id'], packet['source_hash'])
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]['status'], 'Pending review')
            result = runner.run_reports(argparse.Namespace(check_only=False, batch_id=None))
            self.assertEqual(result, 0)
            self.assertEqual(generate.call_count, 1)

    def test_runner_failure_does_not_save_a_draft(self):
        import ai_report
        import scheduled_report_cloud as runner
        records = [{'response_id': 'A1', 'batch_id': 'B', 'rating': '1', 'feedback': 'Complaint.'}]
        database.save_feedback([('A1', 'B', '1', 'Complaint.')])
        with patch.object(ai_report, 'generate_ai_draft', side_effect=ValueError('Synthetic test failure.')):
            with self.assertLogs('scheduled_feedback_report', level='ERROR'):
                result = runner.run_reports(argparse.Namespace(check_only=False, batch_id=None))
        self.assertEqual(result, 1)
        self.assertEqual(report_storage.load_reports('B', report_storage.source_fingerprint('B', records)), [])

    def test_approval_requires_name_and_confirmation(self):
        saved = self.create_report()
        for name, confirmed in [('', True), ('Test reviewer', False)]:
            with self.assertRaises(ValueError):
                report_storage.record_decision(saved['report_id'], 'Approved', name, review_confirmed=confirmed)
        found = report_storage.load_reports(saved['batch_id'], saved['source_hash'])[0]
        self.assertEqual(found['status'], 'Pending review')

    def test_source_change_prevents_approval(self):
        saved = self.create_report()
        database.save_feedback([('D026', saved['batch_id'], '5', 'Another response.')])
        with self.assertRaises(ValueError):
            report_storage.record_decision(saved['report_id'], 'Approved', 'Test reviewer', review_confirmed=True)
        found = report_storage.load_reports(saved['batch_id'], saved['source_hash'])[0]
        self.assertEqual(found['status'], 'Pending review')

    def test_source_change_prevents_stale_draft_save(self):
        saved = self.create_report()
        database.save_feedback([('D026', saved['batch_id'], '5', 'Another response.')])
        with self.assertRaises(ValueError):
            report_storage.save_report_draft(saved)

    def test_scheduler_duplicate_save_is_skipped(self):
        saved = self.create_report()
        result = report_storage.save_report_draft(saved, skip_existing=True)
        self.assertIsNone(result)
        self.assertEqual(len(report_storage.load_reports(saved['batch_id'], saved['source_hash'])), 1)

    def test_manual_rejection_records_a_decision(self):
        saved = self.create_report()
        report_storage.record_decision(saved['report_id'], 'Rejected', 'Test reviewer', note='Test fixture decision.')
        found = report_storage.load_reports(saved['batch_id'], saved['source_hash'])[0]
        self.assertEqual(found['status'], 'Rejected')
        self.assertEqual(found['reviewer'], 'Test reviewer')
        with self.assertRaises(ValueError):
            report_storage.record_decision(saved['report_id'], 'Approved', 'Test reviewer', review_confirmed=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
