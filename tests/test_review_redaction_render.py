"""Every path that hands a review to a non-admin must hand over the masked text.

Partial redaction used to be painted on in the browser, so the covered words
still travelled in every page source, the edit form and the search index.  This
renders each of those surfaces through the real app and asserts the words are
not in the response -- and that the admin redaction page, the one place meant
to show the original, still does.

Runs against an in-memory SQLite database; the configured database is never
touched and no mail is sent.

    PYTHONPATH=. python tests/test_review_redaction_render.py
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Point the app at a throwaway database before it is imported: Flask-SQLAlchemy
# builds its engines during `from app import ...`.
import config.default as _config  # noqa: E402

_config.SQLALCHEMY_DATABASE_URI = 'sqlite://'
_config.SQLALCHEMY_ENGINE_OPTIONS = {}

from app import app, db  # noqa: E402
from app.models import Course, CourseTerm, Review, ReviewRedaction, User  # noqa: E402
from app import redaction as R  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from sqlalchemy.dialects.mysql import LONGTEXT, MEDIUMTEXT  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402


@compiles(LONGTEXT, 'sqlite')
@compiles(MEDIUMTEXT, 'sqlite')
def _mysql_text_on_sqlite(type_, compiler, **kw):
    return 'TEXT'


@sa.event.listens_for(sa.engine.Engine, 'connect')
def _mysql_functions_on_sqlite(dbapi_connection, _record):
    # Course.related_courses uses MySQL's IF(); SQLite only gained if() in
    # 3.48, newer than the one on the CI runner.
    dbapi_connection.create_function(
        'IF', 3, lambda cond, then, other: then if cond else other)


QUOTE = '史中史'
CONTENT = ('<p>这门课就是史<strong>中</strong>史，老师完全在混。'
           '<a href="https://example.com/史中史">史中史</a></p><p>作业不多，给分还行。</p>')


class F:
    """Ids of the fixture rows, filled in by setUpModule."""


# No application context stays pushed while requests run: Flask-Login caches
# the current user on ``g``, and a request reuses an already-pushed context, so
# a long-lived one would let the first login leak into every later request.
# Database checks open their own short context instead.


def setUpModule():
    F.index_dir = tempfile.TemporaryDirectory()
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False, MAIL_SUPPRESS_SEND=True,
                      RATELIMIT_ENABLED=False, SEARCH_INDEX_DIR=F.index_dir.name)
    with app.app_context():
        _build_fixture()


def _build_fixture():
    db.create_all()

    admin = User('redact-admin', 'admin@example.com', 'x' * 12)
    admin.role = 'Admin'
    author = User('redact-author', 'author@example.com', 'x' * 12)
    reader = User('redact-reader', 'reader@example.com', 'x' * 12)
    for user in (admin, author, reader):
        user.confirmed_at = user.register_time
        db.session.add(user)
    course = Course(id=1, name='涂黑测试课')
    db.session.add(course)
    db.session.add(CourseTerm(course_id=1, term='20251', code='TEST01', courseries='TEST0101'))
    db.session.commit()

    review = Review(course=course, author=author, term='20251', content=CONTENT,
                    difficulty=2, homework=2, grading=2, gain=2, rate=8)
    review.add()
    db.session.add(ReviewRedaction(review_id=review.id, quote=QUOTE, anchor_pos=5,
                                   scope='all', reason='abuse', status='active',
                                   created_by_id=admin.id))
    db.session.commit()
    F.review_id, F.course_id = review.id, course.id
    F.admin_id, F.author_id, F.reader_id = admin.id, author.id, reader.id


def tearDownModule():
    with app.app_context():
        db.drop_all()
    F.index_dir.cleanup()


def client_as(user_id=None):
    client = app.test_client()
    if user_id is not None:
        with client.session_transaction() as session:
            session['_user_id'] = str(user_id)
            session['_fresh'] = True
    return client


class SqliteDates:
    """The indexer reads raw SQL and expects MySQL's datetime objects; SQLite
    hands back strings.  Convert them so the real indexer code can run here."""

    def __init__(self, db):
        self.session = self

    def execute(self, statement, params=None):
        from datetime import datetime
        rows = db.session.execute(statement, params or {}).fetchall()
        fixed = [tuple(datetime.fromisoformat(v) if isinstance(v, str) and i == 4 and
                       'review_redactions' not in str(statement) else v
                       for i, v in enumerate(row)) for row in rows]
        return _Rows(fixed)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


class RenderPathsTest(unittest.TestCase):
    def get(self, url, user_id=None):
        response = client_as(user_id).get(url)
        self.assertEqual(response.status_code, 200, url)
        return response.get_data(as_text=True)

    def assertMasked(self, body, where):
        self.assertNotIn(QUOTE, body, '%s leaks the redacted words' % where)
        # Percent-encoded in an href is still a leak.
        self.assertNotIn('%E5%8F%B2%E4%B8%AD', body.upper(), '%s leaks them URL-encoded' % where)
        self.assertNotIn('史<strong>中</strong>史', body, '%s leaks them across a tag' % where)
        # ...and the review really is on the page, masked, not simply absent.
        self.assertIn('就是', body, '%s does not render the review at all' % where)
        self.assertIn('█', body, '%s renders the review without the mask' % where)

    # -- pages -------------------------------------------------------------

    def test_course_page(self):
        for user_id in (None, F.reader_id, F.author_id, F.admin_id):
            body = self.get('/course/%d/' % F.course_id, user_id)
            self.assertMasked(body, 'course page (user %s)' % user_id)
            self.assertIn('review-redacted', body)
            self.assertIn('作业不多', body)  # the rest of the review is intact

    def test_home_page(self):
        self.assertMasked(self.get('/'), 'home page')

    def test_latest_reviews(self):
        self.assertMasked(self.get('/latest_reviews'), 'latest reviews')

    def test_rss_feed(self):
        self.assertMasked(self.get('/feed.xml'), 'RSS feed')

    def test_author_profile_and_review_list(self):
        self.assertMasked(self.get('/user/%d' % F.author_id), 'author profile')
        self.assertMasked(self.get('/user/%d/reviews' % F.author_id), 'author review list')

    def test_raw_course_reviews_endpoint(self):
        self.assertMasked(self.get('/course/%d/reviews/' % F.course_id), '/course/<id>/reviews/')

    def test_edit_form(self):
        body = self.get('/course/%d/review/' % F.course_id, F.author_id)
        self.assertMasked(body, 'edit form')
        self.assertIn('就是█&lt;strong&gt;█&lt;/strong&gt;█', body)
        self.assertIn('管理员已涂黑', body)

    # -- non-page consumers --------------------------------------------------

    def test_search_index_documents(self):
        from app.search.collections import review_documents
        with app.app_context():
            docs = [doc for doc in review_documents(SqliteDates(db))
                    if doc.doc_id == F.review_id]
        self.assertEqual(len(docs), 1)
        self.assertNotIn(QUOTE, docs[0].norm_text)
        self.assertIn('作业不多', docs[0].norm_text)

    def test_ai_summary_prompts(self):
        # The summary runs in a background thread: an app context, no request.
        from app.views.ai import prompt_generator as P
        with app.app_context():
            review = db.session.get(Review, F.review_id)
            self.assertNotIn(QUOTE, P.generate_embedding_prompt(review))
            self.assertNotIn(QUOTE, P.generate_summary_prompt([review], 200))

    def test_model_accessors(self):
        with app.test_request_context('/'):
            review = db.session.get(Review, F.review_id)
            self.assertEqual(review.content, CONTENT)  # the original is untouched
            self.assertNotIn(QUOTE, review.public_content)
            self.assertNotIn(QUOTE, review.content_text)
            self.assertNotIn(QUOTE, review.editable_content)

    # -- the admin page is the exception -------------------------------------

    def test_admin_redaction_page_shows_the_original(self):
        body = self.get('/review/%d/redact/' % F.review_id, F.admin_id)
        self.assertIn('史<strong>中</strong>史', body)

    def test_redaction_page_is_admin_only(self):
        for user_id in (F.reader_id, F.author_id):
            response = client_as(user_id).get('/review/%d/redact/' % F.review_id)
            self.assertEqual(response.status_code, 403)


class EditRoundTripTest(unittest.TestCase):
    """Saving the masked edit form unchanged must not destroy the original."""

    def post_edit(self, content):
        client = client_as(F.author_id)
        return client.post('/course/%d/review/' % F.course_id, data={
            'term': '20251', 'difficulty': '2', 'homework': '2', 'grading': '2',
            'gain': '2', 'rate': '8', 'content': content, 'is_ajax': 'y',
        })

    def test_unchanged_masked_text_keeps_the_original(self):
        with app.test_request_context('/'):
            masked = db.session.get(Review, F.review_id).editable_content
        self.assertNotIn(QUOTE, masked)
        response = self.post_edit(masked)
        self.assertTrue(response.get_json()['ok'])
        with app.app_context():
            review = db.session.get(Review, F.review_id)
            self.assertEqual(review.author_id, F.author_id)
            self.assertEqual(review.content, CONTENT)
            row = ReviewRedaction.query.filter_by(review_id=review.id, quote=QUOTE).one()
            self.assertEqual(row.status, 'active')


class AdminApiTest(unittest.TestCase):
    """Creating and revoking a redaction changes what readers get immediately."""

    def test_redact_then_unredact(self):
        admin = client_as(F.admin_id)
        course_url = '/course/%d/' % F.course_id
        self.assertIn('作业不多', app.test_client().get(course_url).get_data(as_text=True))

        response = admin.post('/api/review/redact/', data={
            'review_id': F.review_id, 'quote': '作业不多',
            'anchor_pos': 0, 'scope': 'all', 'reason': 'other'})
        self.assertTrue(response.get_json()['ok'], response.get_json())
        body = app.test_client().get(course_url).get_data(as_text=True)
        self.assertNotIn('作业不多', body)

        with app.app_context():
            row_id = ReviewRedaction.query.filter_by(quote='作业不多', status='active').one().id
        response = admin.post('/api/review/unredact/', data={'redaction_id': row_id})
        self.assertTrue(response.get_json()['ok'])
        body = app.test_client().get(course_url).get_data(as_text=True)
        self.assertIn('作业不多', body)
        self.assertNotIn(QUOTE, body)  # the other redaction is unaffected

    def test_non_admins_cannot_redact(self):
        reader = client_as(F.reader_id)
        response = reader.post('/api/review/redact/', data={
            'review_id': F.review_id, 'quote': '给分', 'reason': 'other'})
        self.assertFalse(response.get_json()['ok'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
