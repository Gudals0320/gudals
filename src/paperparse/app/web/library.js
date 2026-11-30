// 서재(목록·거르기·정렬·본문 검색), 검색 화면, 인용 그래프, 설정(네트워크 조회·감시 폴더).
import { h, api, toast, confirmDialog, errorView, errorText, when, fullDate, num, ROUTE_LABEL } from './ui.js';
import { inline } from './render.js';

export const TYPE_LABEL = {
  title: '제목', heading: '절 제목', paragraph: '문단', equation: '수식', table: '표', caption: '캡션',
  footnote: '각주', code: '코드', reference: '참고문헌',
};
const VIA_LABEL = { doi: 'DOI', arxiv: 'arXiv', title: '제목' };
const SORTS = [
  ['created:desc', '최근 넣은 순'], ['created:asc', '오래된 순'], ['updated:desc', '최근 고친 순'],
  ['title:asc', '제목 가나다'], ['route:asc', '경로'], ['tokens:desc', '토큰 많은 순'], ['tokens:asc', '토큰 적은 순'],
  ['pages:desc', '쪽 많은 순'],
];

export function hitHref(hit, q) {
  const p = new URLSearchParams();
  if (hit.block) p.set('b', hit.block);
  if (hit.page) p.set('p', hit.page);
  if (hit.ref !== null && hit.ref !== undefined) p.set('r', hit.ref);
  if (q) p.set('q', q);
  return '#/doc/' + encodeURIComponent(hit.doc) + '?' + p.toString();
}

function hitRow(hit, q) {
  return h('a', { class: 'hit', href: hitHref(hit, q) },
    h('span', { class: 'hit-meta' },
      h('span', { class: 'pill t-' + hit.type }, TYPE_LABEL[hit.type] || hit.type),
      hit.page ? h('span', { class: 'muted' }, hit.page + '쪽') : null,
      hit.heading ? h('span', { class: 'hit-path', title: hit.heading }, hit.heading) : null),
    h('span', { class: 'hit-snip', html: hit.snippet_html }));
}

// 검색 결과를 문서별로 묶어 그린다
function renderHits(box, data, q, { limitPerDoc = 0 } = {}) {
  const groups = new Map();
  for (const hit of data.hits) {
    if (!groups.has(hit.doc)) groups.set(hit.doc, []);
    groups.get(hit.doc).push(hit);
  }
  for (const [doc, hits] of groups) {
    const first = hits[0];
    const shown = limitPerDoc ? hits.slice(0, limitPerDoc) : hits;
    const total = data.docs?.[doc] || hits.length;
    box.append(h('section', { class: 'hit-group' },
      h('div', { class: 'hit-doc' },
        h('a', { href: '#/doc/' + encodeURIComponent(doc), html: inline(first.title || first.slug || doc) }),
        h('span', { class: 'muted small' }, total + '곳')),
      shown.map((x) => hitRow(x, q)),
      total > shown.length ? h('a', { class: 'more small', href: '#/search?' + new URLSearchParams({ q, doc }) }, '이 문서에서 ' + total + '곳 모두 보기') : null));
  }
}

