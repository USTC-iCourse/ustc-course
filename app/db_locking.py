"""Row-locking support for MariaDB: snapshot isolation and lock-conflict retries.

The write paths lock a row with SELECT ... FOR UPDATE and then read the
current values. That relies on InnoDB's classic REPEATABLE READ behaviour,
where a locking read returns the latest committed row even though the
transaction's snapshot is older. Flask-Login has usually opened that snapshot
already by loading the current user.

MariaDB 11.6.2 and later enable innodb_snapshot_isolation by default. A locking
read or a write then fails with error 1020 ("Record has changed since last
read") whenever the row changed after the snapshot was taken, so two people
commenting on the same review at once get a 500. Turn it off for every
connection to restore the behaviour the code was written for. Servers without
the variable (MySQL, older MariaDB) are left untouched.
"""

import random
import time
from functools import wraps

from flask import g, has_app_context
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import app, db

ER_CHECKREAD = 1020   # Record has changed since last read (snapshot isolation)
ER_LOCK_DEADLOCK = 1213
RETRYABLE_ERRORS = frozenset({ER_CHECKREAD, ER_LOCK_DEADLOCK})


def _disable_snapshot_isolation(dbapi_connection, connection_record):
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("SHOW VARIABLES LIKE 'innodb_snapshot_isolation'")
        if cursor.fetchone():
            cursor.execute("SET SESSION innodb_snapshot_isolation = OFF")
    finally:
        cursor.close()


with app.app_context():
    for engine in db.engines.values():
        if engine.dialect.name == 'mysql':
            event.listen(engine, 'connect', _disable_snapshot_isolation)


@event.listens_for(Session, 'after_commit')
def _note_commit(session):
    if has_app_context():
        g.db_committed = True


def _error_code(exc):
    args = getattr(exc.orig, 'args', None)
    return args[0] if args else None


def retry_on_lock_conflict(view, attempts=3):
    """Re-run a view after a deadlock or snapshot conflict.

    The view is retried only if it has not committed anything yet in the
    failed attempt. Rolling back then discards every write of that attempt,
    including notifications, so a retry cannot send anything twice. A
    conflict after a commit is re-raised as before.
    """
    @wraps(view)
    def wrapper(*args, **kwargs):
        for attempt in range(1, attempts + 1):
            g.db_committed = False
            try:
                return view(*args, **kwargs)
            except OperationalError as exc:
                db.session.rollback()
                if (_error_code(exc) not in RETRYABLE_ERRORS or g.db_committed
                        or attempt == attempts):
                    raise
                app.logger.info('Retrying %s after lock conflict %s (attempt %d)',
                                view.__name__, _error_code(exc), attempt)
                time.sleep(random.uniform(0.01, 0.05) * attempt)
    return wrapper
