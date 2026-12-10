"""Regression tests for safely rendering review-comment reply links."""

import unittest
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Environment, FileSystemLoader, select_autoescape


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ReplyLinkParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'a' and 'reply-comment' in attributes.get('class', '').split():
            self.links.append(attributes)


class AnonymousCheckboxParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.checkboxes = []

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'input' and attributes.get('name') == 'is_anonymous':
            self.checkboxes.append(attributes)


class ReviewCommentReplyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        environment = Environment(
            loader=FileSystemLoader(PROJECT_ROOT / 'app' / 'templates'),
            autoescape=select_autoescape(('html',)),
        )
        environment.globals['url_for'] = lambda endpoint, **values: (
            '/user/' + str(values['user_id']) if endpoint == 'user.view_profile' else '/api/review/new_comment/'
        )
        environment.filters['content_filter'] = lambda value: value
        environment.filters['utctime'] = lambda value: value
        cls.template = environment.get_template('review-comments.html')

    def render_reply_link(self, username, anonymous_number=None, reply_to_id=None, reply_to=None):
        author = SimpleNamespace(id=1, username=username)
        comment = SimpleNamespace(
            author=author,
            anonymous_number=anonymous_number,
            display_name=f'匿名 {anonymous_number}' if anonymous_number else username,
            reply_to_id=reply_to_id,
            reply_to=reply_to,
            content='comment',
            id=2,
            publish_time='2026-09-04',
        )
        review = SimpleNamespace(id=102614, comments=[comment])
        user = SimpleNamespace(is_active=True, is_admin=False)

        rendered = self.template.render(review=review, user=user)
        parser = ReplyLinkParser()
        parser.feed(rendered)
        self.assertEqual(len(parser.links), 1)
        return rendered, parser.links[0]

    def test_username_ending_in_backslash_is_not_embedded_in_javascript(self):
        rendered, link = self.render_reply_link('wwh\\')

        self.assertEqual(link['href'], '#review-comment-input-102614')
        self.assertEqual(link['data-review-id'], '102614')
        self.assertEqual(link['data-comment-id'], '2')
        self.assertNotIn('wwh\\', link.values())
        self.assertNotIn('javascript:', rendered)

    def test_legacy_special_characters_remain_data(self):
        username = "legacy'\"<&\\"
        rendered, link = self.render_reply_link(username)

        self.assertNotIn(username, link.values())
        self.assertNotIn(username, rendered)
        self.assertNotIn('onclick', link)

    def test_anonymous_identity_is_hidden_in_markup_and_reply_controls(self):
        rendered, link = self.render_reply_link('private-account', anonymous_number=3)
        self.assertIn('匿名 3', rendered)
        self.assertNotIn('private-account', rendered)
        self.assertNotIn('/user/1', rendered)
        self.assertEqual(link['data-comment-id'], '2')

    def test_reply_points_at_the_exact_comment(self):
        rendered, _ = self.render_reply_link('name', reply_to_id=85, reply_to=SimpleNamespace(display_name='匿名 2'))
        self.assertIn('href="#review-comment-85"><bdi>匿名 2</bdi>', rendered)
        self.assertIn('id="review-comment-2"', rendered)

    def test_deleted_target_has_no_broken_link(self):
        rendered, _ = self.render_reply_link('name', reply_to_id=85)
        self.assertIn('回复已删除的评论', rendered)
        self.assertNotIn('href="#review-comment-85"', rendered)

    def anonymous_checkbox(self, review_is_anonymous, review_author_id, user_id):
        review = SimpleNamespace(id=7, comments=[], is_anonymous=review_is_anonymous, author_id=review_author_id)
        user = SimpleNamespace(id=user_id, is_active=True, is_admin=False)
        parser = AnonymousCheckboxParser()
        parser.feed(self.template.render(review=review, user=user))
        self.assertEqual(len(parser.checkboxes), 1)
        return parser.checkboxes[0]

    def test_anonymous_checkbox_starts_ticked_for_author_of_anonymous_review(self):
        self.assertIn('checked', self.anonymous_checkbox(True, 5, 5))

    def test_anonymous_checkbox_starts_unticked_otherwise(self):
        self.assertNotIn('checked', self.anonymous_checkbox(True, 5, 6))
        self.assertNotIn('checked', self.anonymous_checkbox(False, 5, 5))


if __name__ == '__main__':
    unittest.main()
