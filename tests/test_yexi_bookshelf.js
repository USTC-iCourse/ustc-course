'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const yexi = require('../app/static/js/yexi-bookshelf.js');

function createFakeElement(tagName) {
  const attrs = Object.create(null);
  const children = [];
  const style = {};
  let text = '';
  return {
    tagName: tagName.toUpperCase(),
    children,
    style,
    get firstChild() {
      return children[0] || null;
    },
    get textContent() {
      if (children.length === 0) {
        return text;
      }
      return text + children.map((c) => c.textContent || '').join('');
    },
    set textContent(val) {
      text = String(val);
    },
    setAttribute(name, value) {
      attrs[name] = String(value);
    },
    getAttribute(name) {
      return Object.prototype.hasOwnProperty.call(attrs, name) ? attrs[name] : null;
    },
    appendChild(node) {
      children.push(node);
      return node;
    },
    removeChild(node) {
      const idx = children.indexOf(node);
      if (idx >= 0) {
        children.splice(idx, 1);
      }
      return node;
    },
  };
}

function createFakeDocument(slots) {
  return {
    createElement(tag) {
      return createFakeElement(tag);
    },
    createTextNode(str) {
      return { nodeType: 3, textContent: String(str) };
    },
    querySelectorAll(selector) {
      assert.equal(selector, '[data-yexi-course-slot]');
      return slots;
    },
  };
}

function createSlot(kind, code, series) {
  const el = createFakeElement(kind === 'detail' ? 'div' : 'span');
  el.style.display = 'none';
  el.setAttribute('data-yexi-course-slot', kind);
  el.setAttribute('data-course-code', code || '');
  el.setAttribute('data-course-series', series || '');
  return el;
}

function createMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key) {
      return map.has(key) ? map.get(key) : null;
    },
    setItem(key, value) {
      map.set(key, String(value));
    },
    dump() {
      return Object.fromEntries(map.entries());
    },
  };
}

test('extractCourseCounts keeps positive integer counts, trims, and deduplicates', () => {
  const counts = yexi.extractCourseCounts({
    schema_version: 1,
    counts: {
      '001046': 7,
      '001046 ': 99,
      'NOPE001': 0,
      'NEG001': -3,
      'FLOAT01': 1.5,
      'STR001': '5',
      ' ': 4,
      'PHYS1008B+': 12,
    },
  });
  assert.deepEqual({ ...counts }, { '001046': 7, 'PHYS1008B+': 12 });
  assert.deepEqual({ ...yexi.extractCourseCounts(null) }, {});
  assert.deepEqual({ ...yexi.extractCourseCounts({ counts: [] }) }, {});
});

test('resolveCourseCode matches short code and courseries variants', () => {
  const codeMap = yexi.buildCodeMap(['001046', 'STAT2002', 'CS1001A', 'PHYS1008B+']);

  assert.equal(yexi.resolveCourseCode(codeMap, 'cs1001a', 'CS1001A.01'), 'CS1001A');
  assert.equal(yexi.resolveCourseCode(codeMap, '', '00104601'), '001046');
  assert.equal(yexi.resolveCourseCode(codeMap, '', 'stat200202'), 'STAT2002');
  assert.equal(yexi.resolveCourseCode(codeMap, '', 'CS1001A.03'), 'CS1001A');
  assert.equal(yexi.resolveCourseCode(codeMap, '', 'PHYS1008B+01'), 'PHYS1008B+');
  assert.equal(yexi.resolveCourseCode(codeMap, '', 'UNKNOWN01'), null);

  // The canonical code, not the courseries suffix, decides the match: the
  // longest code wins over a shorter one a digit-stripping fallback would
  // have found, and a prefix whose remainder is not a class suffix (here a
  // letter) belongs to a different course and must not match.
  const strict = yexi.buildCodeMap(['PHYS1008B', 'STAT2002', 'STAT200', 'CS1001']);
  assert.equal(yexi.resolveCourseCode(strict, '', 'PHYS1008B+01'), 'PHYS1008B');
  assert.equal(yexi.resolveCourseCode(strict, '', 'STAT200202'), 'STAT2002');
  assert.equal(yexi.resolveCourseCode(strict, '', 'CS1001A.01'), null);
});

test('buildCourseUrl encodes special characters properly', () => {
  assert.equal(
    yexi.buildCourseUrl('PHYS1008B+'),
    'https://twinjades.github.io/USTC_Study_Materials_Navigation/course.html?code=PHYS1008B%2B'
  );
  assert.equal(
    yexi.INDEX_URL,
    'https://twinjades.github.io/USTC_Study_Materials_Navigation/data/agent/course-counts.json'
  );
});

test('initYexiBookshelf exits without fetching when page has no slots', async () => {
  let fetchCalls = 0;
  const doc = createFakeDocument([]);
  const count = await yexi.initYexiBookshelf(doc, {
    storage: createMemoryStorage(),
    fetch: async () => {
      fetchCalls++;
      throw new Error('should not fetch');
    },
  });
  assert.equal(count, 0);
  assert.equal(fetchCalls, 0);
});