// 서재 ----------------------------------------------------------------------------
export async function libraryView(view, params) {
  const saved = JSON.parse(localStorage.getItem('pp.lib') || '{}');
  const tbody = h('tbody');
  const search = h('input', { type: 'search', class: 'search', placeholder: '제목 거르기 · 본문 검색', 'aria-label': '서재 검색', value: params.get('q') || '' });
  const routeSel = h('select', { 'aria-label': '경로로 거르기' },
    h('option', { value: '' }, '모든 경로'), Object.entries(ROUTE_LABEL).map(([k, v]) => h('option', { value: k, selected: saved.route === k }, v)));
  const sortSel = h('select', { 'aria-label': '정렬' }, SORTS.map(([k, v]) => h('option', { value: k, selected: (saved.sort || 'created:desc') === k }, v)));
  const count = h('span', { class: 'muted' });
  const hitsBox = h('div', { class: 'card lib-hits', hidden: true });
  view.append(h('div', { class: 'page-head' }, h('h2', {}, '서재'), count, h('span', { class: 'spacer' }),
    h('a', { class: 'btn', href: '#/graph', title: '서재 문서끼리의 인용 관계' }, '인용 그래프')),
  h('div', { class: 'lib-tools' }, search, routeSel, sortSel),
  hitsBox,
  h('div', { class: 'card flush' }, h('table', { class: 'lib' },
    h('thead', {}, h('tr', {}, h('th', {}, '제목'), h('th', { class: 'num' }, '쪽'), h('th', {}, '경로'),
      h('th', { class: 'num' }, '토큰'), h('th', {}, '날짜'), h('th', { class: 'act' }, ''))), tbody)));
  let docs = [];
  const render = () => {
    const q = search.value.trim().toLowerCase();
    const shown = docs.filter((d) => !q || (d.title || '').toLowerCase().includes(q) || d.slug.toLowerCase().includes(q));
    count.textContent = docs.length ? '문서 ' + docs.length + '개' + (q ? ' · 제목에 맞는 것 ' + shown.length : '') : '';
    tbody.textContent = '';
    if (!docs.length) {
      tbody.append(h('tr', {}, h('td', { colspan: 6, class: 'empty' }, routeSel.value ? '이 경로의 문서가 없습니다.' : '아직 변환한 문서가 없습니다. ', h('a', { href: '#/' }, 'PDF 넣기'))));
      return;
    }
    if (!shown.length) tbody.append(h('tr', {}, h('td', { colspan: 6, class: 'empty' }, '제목에 맞는 문서가 없습니다. 위의 본문 검색 결과를 보세요.')));
    for (const d of shown) {
      tbody.append(h('tr', { class: 'clickable', onclick: (e) => { if (!e.target.closest('button,a')) location.hash = '#/doc/' + d.id; } },
        h('td', { class: 'title' }, h('a', { href: '#/doc/' + d.id, html: inline(d.title || d.slug) }), h('div', { class: 'muted small' }, d.slug),
          d.counts?.warnings ? h('span', { class: 'pill warn' }, '경고 ' + d.counts.warnings) : null),
        h('td', { class: 'num' }, d.pages ?? '—'),
        h('td', {}, h('span', { class: 'pill' }, ROUTE_LABEL[d.route] || d.route || '')),
        h('td', { class: 'num' }, num(d.tokens?.paper)),
        h('td', { class: 'date', title: '만든 날 ' + fullDate(d.created) + (d.updated ? '\n고친 날 ' + fullDate(d.updated) : '') }, when(d.updated || d.created)),
        h('td', { class: 'act' },
          h('button', { class: 'btn small', title: d.source?.mineru_zip ? '남겨 둔 MinerU 결과로 다시 만듭니다(GPU 없이)' : '원래 입력으로 다시 변환합니다',
            onclick: () => window.paperparseRerunDoc(d) }, '다시 만들기'),
          h('button', { class: 'btn small ghost danger-text', onclick: () => deleteDoc(d) }, '지우기'))));
    }
  };
  let seq = 0;
  const fulltext = async () => {
    const q = search.value.trim();
    const my = ++seq;
    if (q.length < 2) { hitsBox.hidden = true; return; }
    try {
      const data = await api('/api/search?' + new URLSearchParams({ q, limit: 30 }));
      if (my !== seq) return;
      hitsBox.textContent = '';
      hitsBox.hidden = false;
      hitsBox.append(h('div', { class: 'hits-head' }, h('b', {}, '본문에서 찾은 곳 '), h('span', { class: 'muted' }, data.total + '곳 · 문서 ' + Object.keys(data.docs).length + '개'),
        h('span', { class: 'spacer' }), data.total ? h('a', { class: 'btn small', href: '#/search?' + new URLSearchParams({ q }) }, '검색 화면에서 모두 보기') : null));
      if (!data.total) hitsBox.append(h('div', { class: 'muted' }, '본문·캡션·수식·참고문헌에 "' + q + '"가 없습니다.'));
      renderHits(hitsBox, data, q, { limitPerDoc: 3 });
    } catch (e) {
      if (my !== seq) return;
      hitsBox.textContent = '';
      hitsBox.hidden = false;
      hitsBox.append(errorView(e, { compact: true }));
    }
  };
  let timer = null;
  search.addEventListener('input', () => { render(); clearTimeout(timer); timer = setTimeout(fulltext, 250); });
  const load = async () => {
    const [sort, order] = sortSel.value.split(':');
    localStorage.setItem('pp.lib', JSON.stringify({ sort: sortSel.value, route: routeSel.value }));
    try { docs = (await api('/api/docs?' + new URLSearchParams({ sort, order, ...(routeSel.value ? { route: routeSel.value } : {}) }))).docs; }
    catch (e) { view.append(errorView(e)); }
    render();
  };
  routeSel.addEventListener('change', load);
  sortSel.addEventListener('change', load);
  await load();
  if (search.value) fulltext();
  async function deleteDoc(d) {
    if (!await confirmDialog({ title: '문서를 지울까요?', body: '"' + (d.title || d.slug) + '"의 변환 결과와 원문 사본을 지웁니다. 되돌릴 수 없습니다.', ok: '지우기', danger: true })) return;
    try { await api('/api/docs/' + d.id, { method: 'DELETE' }); docs = docs.filter((x) => x.id !== d.id); render(); toast('지웠습니다'); }
    catch (e) { toast(errorText(e) || e.message, 'bad'); }
  }
}

