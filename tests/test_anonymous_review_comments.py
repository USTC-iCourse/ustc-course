"""Anonymous comments and targeted replies through the real HTTP endpoints.

Run with python tests/test_anonymous_review_comments.py. Uses in-memory SQLite.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sqlalchemy as sa
from flask import g
from sqlalchemy.dialects.mysql import LONGTEXT, MEDIUMTEXT
from sqlalchemy.ext.compiler import compiles

import config.default as config

config.SQLALCHEMY_DATABASE_URI = 'sqlite://'
config.SQLALCHEMY_ENGINE_OPTIONS = {}

from app import app, db
from app.models import Course, Notification, Review, ReviewComment, User


@compiles(LONGTEXT, 'sqlite')
@compiles(MEDIUMTEXT, 'sqlite')
def _text_on_sqlite(type_, compiler, **kw):
    return 'TEXT'


@sa.event.listens_for(sa.engine.Engine, 'connect')
def _mysql_if(dbapi_connection, connection_record):
    if dbapi_connection.__class__.__module__.startswith('sqlite3'):
        dbapi_connection.create_function('IF', 3, lambda cond, a, b: a if cond else b)


class AnonymousCommentsTest(unittest.TestCase):
    def setUp(self):
        self.ctx = app.app_context()
        self.ctx.push()
        self.addCleanup(self.ctx.pop)
        self.assertEqual(str(db.engine.url), 'sqlite://')
        app.config['WTF_CSRF_ENABLED'] = False
        db.create_all()
        self.addCleanup(db.drop_all)
        self.addCleanup(db.session.remove)

        users = [User(name, name + '@example.org', 'x')
                 for name in ('reviewer', 'reader', 'privatewriter', 'observer')]
        for user in users:
            user.active = True
            user.identity = 'Student'
        db.session.add_all(users)
        course = Course(name='测试课程')
        db.session.add(course)
        db.session.flush()
        self.reviewer, self.reader, self.writer, self.observer = [u.id for u in users]
        reviews = [Review(course_id=course.id, author_id=user_id, term='20251')
                   for user_id in (self.reviewer, self.reader)]
        db.session.add_all(reviews)
        db.session.commit()
        self.review_id, self.other_review_id = [r.id for r in reviews]

    def client_as(self, user_id):
        g.pop('_login_user', None)
        client = app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = str(user_id)
        return client

    def post_comment(self, user_id, review_id, content='comment', **options):
        response = self.client_as(user_id).post('/api/review/new_comment/', data={
            'review_id': review_id, 'content': content, **options,
        })
        self.assertEqual(response.status_code, 200)
        db.session.expire_all()
        return response.get_json()

    def comment(self, user_id, review_id, **options):
        result = self.post_comment(user_id, review_id, **options)
        self.assertTrue(result['ok'], result)
        return (ReviewComment.query.filter_by(review_id=review_id, author_id=user_id)
                .order_by(ReviewComment.id.desc()).first())

    def test_anonymous_numbers_follow_person_and_review_only(self):
        first = self.comment(self.writer, self.review_id, is_anonymous='1')
        self.assertEqual(first.anonymous_number, 1)
        signed = self.comment(self.writer, self.review_id)
        self.assertIsNone(signed.anonymous_number)
        self.assertEqual(signed.display_name, 'privatewriter')
        explicit_signed = self.comment(self.reader, self.review_id, is_anonymous='0')
        self.assertIsNone(explicit_signed.anonymous_number)
        self.assertEqual(self.comment(self.reader, self.review_id, is_anonymous='1').anonymous_number, 2)
        self.assertEqual(self.comment(self.writer, self.review_id, is_anonymous='1').anonymous_number, 1)
        self.assertEqual(self.comment(self.reader, self.other_review_id, is_anonymous='1').anonymous_number, 1)
        self.assertEqual(self.comment(self.writer, self.other_review_id, is_anonymous='1').anonymous_number, 2)

    def test_reply_only_accepts_an_existing_comment_in_the_same_review(self):
        target = self.comment(self.reader, self.other_review_id)
        for target_id in (target.id, 999999, 'not-a-comment'):
            with self.subTest(target_id=target_id):
                result = self.post_comment(self.writer, self.review_id, reply_to_id=target_id)
                self.assertFalse(result['ok'], result)
        self.assertEqual(ReviewComment.query.filter_by(review_id=self.review_id).count(), 0)
        self.assertEqual(db.session.get(Review, self.review_id).comment_count, 0)

    def test_deleting_target_preserves_reply_and_original_anonymous_number(self):
        first = self.comment(self.reader, self.review_id, is_anonymous='1')
        first_id = first.id
        second = self.comment(self.writer, self.review_id, is_anonymous='1', reply_to_id=first_id)
        self.assertEqual(second.reply_to.id, first_id)
        response = self.client_as(self.reader).post('/api/review/delete_comment/', data={'comment_id': first_id})
        self.assertTrue(response.get_json()['ok'])
        db.session.expire_all()
        self.assertEqual(second.reply_to_id, first_id)
        self.assertIsNone(second.reply_to)
        self.assertEqual(second.anonymous_number, 2)
        self.assertEqual(db.session.get(Review, self.review_id).comment_count, 1)
        self.assertFalse(self.post_comment(self.writer, self.review_id, reply_to_id=first_id)['ok'])
        self.assertEqual(self.comment(self.observer, self.review_id, is_anonymous='1').anonymous_number, 3)
        self.assertEqual(self.comment(self.reader, self.review_id, is_anonymous='1').anonymous_number, 1)

    def test_reply_and_mentions_notify_each_recipient_once_without_identifying_sender(self):
        # The same reader wrote two comments. Reply to the first after the second exists.
        first = self.comment(self.reader, self.review_id, is_anonymous='1')
        self.comment(self.reader, self.review_id, is_anonymous='1')
        reply = self.comment(self.writer, self.review_id, is_anonymous='1', reply_to_id=first.id,
                             content='@reader @observer thanks')
        self.assertEqual(reply.reply_to.id, first.id)
        notices = Notification.query.filter_by(ref_class='ReviewComment', ref_obj_id=reply.id).all()
        self.assertCountEqual([(n.to_user_id, n.operation) for n in notices], [
            (self.reader, 'reply'), (self.reviewer, 'comment'), (self.observer, 'mention'),
        ])
        with app.test_request_context():
            writer_profile = db.session.get(User, self.writer).url
            for notice in notices:
                self.assertIn(reply.display_name, notice.display_text)
                self.assertIn(reply.url, notice.display_text)
                self.assertNotIn('privatewriter', notice.display_text)
                self.assertNotIn('href="' + writer_profile + '"', notice.display_text)

    def test_review_author_gets_one_notification_when_also_replied_to_and_mentioned(self):
        target = self.comment(self.reviewer, self.review_id, is_anonymous='1')
        reply = self.comment(self.writer, self.review_id, reply_to_id=target.id, content='@reviewer hello')
        notices = Notification.query.filter_by(ref_class='ReviewComment', ref_obj_id=reply.id).all()
        self.assertEqual([(n.to_user_id, n.operation) for n in notices], [(self.reviewer, 'reply')])
        self.assertIn('privatewriter', notices[0].display_text)


if __name__ == '__main__':
    unittest.main()
