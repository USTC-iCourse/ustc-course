"""The statistics pages and the course trend chart render valid chart scripts.

Renders site-stats.html (zh and en) and course-review-stats.html with sample
data, then runs every inline chart script in Node against the real
app/static/js/icourse-charts.js (with a stand-in for ECharts itself) and checks
what each chart would draw, including its tooltip text.  This is what a
Highcharts -> ECharts rewrite could silently get wrong: a Jinja loop that emits
invalid JavaScript, or data landing in the wrong series.

Needs `node` on PATH.  layout.html reads the banner and the like, so the app
runs against an empty in-memory SQLite database; the configured database is
never touched.

    PYTHONPATH=. python3 tests/test_stats_charts.py
"""

import json
import os
import subprocess
import sys
import unittest
from decimal import Decimal
from html.parser import HTMLParser
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import render_template  # noqa: E402

# Point the app at a throwaway database before it is imported.
import config.default as _config  # noqa: E402

_config.SQLALCHEMY_DATABASE_URI = 'sqlite://'
_config.SQLALCHEMY_ENGINE_OPTIONS = {}

from app import app, db  # noqa: E402

from sqlalchemy.dialects.mysql import LONGTEXT, MEDIUMTEXT  # noqa: E402
from sqlalchemy.ext.compiler import compiles  # noqa: E402


@compiles(LONGTEXT, 'sqlite')
@compiles(MEDIUMTEXT, 'sqlite')
def _mysql_text_on_sqlite(type_, compiler, **kw):
    return 'TEXT'


def setUpModule():
    global _ctx
    _ctx = app.app_context()
    _ctx.push()
    db.create_all()


def tearDownModule():
    db.session.remove()
    _ctx.pop()

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHARTS_JS = os.path.join(PROJECT_ROOT, 'app', 'static', 'js', 'icourse-charts.js')

# Runs the page's chart scripts; prints, per chart, the option ECharts would get
# and the tooltip for the first category.
NODE_HARNESS = r'''
const real = require(process.argv[1]);
const scripts = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const charts = [];
global.IcourseCharts = {
  render(id, spec) {
    const option = real.buildOption(spec);
    const params = option.series.map((s, i) => ({ seriesIndex: i, name: option.xAxis.data[0], value: s.data[0] }));
    charts.push({
      id, locale: spec.locale || 'ZH', option, tooltip: option.tooltip.formatter(params),
    });
  },
};
for (const script of scripts) {
  new Function(script)();
}
process.stdout.write(JSON.stringify(charts));
'''


class InlineScripts(HTMLParser):
    '''Collects the text of every inline <script> element.'''

    def __init__(self):
        super().__init__()
        self.scripts = []
        self._current = None

    def handle_starttag(self, tag, attrs):
        if tag == 'script' and not dict(attrs).get('src'):
            self._current = []

    def handle_data(self, data):
        if self._current is not None:
            self._current.append(data)

    def handle_endtag(self, tag):
        if tag == 'script' and self._current is not None:
            self.scripts.append(''.join(self._current))
            self._current = None


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.text = []

    def handle_data(self, data):
        self.text.append(data)


def text_of(html):
    parser = TextOnly()
    parser.feed(html)
    return ''.join(parser.text)


def run_chart_scripts(html):
    parser = InlineScripts()
    parser.feed(html)
    scripts = [s for s in parser.scripts if 'IcourseCharts.render' in s]
    result = subprocess.run(['node', '-e', NODE_HARNESS, CHARTS_JS],
                            input=json.dumps(scripts), capture_output=True, text=True, check=True)
    return {chart['id']: chart for chart in json.loads(result.stdout)}


def series(chart):
    return [(s['name'], s['type'], s['yAxisIndex'], s['data']) for s in chart['option']['series']]


SITE_STATS = dict(
    date='2026/12/04',
    site_stat={'running_days': 4000, 'user_count': 10, 'course_count': 5, 'review_count': 7,
               'registered_teacher_count': 1},
    review_rates=[SimpleNamespace(rate=2, count=1), SimpleNamespace(rate=10, count=6)],
    course_rates=[(Decimal(7), 3), (Decimal(10), 1)],
    course_review_count_dist=[(1, 4), (2, 2), (5, 1)],
    user_review_count_dist=[(1, 6), (3, 1)],
    review_dates=[SimpleNamespace(publish_year=2026, publish_month=9, review_count=4),
                  SimpleNamespace(publish_year=2026, publish_month=10, review_count=3)],
    user_reg_dates=[SimpleNamespace(reg_year=2025, reg_month=12, user_count=8),
                    SimpleNamespace(reg_year=2026, reg_month=1, user_count=2)],
)