// 검색 화면(#/search?q=&type=&doc=) ------------------------------------------------------
export async function searchView(view, params) {
  const q0 = params.get('q') || '';
  const input = h('input', { type: 'search', class: 'search big', value: q0, placeholder: '서재 전체에서 찾기 (예: residual "batch normalization" -dropout)', 'aria-label': '검색어' });
  const types = [['', '전체'], ['heading', '절 제목'], ['paragraph', '문단'], ['equation', '수식'], ['table', '표'], ['caption', '캡션'], ['reference', '참고문헌']];
  let type = params.get('type') || '';
  const doc = params.get('doc') || '';
  const chips = h('div', { class: 'chips-row' }, types.map(([k, v]) => h('button', { class: 'chip' + (k === type ? ' on' : ''), 'data-type': k,
    onclick: () => { type = k; go(); } }, v)));
  const box = h('div', { class: 'search-results' });
  const form = h('form', { class: 'search-form', onsubmit: (e) => { e.preventDefault(); go(); } }, input, h('button', { class: 'btn primary', type: 'submit' }, '찾기'));
  view.append(h('div', { class: 'page-head' }, h('h2', {}, '검색'), h('span', { class: 'muted' }, '제목·본문·캡션·수식(LaTeX)·표·참고문헌. 낱말은 앞부분만 맞아도 찾고, "따옴표"는 구절, -낱말은 뺍니다.')),
    form, chips, ...(doc ? [h('div', { class: 'note' }, '한 문서 안에서만 찾는 중 · ', h('a', { href: '#/search?' + new URLSearchParams({ q: q0 }) }, '서재 전체에서 찾기'))] : []), box);
  function go() {
    const p = new URLSearchParams({ q: input.value.trim() });
    if (type) p.set('type', type);
    if (doc) p.set('doc', doc);
    const next = '#/search?' + p;
    if (location.hash !== next) location.hash = next; else run();
  }
  let offset = 0;
  async function run(more = false) {
    const q = input.value.trim();
    if (!more) { box.textContent = ''; offset = 0; }
    if (!q) { box.append(h('div', { class: 'empty' }, '찾을 낱말을 넣으세요.')); return; }
    const p = new URLSearchParams({ q, limit: 100, offset });
    if (type) p.set('type', type);
    if (doc) p.set('doc', doc);
    box.querySelector('.more-btn')?.remove();
    try {
      const data = await api('/api/search?' + p);
      if (!more) box.append(h('div', { class: 'muted hits-count' }, data.total + '곳 · 문서 ' + Object.keys(data.docs).length + '개'));
      if (!data.total) box.append(h('div', { class: 'empty' }, '찾은 곳이 없습니다.'));
      renderHits(box, data, q);
      offset += data.hits.length;
      if (offset < data.total) box.append(h('button', { class: 'btn more-btn', onclick: () => run(true) }, '더 보기 (' + (data.total - offset) + '곳 남음)'));
    } catch (e) { box.append(errorView(e)); }
  }
  input.focus();
  run();
}

