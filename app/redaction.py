'''Partial redaction of review text -- the "black marker" an admin draws over a
few offending characters instead of blocking the whole review.

The design has one central decision: **a redaction is stored as the selected
string, not as a character offset.**  Matching by text is immune to every edit
that does not touch the string itself -- the author can prepend a paragraph,
fix a typo, or bold a character (``史<strong>中</strong>史``) and the mask still
lands in the right place, because there is no position to invalidate.

An offset is still kept (``anchor_pos``), but only as a snapshot used for two
narrow jobs:

* picking *which* occurrence to cover when the redaction is scoped to one, and
* diagnosing what happened when the quote disappears after an edit.

That second job is what the diff in ``remap`` is for, and it is the reason a
plain "is the string still there?" check is not enough.  When the quote is
gone, the two cases look identical from the new text alone:

* the author deleted the offending words  -> nothing left to hide
* the author obfuscated them (史中史 -> 史*中*史) -> an evasion attempt

Diffing the old text against the new one separates them: a span whose
characters were *all* deleted is the first case; a span that survived in pieces
with something spliced into it is the second.  Both mail the admins either way
-- this module only labels what happened, it never hides anything by itself.

Offsets live in **plain-text** coordinates: the concatenation of the text nodes
in document order, which is what ``html_to_text`` produces here and what a
``TreeWalker(SHOW_TEXT)`` produces on the admin redaction page.  Diffing the
HTML source instead would drown in noise the moment CKEditor rewrote a tag.

**Masking happens on the server.**  ``redact_html`` rewrites the review's HTML
before it leaves the process, so the covered words are never in a page, a feed,
an API response, the edit form, the search index or an AI-summary prompt.  The
original text stays in ``reviews.content`` and is shown only on the admin-only
redaction page.  Every reader-facing path goes through ``Review.public_content``
(or ``active_redactions_by_review`` for the raw-SQL search indexer).
'''

import difflib
import html
import logging
from collections import namedtuple

import lxml.html

logger = logging.getLogger(__name__)

# A selection longer than this is almost certainly the admin meaning to block
# the whole review rather than mask a word, and the column is sized to match.
MAX_QUOTE_LENGTH = 200

# Subtrees whose text a browser would not show.  ``sanitize()`` already strips
# both, so this only matters for content stored before that was tightened -- but
# the admin page's selection walk skips the same two tags, and the two sides
# have to agree exactly.
_SKIPPED_TAGS = ('script', 'style')

# Verdicts returned by ``remap``.
INTACT = 'intact'        # every character survived, nothing spliced in
DELETED = 'deleted'      # the whole span is gone from the new text
TAMPERED = 'tampered'    # part of it survived, or something was inserted inside


# The reason an admin has to pick before a redaction is saved.  A fixed list
# rather than free text so the rows stay countable, and because being made to
# name the rule is the cheapest guard against masking a criticism one dislikes.
REASONS = (
    ('abuse', '人身攻击'),
    ('profanity', '侮辱性用语'),
    ('privacy', '隐私信息'),
    ('other', '其他'),
)

REASON_LABELS = dict(REASONS)


def html_to_text(html):
    '''Concatenate the text nodes of an HTML fragment in document order.

    Matches ``TreeWalker(NodeFilter.SHOW_TEXT)`` in the browser: no separators
    are inserted between nodes, entities are decoded, and comments contribute
    nothing.  Both sides must agree character for character or the offsets
    stored here would not address the same text the JS walks.
    '''
    if not html:
        return ''
    # create_parent so a multi-element fragment ("<p>a</p><p>b</p>") parses
    # without lxml picking the first element as the root and dropping the rest.
    fragment = lxml.html.fragment_fromstring(html, create_parent='div')
    for tag in _SKIPPED_TAGS:
        for element in fragment.iter(tag):
            element.drop_tree()
    return fragment.text_content()


def find_occurrences(text, quote):
    '''Every start offset of ``quote`` in ``text``, left to right.'''
    if not quote or not text:
        return []
    found = []
    start = text.find(quote)
    while start >= 0:
        found.append(start)
        # Overlapping matches are intentional: masking "aa" in "aaa" should
        # cover all three characters, not leave a bare one behind.
        start = text.find(quote, start + 1)
    return found


def nearest_occurrence(text, quote, anchor_pos):
    '''The occurrence of ``quote`` closest to ``anchor_pos``, or None.

    Used for a redaction scoped to a single occurrence.  "Closest" rather than
    "exactly at" because the anchor is only refreshed when the review is
    edited through the normal path, and an approximate anchor still picks the
    right one of two occurrences a paragraph apart.
    '''
    found = find_occurrences(text, quote)
    if not found:
        return None
    if anchor_pos is None:
        return found[0]
    return min(found, key=lambda start: abs(start - anchor_pos))


