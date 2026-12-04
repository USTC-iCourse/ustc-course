"""Unit tests for partial review redaction.

These need no database and no mail server.  They pin down the two contracts the
feature rests on:

* ``html_to_text`` produces exactly what a browser ``TreeWalker(SHOW_TEXT)``
  produces, because the offsets stored with a redaction are measured in that
  coordinate system by the admin page and on the server;
* ``remap`` tells "the author deleted the offending words" apart from "the
  author disguised them"; and
* ``redact_html`` removes the covered words from the HTML itself, so nothing a
  non-admin receives -- page, feed, edit form, index -- contains them.

Every page, feed and form that renders a review is checked end to end in
``tests/test_review_redaction_render.py``, against the app and SQLite.

    PYTHONPATH=. python tests/test_review_redaction.py
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import redaction as R  # noqa: E402


class TestHtmlToText(unittest.TestCase):
    def test_tags_do_not_break_a_word(self):
        # The point of matching on text rather than on the HTML source: an
        # author bolding one character must not shake the mask loose.
        self.assertEqual(R.html_to_text('<p>史<strong>中</strong>史</p>'), '史中史')

    def test_no_separator_is_inserted_between_nodes(self):
        # A browser TreeWalker concatenates text nodes with nothing in between,
        # so neither may this -- an extra space would shift every later offset.
        self.assertEqual(R.html_to_text('<p>abc</p><p>def</p>'), 'abcdef')

    def test_entities_are_decoded(self):
        self.assertEqual(R.html_to_text('<p>a&amp;b&nbsp;c</p>'), 'a&b\xa0c')

    def test_script_and_style_contribute_nothing(self):
        self.assertEqual(
            R.html_to_text('<p>a</p><script>var x = 1;</script><style>p{}</style><p>b</p>'),
            'ab')

    def test_comments_contribute_nothing(self):
        self.assertEqual(R.html_to_text('<p>a<!-- hidden -->b</p>'), 'ab')

    def test_empty_content(self):
        self.assertEqual(R.html_to_text(''), '')
        self.assertEqual(R.html_to_text(None), '')


class TestOccurrences(unittest.TestCase):
    def test_every_occurrence_is_found(self):
        self.assertEqual(R.find_occurrences('史中史很水，史中史', '史中史'), [0, 6])

    def test_overlapping_matches_are_kept(self):
        # Masking "aa" in "aaa" has to cover all three characters; stepping by
        # the quote length would leave a bare one behind.
        self.assertEqual(R.find_occurrences('aaa', 'aa'), [0, 1])

    def test_nearest_occurrence_picks_by_distance(self):
        text = '史中史很水，后面又提了一次史中史'
        self.assertEqual(R.nearest_occurrence(text, '史中史', 0), 0)
        self.assertEqual(R.nearest_occurrence(text, '史中史', 13), 13)

    def test_nearest_occurrence_when_absent(self):
        self.assertIsNone(R.nearest_occurrence('这门课很好', '史中史', 0))


class TestNormalizeQuote(unittest.TestCase):
    def test_a_dragged_selection_loses_its_stray_whitespace(self):
        self.assertEqual(R.normalize_quote('  史中史 '), '史中史')

    def test_whitespace_only_selection_is_rejected(self):
        self.assertIsNone(R.normalize_quote('   '))
        self.assertIsNone(R.normalize_quote(''))
        self.assertIsNone(R.normalize_quote(None))

    def test_an_overlong_selection_is_rejected(self):
        # Past this length the admin means to block the review, not mask a word.
        self.assertIsNone(R.normalize_quote('长' * (R.MAX_QUOTE_LENGTH + 1)))
        self.assertIsNotNone(R.normalize_quote('长' * R.MAX_QUOTE_LENGTH))


class TestRemap(unittest.TestCase):
    """The three verdicts, which are what the alert mail reports."""

    def test_an_edit_elsewhere_leaves_the_span_intact(self):
        old = '史中史真的很水'
        new = '补充一句：史中史真的很水'
        start, end, verdict = R.remap(old, new, 0, 3)
        self.assertEqual(verdict, R.INTACT)
        self.assertEqual(new[start:end], '史中史')

    def test_deleting_the_words_reads_as_deleted(self):
        # The author took the offending text out -- nothing left to cover.
        _start, _end, verdict = R.remap('史中史真的很水', '真的很水', 0, 3)
        self.assertEqual(verdict, R.DELETED)

    def test_splicing_characters_in_reads_as_tampered(self):
        # The evasion shape: the words survive in pieces with symbols wedged
        # between them.  A plain "is the string still there?" check sees only
        # that the quote is gone, exactly as it would for a clean deletion.
        old = '史中史真的很水'
        new = '史*中*史真的很水'
        start, end, verdict = R.remap(old, new, 0, 3)
        self.assertEqual(verdict, R.TAMPERED)
        # The reported span covers the inserted characters too, so the mail
        # quotes what is actually on screen now.
        self.assertEqual(new[start:end], '史*中*史')

    def test_partial_deletion_reads_as_tampered(self):
        _start, _end, verdict = R.remap('史中史真的很水', '史史真的很水', 0, 3)
        self.assertEqual(verdict, R.TAMPERED)

    def test_text_inserted_against_a_boundary_is_not_tampering(self):
        # Writing immediately before or after the span is ordinary editing.
        _start, _end, verdict = R.remap('史中史很水', '很史中史很水', 2, 5)
        self.assertEqual(verdict, R.INTACT)

    def test_replacing_the_whole_review_reads_as_deleted(self):
        # The diff cannot distinguish this from an honest deletion, and
        # neither can anything else -- which is why every edit mails the admins.
        _start, _end, verdict = R.remap('史中史真的很水', '这门课其实还行', 0, 3)
        self.assertEqual(verdict, R.DELETED)

    def test_a_degenerate_span_is_treated_as_gone(self):
        self.assertEqual(R.remap('abc', 'abc', 2, 2)[2], R.DELETED)
        self.assertEqual(R.remap('abc', 'abc', None, None)[2], R.DELETED)


Q = R.Redaction


class TestRedactHtml(unittest.TestCase):
    """The server-side mask: what leaves the process must not hold the words."""

    def test_every_occurrence_is_replaced(self):
        out = R.redact_html('<p>史中史很水，史中史</p>', [Q('史中史', 'all', 0)])
        self.assertNotIn('史中史', out)
        self.assertEqual(R.html_to_text(out), '███很水，███')
        self.assertIn('class="review-redacted"', out)

    def test_a_quote_split_across_tags_is_still_covered(self):
        out = R.redact_html('<p>就是史<strong>中</strong>史，混</p>', [Q('史中史', 'all', 2)])
        self.assertEqual(R.html_to_text(out), '就是███，混')
        self.assertIn('<strong>', out)  # the markup around it survives

    def test_once_scope_covers_only_the_anchored_occurrence(self):
        text_html = '<p>史中史，后面又提了一次史中史</p>'
        out = R.redact_html(text_html, [Q('史中史', 'once', 13)])
        self.assertEqual(R.html_to_text(out), '史中史，后面又提了一次███')

    def test_attributes_and_comments_are_scrubbed(self):
        html_in = ('<p><a href="https://example.com/史中史" title="史中史">链接</a>'
                   '<img alt="史中史" src="/x.png">史中史<!-- 史中史 --></p>')
        out = R.redact_html(html_in, [Q('史中史', 'all', 2)])
        self.assertNotIn('史中史', out)
        # percent-encoding would be another way to leak it
        self.assertNotIn('%E5%8F%B2', out.upper())

    def test_the_edit_form_variant_has_no_wrapper_markup(self):
        out = R.redact_html('<p>就是史中史</p>', [Q('史中史', 'all', 2)], wrap=False)
        self.assertEqual(out, '<p>就是███</p>')

    def test_text_outside_any_element_is_kept_and_escaped(self):
        out = R.redact_html('a &lt;b&gt; 史中史<p>c</p>', [Q('史中史', 'all', 0)])
        self.assertEqual(out, 'a &lt;b&gt; <span class="review-redacted" title="%s">███</span><p>c</p>'
                         % R.MASK_TITLE)

    def test_unmatched_redactions_leave_the_html_untouched(self):
        original = '<p>这门课很好&nbsp;<br>真的</p>'
        self.assertIs(R.redact_html(original, [Q('史中史', 'all', 0)]), original)
        self.assertIs(R.redact_html(original, []), original)
        self.assertIsNone(R.redact_html(None, [Q('史中史', 'all', 0)]))

    def test_the_text_walk_agrees_with_html_to_text(self):
        import lxml.html
        samples = [
            '<p>a<b>b</b>c</p><p>d</p>',
            'lead<p>x<!-- c -->y</p>tail',
            '<p>a</p><script>s</script><style>p{}</style><p>b</p>',
            '<ul><li>一</li><li>二<em>三</em>四</li></ul>五',
        ]
        for sample in samples:
            root = lxml.html.fragment_fromstring(sample, create_parent='div')
            walked = ''.join(getattr(o, a) or '' for o, a in R._text_slots(root))
            self.assertEqual(walked, R.html_to_text(sample), sample)


class TestEndToEnd(unittest.TestCase):
    """The scenario the feature exists for, from the admin's click onward."""

    ORIGINAL = '<p>这门课就是史中史，老师完全在混</p>'

    def redact(self, html, selection):
        """What the API does when an admin drags across `selection`."""
        quote = R.normalize_quote(selection)
        text = R.html_to_text(html)
        occurrences = R.find_occurrences(text, quote)
        self.assertTrue(occurrences, 'the selection must exist in the review')
        return quote, occurrences[0]

    def test_the_mask_survives_an_edit_that_moves_the_text(self):
        quote, _pos = self.redact(self.ORIGINAL, '史中史')
        edited = '<p>先说结论：这门课就是史中史，老师完全在混</p>'
        # Nothing was re-anchored and no diff was consulted: the string is
        # simply still there, which is the whole point of matching on text.
        self.assertTrue(R.find_occurrences(R.html_to_text(edited), quote))

    def test_the_mask_survives_the_author_bolding_a_character(self):
        quote, _pos = self.redact(self.ORIGINAL, '史中史')
        edited = '<p>这门课就是史<strong>中</strong>史，老师完全在混</p>'
        self.assertTrue(R.find_occurrences(R.html_to_text(edited), quote))

    def test_disguising_the_words_is_reported_as_tampering(self):
        quote, pos = self.redact(self.ORIGINAL, '史中史')
        edited = '<p>这门课就是史*中*史，老师完全在混</p>'
        new_text = R.html_to_text(edited)
        self.assertFalse(R.find_occurrences(new_text, quote))
        _s, _e, verdict = R.remap(R.html_to_text(self.ORIGINAL), new_text,
                                  pos, pos + len(quote))
        self.assertEqual(verdict, R.TAMPERED)

    def test_removing_the_words_resolves_the_redaction(self):
        quote, pos = self.redact(self.ORIGINAL, '史中史')
        edited = '<p>这门课一般，老师完全在混</p>'
        new_text = R.html_to_text(edited)
        self.assertFalse(R.find_occurrences(new_text, quote))
        _s, _e, verdict = R.remap(R.html_to_text(self.ORIGINAL), new_text,
                                  pos, pos + len(quote))
        self.assertEqual(verdict, R.DELETED)


if __name__ == '__main__':
    unittest.main(verbosity=2)