// 인용 그래프(#/graph) -------------------------------------------------------------
function layout(nodes, edges, w, hgt) {
  // 작은 힘 배치(외부 라이브러리 없이): 밀기(모든 쌍), 끌기(인용), 가운데로 당기기
  const n = nodes.length;
  const idx = new Map(nodes.map((d, i) => [d.id, i]));
  const P = nodes.map((_, i) => ({ x: w / 2 + Math.cos(i * 2.4) * (40 + 9 * i), y: hgt / 2 + Math.sin(i * 2.4) * (40 + 9 * i), vx: 0, vy: 0 }));
  const E = edges.map((e) => [idx.get(e.source), idx.get(e.target)]).filter(([a, b]) => a !== undefined && b !== undefined);
  const k = Math.sqrt((w * hgt) / Math.max(1, n)) * 0.55;
  for (let it = 0; it < 320; it++) {
    const t = 1 - it / 320;
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const dx = P[i].x - P[j].x, dy = P[i].y - P[j].y, d2 = dx * dx + dy * dy + 0.01, f = (k * k) / d2;
      P[i].vx += dx * f; P[i].vy += dy * f; P[j].vx -= dx * f; P[j].vy -= dy * f;
    }
    for (const [a, b] of E) {
      const dx = P[a].x - P[b].x, dy = P[a].y - P[b].y, d = Math.sqrt(dx * dx + dy * dy) + 0.01, f = d / k;
      P[a].vx -= dx * f * 0.5; P[a].vy -= dy * f * 0.5; P[b].vx += dx * f * 0.5; P[b].vy += dy * f * 0.5;
    }
    for (const p of P) {
      p.vx += (w / 2 - p.x) * 0.02; p.vy += (hgt / 2 - p.y) * 0.02;
      const v = Math.sqrt(p.vx * p.vx + p.vy * p.vy) || 1, lim = 12 * t + 0.5;
      p.x += (p.vx / v) * Math.min(v, lim); p.y += (p.vy / v) * Math.min(v, lim);
      p.vx *= 0.5; p.vy *= 0.5;
    }
  }
  return P;
}

const SVGNS = 'http://www.w3.org/2000/svg';
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(SVGNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined) el.setAttribute(k, v);
  for (const c of kids) if (c) el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return el;
}
function plainTitle(t) { const d = document.createElement('div'); d.innerHTML = inline(t || ''); return d.textContent; }