def remap(old_text, new_text, start, end):
    '''Follow the span ``[start, end)`` of ``old_text`` into ``new_text``.

    Returns ``(new_start, new_end, verdict)``.  ``new_start``/``new_end`` are
    None when nothing of the span survived; ``verdict`` is one of ``INTACT``,
    ``DELETED`` or ``TAMPERED``.

    Text inserted *between* two surviving pieces of the span needs no special
    handling to be covered: the bounds come from the first and last surviving
    pieces, so anything spliced in between falls inside them automatically.
    '''
    if start is None or end is None or end <= start:
        return None, None, DELETED

    # difflib rather than a third-party diff: the production runtime is a
    # root-owned, lock-verified environment, and this needs nothing a standard
    # library SequenceMatcher cannot do.  autojunk would discard common
    # characters in long reviews and misalign the spans, so it is off.
    matcher = difflib.SequenceMatcher(None, old_text, new_text, autojunk=False)

    new_start = None
    new_end = None
    kept = 0
    inserted_inside = 0

    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == 'equal':
            overlap_start = max(i1, start)
            overlap_end = min(i2, end)
            if overlap_start < overlap_end:
                if new_start is None:
                    new_start = j1 + (overlap_start - i1)
                new_end = j1 + (overlap_end - i1)
                kept += overlap_end - overlap_start
            continue
        # 'insert', 'delete' or 'replace'.  Text that appears in the new
        # version strictly inside the span is splicing; an insertion flush
        # against either boundary is the author writing next to the span.
        if j2 > j1:
            if op == 'insert':
                inside = start < i1 < end
            else:  # replace: the old characters [i1, i2) were swapped out
                inside = i1 < end and i2 > start and not (i1 <= start and i2 >= end)
            if inside:
                inserted_inside += j2 - j1

    if kept == 0:
        return None, None, DELETED
    if kept == end - start and inserted_inside == 0:
        return new_start, new_end, INTACT
    return new_start, new_end, TAMPERED


def normalize_quote(quote):
    '''Trim a selection down to what should actually be masked.

    Dragging a mouse across a few characters routinely picks up a leading or
    trailing space; masking those would black out more than the admin saw in
    the confirmation dialog.  Returns None if nothing is left.
    '''
    if not quote:
        return None
    quote = quote.strip()
    if not quote or len(quote) > MAX_QUOTE_LENGTH:
        return None
    return quote


# --------------------------------------------------------------------------
# Server-side masking
# --------------------------------------------------------------------------

MASK_CHAR = '\u2588'  # █
MASK_CLASS = 'review-redacted'
MASK_TITLE = '本点评存在违反社区规范的内容，予以部分屏蔽'

#: The fields ``redact_html`` reads from a redaction.  ``ReviewRedaction`` rows
#: have them too; this is for callers (the search indexer) that read raw SQL.
Redaction = namedtuple('Redaction', 'quote scope anchor_pos')


def _text_slots(element):
    """Every text slot of ``element`` in document order, as (owner, attr).

    ``attr`` is ``'text'`` (the text before an element's first child) or
    ``'tail'`` (the text after an element, before its next sibling).  The
    concatenation of the slots is exactly ``html_to_text``: comments and
    script/style contribute their tail but not their contents.
    """
    if isinstance(element.tag, str) and element.tag not in _SKIPPED_TAGS:
        yield element, 'text'
        for child in element:
            for slot in _text_slots(child):
                yield slot
            yield child, 'tail'


def covered_positions(text, redactions):
    """The set of plain-text offsets ``redactions`` cover in ``text``."""
    covered = set()
    for row in redactions or ():
        quote = getattr(row, 'quote', None)
        if not quote:
            continue
        if (getattr(row, 'scope', None) or 'all') == 'once':
            start = nearest_occurrence(text, quote, getattr(row, 'anchor_pos', None))
            starts = [] if start is None else [start]
        else:
            starts = find_occurrences(text, quote)
        for start in starts:
            covered.update(range(start, start + len(quote)))
    return covered


def _runs(value, offset, covered):
    """Split ``value`` (starting at plain-text ``offset``) into (masked, str) runs."""
    runs = []
    for index, char in enumerate(value):
        masked = (offset + index) in covered
        if runs and runs[-1][0] == masked:
            runs[-1][1].append(char)
        else:
            runs.append((masked, [char]))
    return [(masked, ''.join(chars)) for masked, chars in runs]


def _mask_span(length):
    span = lxml.html.Element('span')
    span.set('class', MASK_CLASS)
    span.set('title', MASK_TITLE)
    span.text = MASK_CHAR * length
    return span