test('initYexiBookshelf renders detail with count and list badges from fresh cache without network', async () => {
  const now = 1_700_000_000_000;
  const storage = createMemoryStorage({
    [yexi.CACHE_KEY]: JSON.stringify({
      fetchedAt: now - 1000,
      counts: { '001046': 7, 'PHYS1008B+': 12 },
    }),
  });
  const detailHit = createSlot('detail', '', '00104601');
  const listHit = createSlot('list', '', 'PHYS1008B+01');
  const listMiss = createSlot('list', '', 'NOPE99901');
  const doc = createFakeDocument([detailHit, listHit, listMiss]);

  let fetchCalls = 0;
  const rendered = await yexi.initYexiBookshelf(doc, {
    now: () => now,
    storage,
    fetch: async () => {
      fetchCalls++;
      throw new Error('should not fetch on fresh cache');
    },
  });

  assert.equal(fetchCalls, 0);
  assert.equal(rendered, 2);

  assert.equal(detailHit.style.display, '');
  const detailLink = detailHit.children.find((c) => c.tagName === 'A');
  assert.ok(detailLink);
  assert.equal(detailLink.textContent.trim(), '也西书架(7)');
  assert.equal(
    detailLink.getAttribute('href'),
    'https://twinjades.github.io/USTC_Study_Materials_Navigation/course.html?code=001046'
  );
  assert.equal(detailLink.getAttribute('target'), '_blank');
  assert.equal(detailLink.getAttribute('rel'), 'noopener noreferrer');

  assert.equal(listHit.style.display, '');
  const listLink = listHit.children.find((c) => c.tagName === 'A');
  assert.ok(listLink);
  assert.equal(listLink.textContent, '课程资料');
  assert.equal(
    listLink.getAttribute('href'),
    'https://twinjades.github.io/USTC_Study_Materials_Navigation/course.html?code=PHYS1008B%2B'
  );

  assert.equal(listMiss.style.display, 'none');
  assert.equal(listMiss.children.length, 0);
});

test('initYexiBookshelf fetches only compact course-counts.json on cache miss', async () => {
  const now = 1_700_000_000_000;
  const storage = createMemoryStorage();
  const detailSlot = createSlot('detail', '', 'STAT200202');
  const doc = createFakeDocument([detailSlot]);

  const requestedUrls = [];
  const rendered = await yexi.initYexiBookshelf(doc, {
    now: () => now,
    storage,
    fetch: async (url, init) => {
      requestedUrls.push(url);
      assert.equal(init.credentials, 'omit');
      if (url === yexi.INDEX_URL) {
        return {
          ok: true,
          json: async () => ({
            schema_version: 1,
            counts: {
              STAT2002: 62,
            },
          }),
        };
      }
      throw new Error('unexpected url: ' + url);
    },
  });

  assert.deepEqual(requestedUrls, [yexi.INDEX_URL]);
  assert.equal(rendered, 1);
  assert.equal(detailSlot.style.display, '');
  const detailLink = detailSlot.children.find((c) => c.tagName === 'A');
  assert.equal(detailLink.textContent.trim(), '也西书架(62)');

  const cached = JSON.parse(storage.getItem(yexi.CACHE_KEY));
  assert.deepEqual(cached, { fetchedAt: now, counts: { STAT2002: 62 } });
});

test('initYexiBookshelf falls back to stale cache or degrades silently on fetch failure', async () => {
  const now = 1_700_000_000_000;
  const staleStorage = createMemoryStorage({
    [yexi.CACHE_KEY]: JSON.stringify({
      fetchedAt: now - (yexi.CACHE_TTL_MS + 60_000),
      counts: { '001046': 5 },
    }),
  });
  const staleSlot = createSlot('detail', '', '00104601');
  const staleCount = await yexi.initYexiBookshelf(createFakeDocument([staleSlot]), {
    now: () => now,
    storage: staleStorage,
    fetch: async () => {
      throw new Error('network down');
    },
  });
  assert.equal(staleCount, 1);
  assert.equal(staleSlot.style.display, '');
  const staleLink = staleSlot.children.find((c) => c.tagName === 'A');
  assert.equal(staleLink.textContent.trim(), '也西书架(5)');

  const emptySlot = createSlot('detail', '', '00104601');
  const emptyCount = await yexi.initYexiBookshelf(createFakeDocument([emptySlot]), {
    now: () => now,
    storage: createMemoryStorage(),
    fetch: async () => ({ ok: false, status: 503 }),
  });
  assert.equal(emptyCount, 0);
  assert.equal(emptySlot.style.display, 'none');
});

test('renderSlot detail links only and reveals the shared course materials row', () => {
  const row = { style: { display: 'none' } };
  const slot = createSlot('detail', '', '00104601');
  slot.closest = (selector) => (selector === '[data-course-materials]' ? row : null);
  const doc = createFakeDocument([slot]);

  assert.equal(yexi.renderSlot(slot, '001046', doc, 3), true);
  assert.equal(slot.style.display, '');
  assert.equal(row.style.display, '');
  // The shared row carries the "课程资料" label; the slot holds only the link.
  assert.deepEqual(slot.children.map((c) => c.tagName), ['A']);
  assert.equal(slot.children[0].textContent.trim(), '也西书架(3)');
});