class SiteStatsChartsTest(unittest.TestCase):
    def render(self, template):
        with app.test_request_context('/stats/'):
            html = render_template(template, title='站点统计', **SITE_STATS)
        self.assertNotIn('highcharts', html.lower())
        self.assertIn('/static/js/echarts/echarts.min.js', html)
        return run_chart_scripts(html)

    def check_common(self, charts, locale):
        self.assertEqual(sorted(charts), sorted([
            'review-rate-dist', 'course-rate-dist', 'num-reviews-per-course',
            'num-reviews-per-user', 'new-reviews-per-month', 'num-users-per-month']))
        for chart in charts.values():
            self.assertEqual(chart['locale'], locale)

        c = charts['review-rate-dist']['option']
        self.assertEqual(c['xAxis']['data'], ['2', '10'])
        self.assertEqual([s['data'] for s in c['series']], [[1, 6]])

        c = charts['course-rate-dist']['option']
        self.assertEqual(c['xAxis']['data'], ['7-8', '10'])
        self.assertEqual([s['data'] for s in c['series']], [[3, 1]])

        # "exactly N" bars and the running "at least N" line
        c = charts['num-reviews-per-course']['option']
        self.assertEqual(c['xAxis']['data'], ['1', '2', '5'])
        self.assertEqual([(s['type'], s['data']) for s in c['series']],
                         [('bar', [4, 2, 1]), ('line', [7, 3, 1])])
        c = charts['num-reviews-per-user']['option']
        self.assertEqual([(s['type'], s['data']) for s in c['series']],
                         [('bar', [6, 1]), ('line', [7, 1])])

        # monthly count on the left axis, running total on the right
        c = charts['new-reviews-per-month']['option']
        self.assertEqual(c['xAxis']['data'], ['2026-09', '2026-10'])
        self.assertEqual([(s['yAxisIndex'], s['data']) for s in c['series']], [(0, [4, 3]), (1, [4, 7])])
        self.assertEqual([a['position'] for a in c['yAxis']], ['left', 'right'])
        c = charts['num-users-per-month']['option']
        self.assertEqual(c['xAxis']['data'], ['2025-12', '2026-01'])
        self.assertEqual([(s['yAxisIndex'], s['data']) for s in c['series']], [(0, [8, 2]), (1, [8, 10])])

    def test_chinese_page(self):
        charts = self.render('site-stats.html')
        self.check_common(charts, 'ZH')
        tip = lambda chart_id: text_of(charts[chart_id]['tooltip'])  # noqa: E731
        self.assertEqual(tip('review-rate-dist'), '共有 1 个点评的评分为 2')
        self.assertEqual(tip('course-rate-dist'), '共有 3 门课程的平均分为 7-8 分')
        self.assertEqual(tip('num-reviews-per-course'), '7 门课程有至少 1 条点评4 门课程有恰好 1 条点评')
        self.assertEqual(tip('num-reviews-per-user'), '7 个用户写了至少 1 条点评6 个用户写了恰好 1 条点评')
        self.assertEqual(tip('new-reviews-per-month'), '2026-09每月新增点评数: 4总点评数: 4')

    def test_english_page(self):
        charts = self.render('en/site-stats.html')
        self.check_common(charts, 'EN')
        tip = lambda chart_id: text_of(charts[chart_id]['tooltip'])  # noqa: E731
        self.assertEqual(tip('review-rate-dist'), '1 reviews have a rating of 2')
        self.assertEqual(tip('num-reviews-per-course'),
                         '7 courses have at least 1 reviews4 courses have exactly 1 reviews')
        self.assertEqual(charts['num-users-per-month']['option']['series'][1]['name'], 'Total Number of Users')


class CourseReviewStatsChartTest(unittest.TestCase):
    def test_per_term_trend(self):
        course = SimpleNamespace(id=42, review_per_term_dist=lambda: [
            ('20241', 3, Decimal('8.25')), ('20242', 5, Decimal('7'))])
        with app.test_request_context('/course/42/'):
            html = render_template('course-review-stats.html', course=course)
        chart = run_chart_scripts(html)['course-review-stats']
        option = chart['option']
        self.assertEqual(option['xAxis']['data'], ['2024秋', '2025春'])
        self.assertEqual(series(chart), [('平均分', 'line', 0, [8.2, 7.0]),
                                         ('点评数量', 'bar', 1, [3, 5])])
        self.assertTrue(option['series'][0]['smooth'])
        self.assertEqual(option['toolbox']['feature']['saveAsImage']['name'], 'course-42-review-stats')


if __name__ == '__main__':
    unittest.main()
