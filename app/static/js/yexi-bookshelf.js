(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.YexiBookshelf = factory();
  }
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var SITE_BASE = 'https://twinjades.github.io/USTC_Study_Materials_Navigation/';
  var INDEX_URL = SITE_BASE + 'data/agent/course-counts.json';
  var CACHE_KEY = 'icourse:yexi-bookshelf-counts:v2';
  var CACHE_TTL_MS = 6 * 60 * 60 * 1000;
  var STALE_FALLBACK_MS = 7 * 24 * 60 * 60 * 1000;
  var FETCH_TIMEOUT_MS = 8000;

  /**
   * Extract deduplicated, trimmed course code -> positive integer count map
   * from course-counts.json ({ schema_version: 1, counts: { code: n } }).
   */
  function extractCourseCounts(payload) {
    var result = Object.create(null);
    if (
      !payload ||
      !payload.counts ||
      typeof payload.counts !== 'object' ||
      Array.isArray(payload.counts)
    ) {
      return result;
    }
    var seen = Object.create(null);
    var keys = Object.keys(payload.counts);
    for (var i = 0; i < keys.length; i++) {
      var rawCode = keys[i];
      if (rawCode === '__proto__' || rawCode === 'constructor' || rawCode === 'prototype') {
        continue;
      }
      var trimmed = rawCode.trim();
      if (!trimmed) {
        continue;
      }
      var count = payload.counts[rawCode];
      if (
        typeof count !== 'number' ||
        !isFinite(count) ||
        count <= 0 ||
        Math.floor(count) !== count
      ) {
        continue;
      }
      var upper = trimmed.toUpperCase();
      if (!seen[upper]) {
        seen[upper] = true;
        result[trimmed] = count;
      }
    }
    return result;
  }

  /**
   * Build an uppercase-keyed lookup map preserving each canonical course code.
   * Accepts either an array of course codes or a counts map object.
   */
  function buildCodeMap(codesOrCounts) {
    var map = new Map();
    var codes = Array.isArray(codesOrCounts)
      ? codesOrCounts
      : codesOrCounts && typeof codesOrCounts === 'object'
        ? Object.keys(codesOrCounts)
        : [];
    for (var i = 0; i < codes.length; i++) {
      if (typeof codes[i] !== 'string') {
        continue;
      }
      var trimmed = codes[i].trim();
      if (!trimmed) {
        continue;
      }
      var upper = trimmed.toUpperCase();
      if (!map.has(upper)) {
        map.set(upper, trimmed);
      }
    }
    return map;
  }

  /**
   * Match a course's short code or courseries (e.g. 00104601, STAT200202,
   * CS1001A.01, PHYS1008B+01) against the canonical resource code map.
   *
   * The canonical code is the longest map entry that is a prefix of the
   * candidate, where what follows it is only a class suffix: optional
   * separator (".", "+", "-") plus digits.  A letter or any other character
   * after the prefix means the prefix belongs to a different course
   * (CS1001A.01 must not resolve to a course whose code is CS1001), and
   * taking the longest match keeps STAT200202 from falling back to a
   * shorter code like STAT200 when STAT2002 is the real one.
   */
  function resolveCourseCode(codeMap, rawCode, rawSeries) {
    if (!codeMap || typeof codeMap.get !== 'function') {
      return null;
    }

    var candidates = [];
    if (typeof rawCode === 'string' && rawCode.trim()) {
      candidates.push(rawCode.trim());
    }
    if (typeof rawSeries === 'string' && rawSeries.trim()) {
      candidates.push(rawSeries.trim());
    }

    for (var i = 0; i < candidates.length; i++) {
      var s = candidates[i].toUpperCase();
      for (var n = s.length; n > 1; n--) {
        if (!codeMap.get(s.slice(0, n))) {
          continue;
        }
        if (/^[.+-]?[0-9]*$/.test(s.slice(n))) {
          return codeMap.get(s.slice(0, n));
        }
      }
    }
    return null;
  }

  function buildCourseUrl(code) {
    return SITE_BASE + 'course.html?code=' + encodeURIComponent(code);
  }

  function clearElement(el) {
    while (el.firstChild) {
      el.removeChild(el.firstChild);
    }
  }

  function revealMaterialsRow(slotEl) {
    var row =
      typeof slotEl.closest === 'function' ? slotEl.closest('[data-course-materials]') : null;
    if (row && row.style) {
      row.style.display = '';
    }
  }

  /**
   * Populate and reveal a course slot element using safe DOM APIs.
   */
  function renderSlot(slotEl, matchedCode, doc, resourceCount) {
    if (!slotEl || !matchedCode || !doc) {
      return false;
    }
    var kind = slotEl.getAttribute('data-yexi-course-slot');
    var href = buildCourseUrl(matchedCode);

    if (kind === 'detail') {
      // The slot sits inside the course page's shared "课程资料" row, next to
      // the native review-materials panel trigger; the row carries the label.
      clearElement(slotEl);
      var link = doc.createElement('a');
      link.setAttribute('href', href);
      link.setAttribute('target', '_blank');
      link.setAttribute('rel', 'noopener noreferrer');

      var bookIcon = doc.createElement('span');
      bookIcon.setAttribute('class', 'glyphicon glyphicon-book');
      bookIcon.setAttribute('aria-hidden', 'true');
      link.appendChild(bookIcon);

      var textLabel =
        typeof resourceCount === 'number' && resourceCount > 0
          ? ' 也西书架(' + resourceCount + ') '
          : ' 也西书架 ';
      link.appendChild(doc.createTextNode(textLabel));

      var extIcon = doc.createElement('span');
      extIcon.setAttribute('class', 'glyphicon glyphicon-new-window');
      extIcon.setAttribute('aria-hidden', 'true');
      link.appendChild(extIcon);

      slotEl.appendChild(link);
      slotEl.style.display = '';
      revealMaterialsRow(slotEl);
      return true;
    }

    if (kind === 'list') {
      clearElement(slotEl);
      var badge = doc.createElement('a');
      badge.setAttribute('class', 'label label-primary');
      badge.setAttribute('href', href);
      badge.setAttribute('target', '_blank');
      badge.setAttribute('rel', 'noopener noreferrer');
      badge.setAttribute('title', '在也西书架查看该课程学习资料');
      badge.setAttribute('style', 'text-decoration:none');
      badge.textContent = '课程资料';

      slotEl.appendChild(badge);
      slotEl.style.display = '';
      return true;
    }

    return false;
  }

  function collectMatchedSlots(doc, codeMap, counts) {
    if (!doc || typeof doc.querySelectorAll !== 'function') {
      return [];
    }
    var slots = doc.querySelectorAll('[data-yexi-course-slot]');
    var matched = [];
    for (var i = 0; i < slots.length; i++) {
      var slot = slots[i];
      var code = resolveCourseCode(
        codeMap,
        slot.getAttribute('data-course-code'),
        slot.getAttribute('data-course-series')
      );
      if (!code) {
        continue;
      }
      var count =
        counts && Object.prototype.hasOwnProperty.call(counts, code)
          ? counts[code]
          : null;
      if (renderSlot(slot, code, doc, count)) {
        matched.push({ slot: slot, code: code, count: count });
      }
    }
    return matched;
  }

  function renderAllSlots(doc, codeMap, counts) {
    return collectMatchedSlots(doc, codeMap, counts).length;
  }

  function readCache(storage, now) {
    if (!storage || typeof storage.getItem !== 'function') {
      return null;
    }
    try {
      var raw = storage.getItem(CACHE_KEY);
      if (!raw) {
        return null;
      }
      var parsed = JSON.parse(raw);
      if (
        !parsed ||
        typeof parsed.fetchedAt !== 'number' ||
        !parsed.counts ||
        typeof parsed.counts !== 'object' ||
        Array.isArray(parsed.counts)
      ) {
        return null;
      }
      var age = now - parsed.fetchedAt;
      if (age < 0 || age > STALE_FALLBACK_MS) {
        return null;
      }
      return {
        counts: extractCourseCounts({ counts: parsed.counts }),
        isFresh: age < CACHE_TTL_MS,
      };
    } catch (e) {
      return null;
    }
  }

  function writeCache(storage, counts, now) {
    if (!storage || typeof storage.setItem !== 'function') {
      return;
    }
    try {
      storage.setItem(CACHE_KEY, JSON.stringify({ fetchedAt: now, counts: counts }));
    } catch (e) {
      // Ignore quota / privacy-mode storage errors.
    }
  }

  function fetchJsonWithTimeout(fetchFn, url, timeoutMs) {
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = null;
    var options = {
      method: 'GET',
      mode: 'cors',
      credentials: 'omit',
    };
    if (controller) {
      options.signal = controller.signal;
      timer = setTimeout(function () {
        controller.abort();
      }, timeoutMs);
    }
    return Promise.resolve()
      .then(function () {
        return fetchFn(url, options);
      })
      .then(function (res) {
        if (!res || !res.ok) {
          throw new Error('Failed to load Yexi Bookshelf JSON');
        }
        return res.json();
      })
      .finally(function () {
        if (timer !== null) {
          clearTimeout(timer);
        }
      });
  }

  function resolveRuntimeOptions(options) {
    var opts = options || {};
    return {
      now: typeof opts.now === 'function' ? opts.now() : Date.now(),
      storage:
        'storage' in opts
          ? opts.storage
          : typeof window !== 'undefined'
            ? window.localStorage
            : null,
      fetchFn:
        'fetch' in opts
          ? opts.fetch
          : typeof fetch === 'function'
            ? fetch
            : null,
      indexUrl: opts.indexUrl || INDEX_URL,
      timeoutMs: typeof opts.timeoutMs === 'number' ? opts.timeoutMs : FETCH_TIMEOUT_MS,
    };
  }

  /**
   * Load course resource counts from localStorage cache or network, with stale-cache fallback.
   */
  function loadCourseCounts(options) {
    var rt = resolveRuntimeOptions(options);
    var cached = readCache(rt.storage, rt.now);
    if (cached && cached.isFresh) {
      return Promise.resolve(cached.counts);
    }

    if (typeof rt.fetchFn !== 'function') {
      return Promise.resolve(cached ? cached.counts : Object.create(null));
    }

    return fetchJsonWithTimeout(rt.fetchFn, rt.indexUrl, rt.timeoutMs)
      .then(function (payload) {
        var counts = extractCourseCounts(payload);
        if (Object.keys(counts).length > 0) {
          writeCache(rt.storage, counts, rt.now);
          return counts;
        }
        return cached ? cached.counts : counts;
      })
      .catch(function () {
        return cached ? cached.counts : Object.create(null);
      });
  }

  function initYexiBookshelf(doc, options) {
    var targetDoc = doc || (typeof document !== 'undefined' ? document : null);
    if (!targetDoc || typeof targetDoc.querySelectorAll !== 'function') {
      return Promise.resolve(0);
    }
    var slots = targetDoc.querySelectorAll('[data-yexi-course-slot]');
    if (!slots || slots.length === 0) {
      return Promise.resolve(0);
    }
    return loadCourseCounts(options)
      .then(function (counts) {
        if (!counts || Object.keys(counts).length === 0) {
          return 0;
        }
        return renderAllSlots(targetDoc, buildCodeMap(counts), counts);
      })
      .catch(function () {
        return 0;
      });
  }

  if (typeof window !== 'undefined' && typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        initYexiBookshelf(document);
      });
    } else {
      initYexiBookshelf(document);
    }
  }

  return {
    SITE_BASE: SITE_BASE,
    INDEX_URL: INDEX_URL,
    CACHE_KEY: CACHE_KEY,
    CACHE_TTL_MS: CACHE_TTL_MS,
    STALE_FALLBACK_MS: STALE_FALLBACK_MS,
    extractCourseCounts: extractCourseCounts,
    buildCodeMap: buildCodeMap,
    resolveCourseCode: resolveCourseCode,
    buildCourseUrl: buildCourseUrl,
    renderSlot: renderSlot,
    renderAllSlots: renderAllSlots,
    loadCourseCounts: loadCourseCounts,
    initYexiBookshelf: initYexiBookshelf,
  };
});
