/*
 * The site's charts (site statistics, a course's per-term trend), drawn with
 * Apache ECharts (Apache-2.0, vendored in /static/js/echarts/).
 *
 * Every chart here is the same shape -- categories on the x axis, one or two
 * value axes, bars and/or lines -- so pages describe a chart with a small spec
 * and this file turns it into an ECharts option:
 *
 *   IcourseCharts.render('element-id', {
 *     categories: ['2024秋', '2025春'],
 *     yAxes: [{ title: '平均分' }, { title: '点评数量' }],   // second one on the right
 *     series: [
 *       { name: '平均分', type: 'spline', yAxis: 0, data: [8.1, 7.9] },
 *       { name: '点评数量', type: 'column', yAxis: 1, data: [12, 30] }
 *     ],
 *     tooltip: function (points) { return 'html'; },  // optional, see below
 *     filename: 'course-1-review-stats',              // for "save as image"
 *     locale: 'ZH'                                    // or 'EN'
 *   });
 *
 * Series types: 'column' (bar), 'line', 'spline' (smoothed line).  A custom
 * tooltip gets one entry per series at the hovered category, in series order:
 * { x: category, y: value, color: series colour, marker: coloured dot HTML,
 * name: series name }.  Category text is HTML-escaped before it reaches it.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.IcourseCharts = factory();
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  // The colours these charts had under Highcharts, so they look as before.
  var COLORS = ['#7cb5ec', '#434348', '#90ed7d', '#f7a35c', '#8085e9'];
  var HEIGHT = 400;

  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function seriesColor(spec, index) {
    var series = spec.series[index];
    if (series.color) {
      return series.color;
    }
    var colors = spec.colors || COLORS;
    return colors[index % colors.length];
  }

  function marker(color) {
    return '<span style="display:inline-block;margin-right:4px;border-radius:5px;' +
      'width:10px;height:10px;background-color:' + escapeHtml(color) + ';"></span>';
  }

  /** ECharts axis-tooltip params -> the points a spec's tooltip receives. */
  function toPoints(spec, params) {
    return params.map(function (param) {
      var color = seriesColor(spec, param.seriesIndex);
      return {
        x: escapeHtml(param.name),
        y: param.value,
        color: color,
        marker: marker(color),
        name: escapeHtml(spec.series[param.seriesIndex].name)
      };
    });
  }

  function defaultTooltip(points) {
    var lines = points.length ? [points[0].x] : [];
    points.forEach(function (point) {
      lines.push(point.marker + point.name + ': <strong>' + point.y + '</strong>');
    });
    return lines.join('<br>');
  }

  /** Build the ECharts option for a spec.  Pure; exported for tests. */
  function buildOption(spec) {
    var yAxes = spec.yAxes && spec.yAxes.length ? spec.yAxes : [{}];
    var twoAxes = yAxes.length > 1;
    var tooltip = spec.tooltip || defaultTooltip;
    var hasBars = spec.series.some(function (series) {
      return series.type === 'column';
    });

    return {
      color: spec.series.map(function (series, index) {
        return seriesColor(spec, index);
      }),
      // room above the plot for the toolbox, and below it for the axis names
      grid: { left: 16, right: 16, top: 64, bottom: 40, containLabel: true },
      legend: { bottom: 0 },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: hasBars ? 'shadow' : 'line' },
        formatter: function (params) {
          return tooltip(toPoints(spec, [].concat(params)));
        }
      },
      toolbox: {
        right: 8,
        top: 0,
        feature: {
          dataView: { readOnly: true },
          saveAsImage: { name: spec.filename || 'chart' }
        }
      },
      xAxis: {
        type: 'category',
        data: spec.categories,
        axisTick: { alignWithLabel: true },
        axisLabel: { hideOverlap: true }
      },
      yAxis: yAxes.map(function (axis, index) {
        return {
          type: 'value',
          min: 0,
          name: axis.title || '',
          position: index === 0 ? 'left' : 'right',
          // extend the name away from the plot so a long one is not clipped
          nameTextStyle: { align: index === 0 ? 'left' : 'right' },
          // one set of grid lines; two would not line up
          splitLine: { show: index === 0 }
        };
      }),
      series: spec.series.map(function (series, index) {
        var isLine = series.type === 'line' || series.type === 'spline';
        return {
          name: series.name,
          type: isLine ? 'line' : 'bar',
          smooth: series.type === 'spline',
          yAxisIndex: twoAxes ? series.yAxis || 0 : 0,
          data: series.data,
          barMaxWidth: 48,
          // lines are drawn over bars, as Highcharts did
          z: isLine ? 3 : 2,
          itemStyle: { color: seriesColor(spec, index) }
        };
      })
    };
  }

  /** Draw a chart into the element with the given id. */
  function render(id, spec) {
    var element = document.getElementById(id);
    if (!element.style.height) {
      element.style.height = HEIGHT + 'px';
    }
    var chart = window.echarts.init(element, null, { locale: spec.locale || 'ZH' });
    chart.setOption(buildOption(spec));

    function resize() {
      chart.resize();
    }
    // Follow the element's size, not just the window's: a chart inside a
    // Bootstrap modal is drawn while the modal is hidden, at zero width, and
    // must be sized once the modal opens.  (jQuery loads after page content,
    // so the modal's shown.bs.modal event cannot be bound from here.)
    if (typeof window.ResizeObserver === 'function') {
      new window.ResizeObserver(resize).observe(element);
    } else {
      window.addEventListener('resize', resize);
    }
    return chart;
  }

  return {
    buildOption: buildOption,
    escapeHtml: escapeHtml,
    render: render
  };
});
