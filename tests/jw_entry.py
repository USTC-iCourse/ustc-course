"""Helpers for parsing USTC EAMS (jw.ustc.edu.cn) entry pages."""
import re
from urllib.parse import urlparse

# New EAMS entry pages return 200 directly and embed the student ID in inline
# scripts, e.g. `var dataId = 123456;` and `var studentId = 123456;`.
STUDENT_ID_RE = re.compile(r'\bvar\s+(?:dataId|studentId)\s*=\s*["\']?(\d+)["\']?\s*;')


def extract_student_id(html):
    match = STUDENT_ID_RE.search(html or '')
    return match.group(1) if match else None


def extract_student_id_from_url(url):
    path = urlparse(url).path.rstrip('/')
    segment = path.rsplit('/', 1)[-1]
    return segment if segment.isnumeric() else None


def extract_student_id_from_response(response):
    student_id = extract_student_id(response.text)
    if student_id:
        return student_id

    # Legacy EAMS entry pages redirect to .../info/<student_id> or
    # .../course-select/turns/<student_id>; keep supporting that shape.
    for resp in [response] + list(reversed(response.history)):
        student_id = extract_student_id_from_url(resp.url)
        if student_id:
            return student_id
    return None