export async function graphView(view, params) {
  const focus = params.get('focus');
  const onlyLinked = h('input', { type: 'checkbox', checked: localStorage.getItem('pp.graph.linked') !== '0' });
  const box = h('div', { class: 'card graph-card' }, h('div', { class: 'loading' }, '불러오는 중…'));
  const info = h('span', { class: 'muted' });
  view.append(h('div', { class: 'page-head' }, h('h2', {}, '인용 그래프'), info, h('span', { class: 'spacer' }),
    h('label', { class: 'check small' }, onlyLinked, h('span', {}, '이어진 문서만')), h('a', { class: 'btn', href: '#/library' }, '서재로')),
  h('p', { class: 'muted small' }, '화살표는 인용 방향(인용한 문서 → 인용된 문서). 참고문헌의 DOI·arXiv ID·제목이 서재의 다른 문서와 맞을 때 잇습니다. 동그라미를 누르면 문서를 엽니다. 끌면 움직이고, 휠로 키웁니다.'),
  box);
  let data;
  try { data = await api('/api/graph'); } catch (e) { box.textContent = ''; box.append(errorView(e)); return; }
  const draw = () => {
    localStorage.setItem('pp.graph.linked', onlyLinked.checked ? '1' : '0');
    box.textContent = '';
    const linked = new Set(data.edges.flatMap((e) => [e.source, e.target]));
    const nodes = onlyLinked.checked ? data.nodes.filter((n) => linked.has(n.id) || n.id === focus) : data.nodes;
    info.textContent = '문서 ' + data.nodes.length + '개 · 인용 ' + data.edges.length + '개' + (onlyLinked.checked ? ' · 보이는 문서 ' + nodes.length : '');
    if (!nodes.length) {
      box.append(h('div', { class: 'empty' }, data.nodes.length ? '서재 문서끼리 이어진 인용이 아직 없습니다. "이어진 문서만"을 끄면 모든 문서를 봅니다.' : '서재가 비었습니다.'));
      return;
    }
    const W = Math.max(640, box.clientWidth - 2), H = Math.max(420, Math.min(760, 220 + nodes.length * 26));
    const ids = new Set(nodes.map((n) => n.id));
    const edges = data.edges.filter((e) => ids.has(e.source) && ids.has(e.target));
    const P = layout(nodes, edges, W, H);
    const pos = new Map(nodes.map((n, i) => [n.id, P[i]]));
    const r = (n) => 7 + Math.min(14, 3 * Math.sqrt(n.cited_by || 0) * 2);
    const svg = s('svg', { class: 'graph', viewBox: '0 0 ' + W + ' ' + H, width: '100%', height: H, role: 'img', 'aria-label': '인용 그래프' });
    svg.append(s('defs', {}, s('marker', { id: 'arrow', viewBox: '0 0 10 10', refX: 10, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' },
      s('path', { d: 'M0,0 L10,5 L0,10 z', fill: '#94a3b8' }))));
    const gEdges = s('g', {}), gNodes = s('g', {});
    const lines = [];
    for (const e of edges) {
      const ln = s('line', { class: 'edge via-' + e.via, 'marker-end': 'url(#arrow)' }, s('title', {}, (VIA_LABEL[e.via] || e.via) + '로 이음' + (e.refs > 1 ? ' · 참고문헌 ' + e.refs + '개' : '')));
      lines.push([ln, e]);
      gEdges.append(ln);
    }
    const place = () => {
      for (const [ln, e] of lines) {
        const a = pos.get(e.source), b = pos.get(e.target), tn = nodes.find((n) => n.id === e.target);
        const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1, rr = r(tn) + 3;
        ln.setAttribute('x1', a.x); ln.setAttribute('y1', a.y); ln.setAttribute('x2', b.x - (dx / d) * rr); ln.setAttribute('y2', b.y - (dy / d) * rr);
      }
    };
    const groups = [];
    for (const n of nodes) {
      const p = pos.get(n.id);
      const t = plainTitle(n.title);
      const g = s('g', { class: 'node' + (n.id === focus ? ' focus' : '') + ((n.cites || n.cited_by) ? '' : ' lonely'), transform: 'translate(' + p.x + ',' + p.y + ')', tabindex: 0, role: 'link' },
        s('circle', { r: r(n) }),
        s('text', { x: r(n) + 5, y: 4 }, t.length > 46 ? t.slice(0, 44) + '…' : t),
        s('title', {}, t + '\n인용함 ' + (n.cites || 0) + ' · 인용됨 ' + (n.cited_by || 0) + ' · 참고문헌 ' + (n.references_count || 0) + '개'));
      let moved = false;
      g.addEventListener('pointerdown', (ev) => {
        ev.preventDefault(); moved = false;
        const m = svg.getScreenCTM().inverse();
        const mv = (e2) => {
          const pt = new DOMPoint(e2.clientX, e2.clientY).matrixTransform(m);
          p.x = pt.x; p.y = pt.y; moved = true;
          g.setAttribute('transform', 'translate(' + p.x + ',' + p.y + ')'); place();
        };
        const up = () => { window.removeEventListener('pointermove', mv); window.removeEventListener('pointerup', up); if (!moved) location.hash = '#/doc/' + n.id; };
        window.addEventListener('pointermove', mv); window.addEventListener('pointerup', up);
      });
      g.addEventListener('keydown', (e) => { if (e.key === 'Enter') location.hash = '#/doc/' + n.id; });
      groups.push(g);
      gNodes.append(g);
    }
    place();
    // 배치 결과를 화면에 맞춘다(이름표 자리 오른쪽에 더 둔다)
    const xs = nodes.map((n) => pos.get(n.id).x), ys = nodes.map((n) => pos.get(n.id).y);
    const x0 = Math.min(...xs) - 40, x1 = Math.max(...xs) + 280, y0 = Math.min(...ys) - 40, y1 = Math.max(...ys) + 40;
    let vb = [x0, y0, Math.max(x1 - x0, 320), Math.max(y1 - y0, 200)];
    const sc = Math.max(vb[2] / W, vb[3] / H);
    vb = [vb[0] - (W * sc - vb[2]) / 2, vb[1] - (H * sc - vb[3]) / 2, W * sc, H * sc];
    svg.setAttribute('viewBox', vb.join(' '));
    svg.addEventListener('wheel', (e) => {
      e.preventDefault();
      const f = e.deltaY > 0 ? 1.12 : 1 / 1.12;
      const pt = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse());
      vb = [pt.x - (pt.x - vb[0]) * f, pt.y - (pt.y - vb[1]) * f, vb[2] * f, vb[3] * f];
      svg.setAttribute('viewBox', vb.join(' '));
    }, { passive: false });
    svg.append(gEdges, gNodes);
    box.append(svg, h('div', { class: 'graph-legend small muted' },
      h('span', { class: 'lg lg-doi' }, 'DOI'), h('span', { class: 'lg lg-arxiv' }, 'arXiv'), h('span', { class: 'lg lg-title' }, '제목'), ' 으로 이은 인용 · 동그라미 크기 = 서재 안에서 인용된 수'));
  };
  onlyLinked.addEventListener('change', draw);
  draw();
}

