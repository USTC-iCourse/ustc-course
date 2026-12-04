"""Course.preload_latest_terms: one query per page instead of a latest_term N+1.

course-list.html (course list and search results) renders course.latest_term
per row.  latest_term is a cached_property backed by a lazy='dynamic'
relationship, so each row would run its own
SELECT ... ORDER BY term DESC LIMIT 1.  This checks the batch loader picks the
same term terms[0] would, caches it so later template access is free, and costs
exactly one query no matter how many courses are on the page.

Runs against an in-memory SQLite database; the database is not modified.

    PYTHONPATH=. python3 tests/test_course_preload.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sqlalchemy as sa  # noqa: E402

# Point the app at a throwaway database before it is imported: Flask-SQLAlchemy
# builds its engines during `from app import ...`, and this test must never
# touch the configured (MySQL) database.
import config.default as _config  # noqa: E402

_config.SQLALCHEMY_DATABASE_URI = 'sqlite://'
_config.SQLALCHEMY_ENGINE_OPTIONS = {}

from app import app, db  # noqa: E402
from app.models import Course, CourseTerm  # noqa: E402

# Course eagerly joins depts/teachers, so the whole schema has to exist on
# SQLite -- render the MySQL-only column types the models use as TEXT.
from sqlalchemy.dialects.mysql import LONGTEXT, MEDIUMTEXT  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402


@compiles(LONGTEXT, 'sqlite')
@compiles(MEDIUMTEXT, 'sqlite')
def _mysql_text_on_sqlite(type_, compiler, **kw):
    return 'TEXT'


#: Every statement SQLAlchemy executes, recorded process-wide.
STATEMENTS = []


def _record(conn, cursor, statement, parameters, context, executemany):
    STATEMENTS.append(statement)


sa.event.listen(sa.engine.Engine, 'before_cursor_execute', _record)


class PreloadLatestTermsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = app.app_context()
        cls.ctx.push()
        db.create_all()
        cls.course_a = Course(id=-1, name='数值分析')
        cls.course_b = Course(id=-2, name='课程号缺失的课')
        db.session.add(cls.course_a)
        db.session.add(cls.course_b)
        db.session.add(CourseTerm(course_id=-1, term='20241', code='001046', courseries='00104601'))
        db.session.add(CourseTerm(course_id=-1, term='20251', code='001046', courseries='00104602'))
        db.session.commit()  # course -2 deliberately has no terms at all

    @classmethod
    def tearDownClass(cls):
        db.session.rollback()
        db.session.remove()
        cls.ctx.pop()

    def setUp(self):
        STATEMENTS.clear()

    def _all_courses(self):
        db.session.expire_all()
        return (Course.query.filter(Course.id.in_([-1, -2]))
                .order_by(Course.id.desc()).all())

    def test_one_query_for_whole_page_and_no_queries_afterwards(self):
        courses = self._all_courses()
        STATEMENTS.clear()

        Course.preload_latest_terms(courses)
        self.assertEqual(len(STATEMENTS), 1)
        STATEMENTS.clear()

        # Template access after the preload must not touch the database:
        # course-list.html and course.html read these very attributes.
        for course in courses:
            course.latest_term
        courses[0].courseries
        self.assertEqual(STATEMENTS, [])

    def test_preloaded_latest_term_matches_terms_zero(self):
        courses = self._all_courses()
        Course.preload_latest_terms(courses)

        self.assertEqual(courses[0].latest_term.term, '20251')
        self.assertEqual(courses[0].courseries, '00104602')
        self.assertEqual(courses[0].latest_term.code, '001046')

        # The same value an unloaded lazy relationship would have produced.
        db.session.expire_all()
        self.assertEqual(courses[0].terms[0].term, '20251')

    def test_course_without_terms_preloads_none(self):
        courses = self._all_courses()
        Course.preload_latest_terms(courses)
        self.assertIsNone(courses[1].latest_term)

        # None is cached too: the template's `if course.latest_term` guard
        # must not fall through to a per-row query.
        STATEMENTS.clear()
        self.assertIsNone(courses[1].latest_term)
        self.assertEqual(STATEMENTS, [])

    def test_empty_input_runs_no_query(self):
        STATEMENTS.clear()
        Course.preload_latest_terms([])
        self.assertEqual(STATEMENTS, [])


if __name__ == '__main__':
    unittest.main()
