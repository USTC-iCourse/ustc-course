"""Course sidebar links also determine which pages the materials panel fetches.

    PYTHONPATH=. python3 tests/test_related_courses.py
"""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import sqlalchemy as sa
from lxml import html
from sqlalchemy.dialects.mysql import LONGTEXT, MEDIUMTEXT
from sqlalchemy.ext.compiler import compiles

# Flask-SQLAlchemy creates the engine on import. Never use the configured DB.
import config.default as config

config.SQLALCHEMY_DATABASE_URI = 'sqlite://'
config.SQLALCHEMY_ENGINE_OPTIONS = {}

from app import app, db  # noqa: E402
from app.models import Course, CourseRate, CourseTerm, Dept, Review, Teacher  # noqa: E402
import import_courses_catalog as catalog  # noqa: E402


@compiles(LONGTEXT, 'sqlite')
@compiles(MEDIUMTEXT, 'sqlite')
def _mysql_text_on_sqlite(type_, compiler, **kw):
    return 'TEXT'


def _mysql_if_on_sqlite(connection, record):
    # Course.QUERY_ORDER uses IF, missing from older SQLite releases.
    connection.create_function('IF', 3, lambda cond, yes, no: yes if cond else no)


def add_course(cid, name, code, series, *, dept=1, score=0, kcid=None, compact=False):
    course = Course(id=cid, name=name, dept_id=dept)
    course.teachers = [Teacher(id=cid, name=f'教师{cid}', dept_id=dept)]
    db.session.add(course)
    db.session.add(CourseRate(id=cid, review_count=int(bool(score)),
                              _rate_total=score, _rate_average=score))
    db.session.add(CourseTerm(course_id=cid, code=code, courseries=series, term='20261',
                              kcid=kcid, class_numbers=series if compact else None))


class RelatedCoursesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = app.app_context()
        cls.ctx.push()
        sa.event.listen(db.engine, 'connect', _mysql_if_on_sqlite)
        db.create_all()
        db.session.add_all([Dept(id=1, name='信智部', code='01'), Dept(id=2, name='化学院', code='02')])
        add_course(1, '量子物理', 'PHYS1010', 'PHYS101001', kcid=501)
        add_course(2, '量子物理', 'PHYS1010', 'PHYS101002', score=8)
        add_course(3, '量子物理', '003158', '00315801', dept=2, score=10)
        add_course(4, '量子物理', ' phys1010 ', 'PHYS1010.04', dept=2, score=9)
        add_course(5, '量子物理', 'PHYS1010A', 'PHYS1010A01', kcid=501)
        add_course(6, '另一门课', 'PHYS1010', 'PHYS101006')
        # Matching only a former code must not join two different current courses.
        db.session.add(CourseTerm(course_id=3, term='20251', code='PHYS1010'))
        db.session.add(CourseTerm(course_id=2, term='20251', code='PHYS1010'))
        db.session.add(Review(course_id=2, rate=8, term='20251'))
        db.session.commit()

    @classmethod
    def tearDownClass(cls):
        sa.event.remove(db.engine, 'connect', _mysql_if_on_sqlite)
        db.session.remove()
        cls.ctx.pop()

    def tearDown(self):
        db.session.remove()

    def other_ids(self, cid):
        course = db.session.get(Course, cid)
        return [c.id for c in course.related_courses if c.id != cid]

    def test_sidebar_keeps_other_sections_in_rating_order(self):
        response = app.test_client().get('/course/1/')
        self.assertEqual(response.status_code, 200)
        # Same list as course-materials.js, excluding the separate teacher panel.
        links = html.fromstring(response.data.decode()).xpath(
            '//h4[contains(., "其他老师")]/..//a[starts-with(@href, "/course/")]/@href')
        self.assertEqual(links, ['/course/4/', '/course/2/'])
        self.assertEqual(self.other_ids(3), [])

    def test_legacy_identifiers_are_not_blindly_truncated(self):
        add_course(10, '毕业论文', None, '025S15')
        add_course(11, '毕业论文', None, '025S16', compact=True)
        add_course(12, '毕业论文', '025S15', '025S15.02')
        add_course(13, '毕业论文', None, '025S1501', compact=True)
        add_course(14, '毕业论文', None, '025S1502')
        self.assertCountEqual(self.other_ids(10), [12, 13])
        self.assertEqual(self.other_ids(11), [])
        # The same shape without evidence of a section may be a bare code.
        self.assertEqual(self.other_ids(14), [])

    def test_compact_and_dotted_sections_with_missing_codes(self):
        add_course(20, '数值分析', None, '00104601', compact=True)
        add_course(21, '数值分析', '001046', '00104602')
        add_course(22, '数值分析', '', '001046.03')
        add_course(23, '数值分析', None, '00104701', compact=True)
        add_course(24, '数值分析', None, '')
        add_course(25, '数值分析', ' ', ' ')
        db.session.add(Course(id=26, name='数值分析'))
        db.session.add(CourseRate(id=26))
        for cid in (20, 21, 22):
            self.assertCountEqual(self.other_ids(cid), {20, 21, 22} - {cid})
        self.assertEqual(self.other_ids(24), [])
        self.assertEqual(self.other_ids(26), [])

    def test_catalogue_identity_takes_precedence_over_section_prefix(self):
        add_course(30, '基础体育', 'PE00001', 'PE0000101', kcid=601)
        add_course(31, '基础体育', None, '103A0102', kcid=601, compact=True)
        add_course(32, '基础体育', 'PE00002', '103A0103', kcid=602)
        add_course(33, '基础体育', None, 'PE0000104', kcid=603, compact=True)
        self.assertEqual(self.other_ids(30), [31])
        self.assertEqual(self.other_ids(31), [30])
        self.assertEqual(self.other_ids(32), [])
        self.assertEqual(self.other_ids(33), [])

    def test_public_import_persists_the_course_code(self):
        lesson = dict(code='CS4017.01', course=dict(id=701, code='CS4017e', cn='测试课', en='Test'),
                      dateTimePlaceText=None, teacherAssignmentList=[], openDepartment=dict(code='01'),
                      credits=3, courseCategory=dict(cn='专业课'), courseGradation=None,
                      classType=None, courseType=None)
        semester = dict(id=1, code='20261', nameZh='秋季', start='2026-09', end='2027-01')
        args = SimpleNamespace(lesson='lessons', semester='semesters', id=1, yes=True)
        with patch.object(catalog, 'parse_json', side_effect=[[lesson], [semester]]), patch('builtins.print'):
            catalog.load_courses(args)
        db.session.remove()
        term = CourseTerm.query.filter_by(kcid=701).one()
        self.assertEqual((term.code, term.courseries), ('CS4017e', 'CS401701'))

    def test_alphanumeric_sections_preserve_course_suffixes(self):
        add_course(40, '语言课', 'FS1001', 'FS100101')
        add_course(41, '语言课', None, 'FS10010D', compact=True)
        add_course(42, '语言课', None, 'FS1001.AB')
        add_course(43, '语言课', None, 'FS1001A.01')
        self.assertCountEqual(self.other_ids(40), [41, 42])
        self.assertEqual(self.other_ids(43), [])

    def test_sidebar_term_labels_are_batched(self):
        course = db.session.get(Course, 1)
        # Exclude the two cached global rating statistics from the count.
        Course.avg_rate_cached()
        Course.avg_rate_count_cached()
        statements = []

        def record(conn, cursor, statement, params, context, many):
            statements.append(statement)

        sa.event.listen(db.engine, 'before_cursor_execute', record)
        try:
            rows = [(c.id, c.term_ids) for c in course.related_courses if c.id != 1]
        finally:
            sa.event.remove(db.engine, 'before_cursor_execute', record)
        self.assertLessEqual(len(statements), 2)
        self.assertEqual(rows, [(4, ['20261']), (2, ['20261', '20251'])])


if __name__ == '__main__':
    unittest.main()