// 설정(#/settings): 네트워크 조회, 감시 폴더 ------------------------------------------------
const KIND_LABEL = { added: '더함', queued: '대기열', done: '완료', failed: '실패', duplicate: '중복', error: '오류' };

export async function settingsView(view, ctx) {
  const { formats, settings, health, saveSettings } = ctx;
  const lookups = h('input', { type: 'checkbox', checked: settings.network_lookups ?? health?.network_lookups ?? true });
  lookups.addEventListener('change', async () => {
    try { await saveSettings({ network_lookups: lookups.checked }); toast(lookups.checked ? '네트워크 조회를 켰습니다' : '네트워크 조회를 껐습니다', 'ok'); }
    catch (e) { toast(errorText(e) || e.message, 'bad'); lookups.checked = !lookups.checked; }
  });
  const folderBox = h('div', { class: 'watch-list' }, h('div', { class: 'loading' }, '불러오는 중…'));
  const actBox = h('ul', { class: 'activity' });
  const addForm = watchForm(formats, settings, async (cfg) => {
    const r = await api('/api/watch', { method: 'POST', json: cfg });
    toast('감시 폴더를 더했습니다: ' + r.folder.path, 'ok');
    renderStatus(r);
  });
  view.append(h('div', { class: 'page-head' }, h('h2', {}, '설정')),
    h('div', { class: 'card' }, h('h3', { class: 'sec first' }, '네트워크 조회'),
      h('label', { class: 'check toggle' }, lookups, h('span', {}, h('b', {}, '참고문헌 DOI 찾기 (Crossref)'),
        h('div', { class: 'help' }, '변환할 때 참고문헌마다 Crossref(api.crossref.org)에 서지 글을 보내 DOI·arXiv ID를 찾습니다. 제목·연도·첫 저자가 맞을 때만 받고, references.bib/json에 출처(doi_source)를 적습니다. 요청 사이 1초, 결과는 캐시. 끄면 이 조회를 하지 않습니다(arXiv HTML 받기는 따로).')))),
    h('div', { class: 'card' }, h('h3', { class: 'sec first' }, '감시 폴더'),
      h('p', { class: 'muted small' }, '폴더에 PDF를 넣으면 다 써질 때까지(크기가 2초 멈출 때까지) 기다렸다가 대기열에 넣습니다. 같은 PDF(sha256)는 다시 바꾸지 않습니다. 서버가 켜져 있을 때만 돕니다. 서버 없이: paperparse watch <폴더>.'),
      folderBox, h('h4', {}, '폴더 더하기'), addForm),
    h('div', { class: 'card' }, h('div', { class: 'hits-head' }, h('h3', { class: 'sec first' }, '최근 활동'), h('span', { class: 'spacer' }),
      h('button', { class: 'btn small', onclick: async () => { try { renderStatus(await api('/api/watch/scan', { method: 'POST' })); toast('지금 훑었습니다'); } catch (e) { toast(errorText(e) || e.message, 'bad'); } } }, '지금 훑기')), actBox));

  function renderStatus(st) {
    folderBox.textContent = '';
    if (!st.folders.length) folderBox.append(h('div', { class: 'muted' }, '감시하는 폴더가 없습니다.'));
    for (const f of st.folders) folderBox.append(folderCard(f));
    actBox.textContent = '';
    if (!st.activity.length) actBox.append(h('li', { class: 'muted' }, '아직 활동이 없습니다.'));
    for (const a of st.activity.slice(0, 40)) {
      actBox.append(h('li', { class: 'act k-' + a.kind },
        h('span', { class: 'act-t muted', title: fullDate(a.t) }, when(a.t)),
        h('span', { class: 'pill' }, KIND_LABEL[a.kind] || a.kind),
        h('span', { class: 'act-msg' }, a.message),
        a.doc ? h('a', { class: 'btn small', href: '#/doc/' + a.doc }, '결과 보기') : a.job ? h('a', { class: 'btn small ghost', href: '#/queue/' + a.job }, '작업') : null));
    }
  }
  function folderCard(f) {
    const c = f.counts || {};
    const enabled = h('input', { type: 'checkbox', checked: f.enabled });
    enabled.addEventListener('change', () => update(f, { enabled: enabled.checked }));
    const mirror = !f.mirror ? '결과 복사 안 함' : f.mirror.mode === 'beside' ? 'PDF 옆 <이름>/ 폴더에 결과 복사' : f.mirror.dir + ' 에 결과 복사';
    return h('div', { class: 'watch-folder' + (f.enabled ? '' : ' off') + (f.exists ? '' : ' missing') },
      h('div', { class: 'wf-head' },
        h('label', { class: 'check', title: '켜기·끄기' }, enabled, h('b', { class: 'wf-path' }, f.path)),
        h('span', { class: 'spacer' }),
        h('button', { class: 'btn small ghost danger-text', onclick: () => remove(f) }, '빼기')),
      h('div', { class: 'chips' },
        !f.exists ? h('span', { class: 'pill warn' }, '폴더 없음') : null,
        h('span', {}, f.recursive ? '하위 폴더 포함' : '이 폴더만'),
        h('span', {}, '형식: ' + (f.formats || ['기본']).join(', ')),
        h('span', {}, { auto: '자동', arxiv: 'arXiv HTML만', pdf: 'PDF만' }[f.source] || f.source),
        h('span', {}, mirror),
        h('span', {}, f.network_lookups === null || f.network_lookups === undefined ? 'DOI 찾기: 설정 따름' : 'DOI 찾기: ' + (f.network_lookups ? '켬' : '끔'))),
      h('div', { class: 'wf-stats small' },
        h('span', {}, 'PDF ' + (f.pdfs ?? '—') + '개'),
        f.settling ? h('span', { class: 'pill' }, '쓰는 중 ' + f.settling) : null,
        h('span', {}, '완료 ' + (c.done || 0)), c.queued ? h('span', {}, '대기 ' + c.queued) : null,
        c.failed ? h('span', { class: 'pill warn' }, '실패 ' + c.failed) : null,
        h('span', { class: 'muted' }, f.last_scan ? '마지막으로 훑음 ' + when(f.last_scan) : '아직 훑지 않음')),
      f.recent?.length ? h('details', { class: 'wf-recent' }, h('summary', { class: 'small' }, '최근 파일 ' + f.recent.length + '개'),
        h('ul', {}, f.recent.map((r) => h('li', { class: 'small' }, h('span', { class: 'pill' }, { done: '완료', queued: '대기', running: '진행', failed: '실패', cancelled: '취소' }[r.status] || r.status),
          ' ', r.path, r.doc ? h('a', { href: '#/doc/' + r.doc.split(',')[0] }, ' 결과') : null, r.error ? h('span', { class: 'muted' }, ' · ' + r.error) : null)))) : null);
  }
  async function update(f, patch) {
    try { renderStatus(await api('/api/watch/' + f.id, { method: 'PUT', json: patch })); }
    catch (e) { toast(errorText(e) || e.message, 'bad'); }
  }
  async function remove(f) {
    if (!await confirmDialog({ title: '감시를 멈출까요?', body: f.path + ' 폴더를 더 이상 보지 않습니다. 이미 바꾼 문서는 서재에 남습니다.', ok: '빼기', danger: true })) return;
    try { renderStatus(await api('/api/watch/' + f.id, { method: 'DELETE' })); } catch (e) { toast(errorText(e) || e.message, 'bad'); }
  }
  const refresh = async () => { try { renderStatus(await api('/api/watch')); } catch (e) { folderBox.textContent = ''; folderBox.append(errorView(e)); } };
  await refresh();
  const timer = setInterval(() => { if (location.hash.startsWith('#/settings') && !document.hidden) refresh(); else if (!location.hash.startsWith('#/settings')) clearInterval(timer); }, 2500);
}

