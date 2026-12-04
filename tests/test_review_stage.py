"""Review.stage: when a review was written relative to taking the course (#65).

Checks that the review form accepts only a known stage (or none), that writing
and editing a review stores and clears it, that the course page labels each
review and filters by stage, and that the migration adds and removes the
columns.

Runs against an in-memory SQLite database; the configured database is never
touched.

    PYTHONPATH=. python3 tests/test_review_stage.py
"""

import os
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sqlalchemy as sa  # noqa: E402
from flask import g  # noqa: E402

# Point the app at a throwaway database before it is imported: Flask-SQLAlchemy
# builds its engines during `from app import ...`.
import config.default as _config  # noqa: E402

_config.SQLALCHEMY_DATABASE_URI = 'sqlite://'
_config.SQLALCHEMY_ENGINE_OPTIONS = {}

from app import app, db  # noqa: E402
from app.forms import ReviewForm  # noqa: E402
from app.models import (Course, CourseRate, CourseTerm, Review,  # noqa: E402
                        ReviewHistory, REVIEW_STAGES, User)

from sqlalchemy.dialects.mysql import LONGTEXT, MEDIUMTEXT  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402


# Course.course_rate orders by MySQL's IF(); SQLite only has it from 3.48.
@sa.event.listens_for(sa.engine.Engine, 'connect')
def _mysql_if_on_sqlite(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith('sqlite3'):
        dbapi_connection.create_function('IF', 3, lambda cond, a, b: a if cond else b)


@compiles(LONGTEXT, 'sqlite')
@compiles(MEDIUMTEXT, 'sqlite')
def _mysql_text_on_sqlite(type_, compiler, **kw):
    return 'TEXT'


COURSE_ID = 9065


class ReviewStageFormTest(unittest.TestCase):
    def validate(self, **data):
        data.setdefault('term', '20251')
        data.setdefault('content', 'x')
        with app.test_request_context(method='POST', data=data):
            app.config['WTF_CSRF_ENABLED'] = False
            form = ReviewForm()
            return form.validate(), form.stage.data

    def test_known_stages_are_accepted(self):
        for key in REVIEW_STAGES:
            self.assertEqual(self.validate(stage=str(key)), (True, key))

    def test_stage_is_optional(self):
        self.assertEqual(self.validate(), (True, None))
        self.assertEqual(self.validate(stage=''), (True, None))

    def test_unknown_stages_are_rejected(self):
        for value in ('0', '4', '-1', 'graded'):
            self.assertFalse(self.validate(stage=value)[0], value)


class ReviewStageDisplayTest(unittest.TestCase):
    def test_display(self):
        self.assertEqual(Review(stage=1).stage_display, '未选课')
        self.assertEqual(Review(stage=2).stage_display, '学期中未出分')
        self.assertEqual(Review(stage=3).stage_display, '已出分')
        self.assertIsNone(Review(stage=None).stage_display)


class ReviewStageViewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config['WTF_CSRF_ENABLED'] = False
        app.config['RATELIMIT_ENABLED'] = False
        # Saving a review starts a background thread that asks an external
        # model to re-summarise the course; keep the test offline.
        cls.no_summary = patch('app.views.review.async_update_course_summary')
        cls.no_summary.start()
        cls.ctx = app.app_context()
        cls.ctx.push()
        db.create_all()
        db.session.add(Course(id=COURSE_ID, name='数学分析'))
        db.session.add(CourseRate(id=COURSE_ID))
        db.session.add(CourseTerm(course_id=COURSE_ID, term='20251', code='MATH1006', courseries='MATH1006.01'))
        cls.user_ids = []
        for i in range(5):
            user = User('stage%d' % i, 'stage%d@example.com' % i, 'x')
            user.id = 9100 + i
            user.identity = 'Student'
            user.active = True
            db.session.add(user)
            cls.user_ids.append(user.id)
        db.session.commit()
        # The first four write a review; the last one writes through the view.
        for user_id, stage in zip(cls.user_ids[:4], (1, 2, 3, None)):
            db.session.add(Review(course_id=COURSE_ID, author_id=user_id, term='20251',
                                  stage=stage, content='review by %d' % user_id))
        db.session.commit()

    @classmethod
    def tearDownClass(cls):
        db.session.rollback()
        db.session.remove()
        cls.ctx.pop()
        cls.no_summary.stop()

    def setUp(self):
        # Requests run inside the app context pushed above, so Flask reuses it
        # -- and its `g`, where Flask-Login caches the current user.  Drop that
        # cache so each test sees only its own login.
        g.pop('_login_user', None)

    def client_as(self, user_id):
        client = app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = str(user_id)
        return client

    def course_page(self, **args):
        g.pop('_login_user', None)
        response = app.test_client().get('/course/%d/' % COURSE_ID, query_string=args)
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        authors = set(int(n) for n in re.findall(r'review by (\d+)', html))
        return html, authors

    def test_course_page_labels_reviews_with_a_stage(self):
        html, authors = self.course_page()
        self.assertEqual(authors, set(self.user_ids[:4]))
        labels = re.findall(r'review-stage-label"[^>]*>([^<]+)<', html)
        self.assertEqual(sorted(labels), sorted(REVIEW_STAGES.values()))

    def test_course_page_filters_by_stage(self):
        for stage, author in zip((1, 2, 3), self.user_ids):
            self.assertEqual(self.course_page(stage=stage)[1], {author}, stage)
        # 0 selects the reviews that do not state a stage
        self.assertEqual(self.course_page(stage=0)[1], {self.user_ids[3]})

    def test_unknown_stage_filter_shows_everything(self):
        self.assertEqual(self.course_page(stage=7)[1], set(self.user_ids[:4]))
        # what the filter form submits for 全部
        self.assertEqual(self.course_page(stage='')[1], set(self.user_ids[:4]))

    def test_filter_shows_counts_and_keeps_other_filters(self):
        html, _ = self.course_page(stage=3, sort_by='pubtime')
        self.assertIn('已出分 (1)', html)
        self.assertIn('未标注 (1)', html)
        # changing the sort, term or rating keeps the stage ...
        self.assertRegex(html, r'sort_by=pubtime[^"]*stage=3|stage=3[^"]*sort_by=pubtime')
        # ... and changing the stage keeps the sort
        self.assertIn('<input type="hidden" name="sort_by" value="pubtime">', html)
        self.assertRegex(html, r'<option value="3" selected>已出分 \(1\)</option>')

    def test_writing_and_editing_a_review_stores_the_stage(self):
        user_id = self.user_ids[4]
        client = self.client_as(user_id)
        url = '/course/%d/review/' % COURSE_ID

        page = client.get(url)
        self.assertEqual(page.status_code, 200, page.headers.get("Location"))
        self.assertEqual(page.get_data(as_text=True).count('name="stage"'), len(REVIEW_STAGES))

        def post(**extra):
            data = dict(term='20251', content='<p>review by %d</p>' % user_id, is_ajax='y')
            data.update(extra)
            response = client.post(url, data=data)
            self.assertTrue(response.get_json()['ok'])
            db.session.expire_all()
            return Review.query.filter_by(course_id=COURSE_ID, author_id=user_id).one()

        self.assertEqual(post(stage='2').stage, 2)
        self.assertEqual(post(stage='3').stage, 3)
        self.assertIsNone(post().stage)  # unselecting clears it

        history = (ReviewHistory.query.filter_by(course_id=COURSE_ID, author_id=user_id)
                   .order_by(ReviewHistory.id).all())
        self.assertEqual([h.stage for h in history], [2, 3, None])

    def test_out_of_range_stage_is_not_stored(self):
        client = self.client_as(self.user_ids[0])
        response = client.post('/course/%d/review/' % COURSE_ID,
                               data=dict(term='20251', content='<p>x</p>', stage='9', is_ajax='y'))
        self.assertFalse(response.get_json()['ok'])
        db.session.expire_all()
        review = Review.query.filter_by(course_id=COURSE_ID, author_id=self.user_ids[0]).one()
        self.assertEqual(review.stage, 1)


class ReviewStageMigrationTest(unittest.TestCase):
    def test_upgrade_adds_and_downgrade_removes_the_columns(self):
        import importlib.util
        from alembic.migration import MigrationContext
        from alembic.operations import Operations

        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'migrations', 'versions', 'c3e8b1f4a925_add_review_stage.py')
        spec = importlib.util.spec_from_file_location('review_stage_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.assertEqual(migration.down_revision, '7a2f4c9e1d38')

        engine = sa.create_engine('sqlite://')
        with engine.begin() as conn:
            conn.execute(sa.text('CREATE TABLE reviews (id INTEGER PRIMARY KEY)'))
            conn.execute(sa.text('CREATE TABLE review_history (id INTEGER PRIMARY KEY)'))
            conn.execute(sa.text('INSERT INTO reviews (id) VALUES (1)'))
            op = Operations(MigrationContext.configure(conn))
            migration.op = op

            def columns(table):
                return {c['name']: c for c in sa.inspect(conn).get_columns(table)}

            migration.upgrade()
            for table in ('reviews', 'review_history'):
                self.assertIn('stage', columns(table))
                self.assertTrue(columns(table)['stage']['nullable'])
            # existing reviews are left unstated
            self.assertIsNone(conn.execute(sa.text('SELECT stage FROM reviews')).scalar())

            migration.downgrade()
            for table in ('reviews', 'review_history'):
                self.assertNotIn('stage', columns(table))


if __name__ == '__main__':
    unittest.main()
