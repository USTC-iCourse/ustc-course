"""Snapshot-isolation setup and lock-conflict retries (app/db_locking.py).

Run with python tests/test_db_locking.py. Uses in-memory SQLite; the
MariaDB-specific behaviour is exercised with a fake DB-API connection.
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config.default as config

config.SQLALCHEMY_DATABASE_URI = 'sqlite://'
config.SQLALCHEMY_ENGINE_OPTIONS = {}

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app import app, db, db_locking
from app.db_locking import retry_on_lock_conflict


def lock_error(code):
    return OperationalError('SELECT 1 FOR UPDATE', {}, Exception(code, 'conflict'))


class FakeCursor:
    def __init__(self, has_variable):
        self.has_variable = has_variable
        self.statements = []

    def execute(self, statement):
        self.statements.append(statement)

    def fetchone(self):
        return ('innodb_snapshot_isolation', 'ON') if self.has_variable else None

    def close(self):
        pass


class FakeConnection:
    def __init__(self, has_variable):
        self.cursor_obj = FakeCursor(has_variable)

    def cursor(self):
        return self.cursor_obj


class SnapshotIsolationTest(unittest.TestCase):
    def test_turned_off_when_the_server_has_it(self):
        conn = FakeConnection(has_variable=True)
        db_locking._disable_snapshot_isolation(conn, None)
        self.assertEqual(conn.cursor_obj.statements[-1], 'SET SESSION innodb_snapshot_isolation = OFF')

    def test_left_alone_on_servers_without_it(self):
        conn = FakeConnection(has_variable=False)
        db_locking._disable_snapshot_isolation(conn, None)
        self.assertEqual(len(conn.cursor_obj.statements), 1)
        self.assertTrue(conn.cursor_obj.statements[0].startswith('SHOW VARIABLES'))

    def test_sqlite_engine_is_not_hooked(self):
        with app.app_context():
            with db.engine.connect() as connection:
                self.assertEqual(connection.execute(text('SELECT 1')).scalar(), 1)


class RetryTest(unittest.TestCase):
    def setUp(self):
        self.ctx = app.test_request_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        self.addCleanup(db.session.remove)
        sleep = mock.patch('app.db_locking.time.sleep')
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)

    def run_view(self, outcomes):
        calls = []

        @retry_on_lock_conflict
        def view():
            calls.append(1)
            outcome = outcomes[len(calls) - 1]
            if outcome == 'commit-then-conflict':
                db.session.commit()
                raise lock_error(1213)
            if isinstance(outcome, int):
                raise lock_error(outcome)
            return outcome

        return view, calls

    def test_retries_snapshot_conflict_and_deadlock(self):
        view, calls = self.run_view([1020, 1213, 'ok'])
        self.assertEqual(view(), 'ok')
        self.assertEqual(len(calls), 3)
        self.assertEqual(self.sleep.call_count, 2)

    def test_gives_up_after_three_attempts(self):
        view, calls = self.run_view([1213, 1213, 1213, 'ok'])
        with self.assertRaises(OperationalError):
            view()
        self.assertEqual(len(calls), 3)

    def test_other_errors_are_not_retried(self):
        view, calls = self.run_view([2006, 'ok'])
        with self.assertRaises(OperationalError):
            view()
        self.assertEqual(len(calls), 1)

    def test_no_retry_after_a_commit(self):
        # Something was already committed (e.g. a notification); re-running
        # the view could repeat it, so the error must surface instead.
        view, calls = self.run_view(['commit-then-conflict', 'ok'])
        with self.assertRaises(OperationalError):
            view()
        self.assertEqual(len(calls), 1)

    def test_rolls_back_before_retrying(self):
        view, calls = self.run_view([1020, 'ok'])
        with mock.patch.object(db.session, 'rollback', wraps=db.session.rollback) as rollback:
            self.assertEqual(view(), 'ok')
        self.assertEqual(rollback.call_count, 1)


if __name__ == '__main__':
    unittest.main()