def redact_html(content, redactions, wrap=True):
    """Return ``content`` with every redacted quote replaced by block characters.

    The covered characters are *removed* from the markup, not hidden with CSS:
    what leaves the server is ``█`` and nothing else.  Matching is on the plain
    text, so a quote the author split across tags (``史<b>中</b>史``) is still
    found and covered piece by piece.

    ``wrap`` puts each covered run in ``<span class="review-redacted">`` for
    display; the edit form passes ``False`` so the editor receives bare block
    characters rather than markup the author would have to work around.

    Attribute values (a link's href, an image's alt) are scrubbed as well.

    A review with no redaction that matches anything is returned unchanged,
    byte for byte -- the HTML is only re-serialised when something is masked.
    """
    if not content or not redactions:
        return content
    text = html_to_text(content)
    covered = covered_positions(text, redactions)
    quotes = [row.quote for row in redactions if getattr(row, 'quote', None)]
    if not covered and not any(quote in content for quote in quotes):
        return content

    root = lxml.html.fragment_fromstring(content, create_parent='div')
    slots = []
    offset = 0
    for owner, attr in _text_slots(root):
        value = getattr(owner, attr) or ''
        slots.append((owner, attr, value, offset))
        offset += len(value)
    # The serialised walk must address the same characters html_to_text saw;
    # if it ever does not, refuse to guess and mask the whole review instead
    # of risking a misplaced mask that leaves the quote readable.
    if offset != len(text):
        logger.error('redaction text walk disagrees with html_to_text; masking all')
        return _mask_span(len(text)).text if not wrap else \
            lxml.html.tostring(_mask_span(len(text)), encoding='unicode')

    for owner, attr, value, start in slots:
        if not value or not any((start + i) in covered for i in range(len(value))):
            continue
        runs = _runs(value, start, covered)
        if not wrap:
            setattr(owner, attr, ''.join(
                MASK_CHAR * len(chunk) if masked else chunk for masked, chunk in runs))
            continue
        if attr == 'text':
            parent, index = owner, 0
        else:
            parent = owner.getparent()
            index = parent.index(owner) + 1
        first_masked, first_chunk = runs[0]
        setattr(owner, attr, None if first_masked else first_chunk)
        if not first_masked:
            runs = runs[1:]
        previous = None
        for masked, chunk in runs:
            if masked:
                previous = _mask_span(len(chunk))
                parent.insert(index, previous)
                index += 1
            else:
                previous.tail = chunk

    # Attribute values are not text nodes, so the walk above never sees them,
    # but a link's href or an image's alt can carry the same words.  Scrub every
    # occurrence there regardless of scope -- there is no reader-visible
    # position to choose between.
    def scrub(value):
        for quote in quotes:
            value = value.replace(quote, MASK_CHAR * len(quote))
        return value

    for element in root.iter():
        if not isinstance(element.tag, str) or element.tag in _SKIPPED_TAGS:
            # Comments and script/style bodies are not reader text either, but
            # they are still serialised -- scrub them the same way.
            if element.text:
                element.text = scrub(element.text)
            if not isinstance(element.tag, str):
                continue
        for name, value in element.attrib.items():
            scrubbed = scrub(value)
            if scrubbed != value:
                element.set(name, scrubbed)

    out = html.escape(root.text, quote=False) if root.text else ''
    for child in root:
        out += lxml.html.tostring(child, encoding='unicode', with_tail=True)
    return out


_REQUEST_KEY = 'icourse.active_review_redactions'


def _request_map():
    """Active redactions keyed by review id, loaded once per request.

    Cached on the request rather than on ``g``: ``g`` belongs to the app
    context, which a long-lived context (a script, a test) shares across many
    requests, and a stale map there would keep serving words an admin has
    just covered.
    """
    from flask import request
    mapping = request.environ.get(_REQUEST_KEY)
    if mapping is None:
        mapping = load_active_redactions()
        request.environ[_REQUEST_KEY] = mapping
    return mapping


def load_active_redactions():
    """Every active redaction on the site, keyed by review id.

    One query per request rather than one per rendered review: a list page can
    show fifty reviews, nearly all with nothing to mask.  Partial redaction is a
    case-by-case answer to individual complaints, so the active set stays small
    enough to fetch whole.
    """
    from app.models import ReviewRedaction
    mapping = {}
    for row in ReviewRedaction.query.filter_by(status='active').all():
        mapping.setdefault(row.review_id, []).append(row)
    return mapping


def active_redactions(review):
    """The active redactions of one review, for whatever context is rendering it.

    There is deliberately no fallback to "no redactions" on a database error:
    a page that cannot tell what to mask fails rather than publishing it.
    """
    if review is None or getattr(review, 'id', None) is None:
        return []
    from flask import has_request_context
    if has_request_context():
        return _request_map().get(review.id, [])
    # Background work (the AI summary thread) has no request to cache on.
    return [row for row in review.redactions if row.status == 'active']


def forget_cached_redactions():
    """Drop this request's cached map after a redaction is created or revoked."""
    from flask import has_request_context, request
    if has_request_context():
        request.environ.pop(_REQUEST_KEY, None)


def active_redactions_by_review(db):
    """The same map as ``load_active_redactions``, via raw SQL, for the indexer."""
    import sqlalchemy as sa
    rows = db.session.execute(sa.text(
        "SELECT review_id, quote, scope, anchor_pos FROM review_redactions "
        "WHERE status = 'active'")).fetchall()
    mapping = {}
    for review_id, quote, scope, anchor_pos in rows:
        mapping.setdefault(review_id, []).append(Redaction(quote, scope, anchor_pos))
    return mapping