function watchForm(formats, settings, submit) {
  const path = h('input', { type: 'text', class: 'search wide', placeholder: '예: D:\\Papers\\inbox  (절대 경로)', spellcheck: 'false', 'aria-label': '감시할 폴더 경로' });
  const recursive = h('input', { type: 'checkbox' });
  const chosen = new Set((settings.home_options || {}).formats || formats.default);
  const fmts = formats.formats.map((f) => h('label', { class: 'check small' + (f.available ? '' : ' disabled'), title: f.available ? f.description : '필요한 도구 없음: ' + f.missing_tools.join(', ') },
    h('input', { type: 'checkbox', value: f.name, checked: f.available && chosen.has(f.name), disabled: !f.available }), h('span', {}, f.label)));
  const source = h('select', {}, [['auto', '자동 (arXiv HTML 먼저)'], ['arxiv', 'arXiv HTML만'], ['pdf', 'PDF만 (MinerU)']].map(([v, t]) => h('option', { value: v }, t)));
  const mirror = h('select', {}, [['', '결과 복사 안 함 (서재에만)'], ['beside', 'PDF 옆 <이름>/ 폴더에도'], ['folder', '고른 폴더에도']].map(([v, t]) => h('option', { value: v }, t)));
  const mdir = h('input', { type: 'text', class: 'search wide', placeholder: '결과를 복사할 폴더(절대 경로)', hidden: true, spellcheck: 'false' });
  mirror.addEventListener('change', () => { mdir.hidden = mirror.value !== 'folder'; });
  const err = h('div', { class: 'form-err' });
  const btn = h('button', { class: 'btn primary', type: 'submit' }, '감시 시작');
  return h('form', { class: 'watch-form', onsubmit: async (e) => {
    e.preventDefault();
    err.textContent = '';
    const cfg = { path: path.value.trim(), recursive: recursive.checked, source: source.value,
      formats: fmts.map((l) => l.querySelector('input')).filter((x) => x.checked).map((x) => x.value) };
    if (mirror.value === 'beside') cfg.mirror = { mode: 'beside' };
    if (mirror.value === 'folder') cfg.mirror = { mode: 'folder', dir: mdir.value.trim() };
    btn.disabled = true;
    try { await submit(cfg); path.value = ''; } catch (ex) { err.append(errorView(ex, { compact: true })); }
    btn.disabled = false;
  } },
  h('label', { class: 'field' }, h('span', {}, '폴더'), path),
  h('label', { class: 'check small' }, recursive, h('span', {}, '하위 폴더도 보기')),
  h('div', { class: 'field' }, h('span', {}, '출력 형식'), h('div', { class: 'fmt-inline' }, fmts)),
  h('div', { class: 'adv-grid' }, h('label', { class: 'field' }, h('span', {}, '읽는 경로'), source),
    h('label', { class: 'field' }, h('span', {}, '결과 복사'), mirror, mdir)),
  err, h('div', { class: 'actions' }, btn));
}
