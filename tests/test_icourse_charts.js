// Unit tests for app/static/js/icourse-charts.js (spec -> ECharts option).
//
//     node --test tests/test_icourse_charts.js

'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const IcourseCharts = require(path.join(__dirname, '..', 'app', 'static', 'js', 'icourse-charts.js'));

function twoAxisSpec(extra) {
  return Object.assign({
    filename: 'course-1-review-stats',
    categories: ['2024秋', '2025春'],
    yAxes: [{ title: '平均分' }, { title: '点评数量' }],
    series: [
      { name: '平均分', type: 'spline', yAxis: 0, color: '#123456', data: [8.1, 7.9] },
      { name: '点评数量', type: 'column', yAxis: 1, data: [12, 30] },
    ],
  }, extra);
}

function axisParams(option, index) {
  return option.series.map((series, seriesIndex) => ({
    seriesIndex,
    name: option.xAxis.data[index],
    value: series.data[index],
  }));
}

test('series types map to ECharts bar and (smoothed) line', () => {
  const option = IcourseCharts.buildOption(twoAxisSpec());
  assert.deepEqual(option.series.map((s) => [s.type, s.smooth]), [['line', true], ['bar', false]]);
  // lines stay on top of bars
  assert.ok(option.series[0].z > option.series[1].z);
});

test('two value axes: left and right, each series on its own', () => {
  const option = IcourseCharts.buildOption(twoAxisSpec());
  assert.deepEqual(option.yAxis.map((a) => [a.name, a.position, a.min]), [
    ['平均分', 'left', 0],
    ['点评数量', 'right', 0],
  ]);
  assert.deepEqual(option.series.map((s) => s.yAxisIndex), [0, 1]);
  assert.deepEqual(option.xAxis.data, ['2024秋', '2025春']);
});

test('a single axis ignores yAxis indexes', () => {
  const option = IcourseCharts.buildOption({
    categories: ['1'],
    yAxes: [{ title: 'n' }],
    series: [{ name: 'a', type: 'column', yAxis: 1, data: [1] }],
  });
  assert.equal(option.yAxis.length, 1);
  assert.equal(option.series[0].yAxisIndex, 0);
});

test('explicit colours win, others come from the palette', () => {
  const option = IcourseCharts.buildOption(twoAxisSpec());
  assert.equal(option.series[0].itemStyle.color, '#123456');
  // the second entry of the default (former Highcharts) palette
  assert.equal(option.series[1].itemStyle.color, '#434348');
  assert.deepEqual(option.color, ['#123456', '#434348']);
});

test('save-as-image uses the filename', () => {
  const option = IcourseCharts.buildOption(twoAxisSpec());
  assert.equal(option.toolbox.feature.saveAsImage.name, 'course-1-review-stats');
});

test('default tooltip lists every series at the hovered category', () => {
  const option = IcourseCharts.buildOption(twoAxisSpec());
  const html = option.tooltip.formatter(axisParams(option, 1));
  assert.match(html, /^2025春<br>/);
  assert.match(html, /平均分: <strong>7.9<\/strong>/);
  assert.match(html, /点评数量: <strong>30<\/strong>/);
});

test('custom tooltip receives points in series order', () => {
  let received;
  const option = IcourseCharts.buildOption(twoAxisSpec({
    tooltip(points) { received = points; return 'ok'; },
  }));
  assert.equal(option.tooltip.formatter(axisParams(option, 0)), 'ok');
  assert.deepEqual(received.map((p) => [p.x, p.y, p.name, p.color]), [
    ['2024秋', 8.1, '平均分', '#123456'],
    ['2024秋', 12, '点评数量', '#434348'],
  ]);
  assert.match(received[0].marker, /background-color:#123456/);
});

test('category and series names are escaped before reaching tooltip HTML', () => {
  const option = IcourseCharts.buildOption({
    categories: ['<img src=x onerror=alert(1)>'],
    series: [{ name: '"><b>', type: 'column', data: [1] }],
  });
  const html = option.tooltip.formatter(axisParams(option, 0));
  assert.ok(!html.includes('<img'), html);
  assert.ok(!html.includes('"><b>'), html);
  assert.ok(html.includes('&lt;img src=x onerror=alert(1)&gt;'));
});
