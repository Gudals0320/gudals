// 결과 보기: 왼쪽 원문 PDF(블록 위치 강조), 오른쪽 변환 결과(document.json 블록). 서로 눌러 오간다.
import { h, api, toast, errorView, errorText, num, fullDate, bytes, ROUTE_LABEL } from './ui.js';
import { renderBlock, inline, TYPE_LABEL } from './render.js';
import { PdfView } from './pdfview.js';

const FURNITURE = new Set(['header', 'footer', 'page_number', 'aside']);
const ISSUE_LABEL = { table: '표 깨짐', repeat: '반복(환각)', low_recall: '글자 누락', low_precision: '글자층과 다름' };
const FILE_LABEL = {
  'paper.md': '본문 Markdown', 'references.md': '참고문헌', 'document.json': '문서 JSON(IR)',
  'paper.tex': 'LaTeX', 'paper.typ': 'Typst', 'paper.html': 'HTML (오프라인 KaTeX)', 'paper.docx': 'Word',
  'chunks.jsonl': 'RAG 조각 (JSONL)', 'references.bib': 'BibTeX', 'references.json': '참고문헌 JSON',
  'figures.json': '그림 목록', 'tables.json': '표 목록', 'paper.pdf': 'PDF (컴파일)',
  'meta.json': '메타·검사 기록', 'structured_content.json': 'MinerU 구조', 'source/original.pdf': '원문 PDF', 'source/mineru.zip': 'MinerU 결과 zip',
};
const DIR_LABEL = { images: '그림', figures: '그림', tables: '표 CSV', katex: 'KaTeX 글꼴(HTML용)' };
const VIA_LABEL = { doi: 'DOI', arxiv: 'arXiv', title: '제목' };

function pageOf(text) {
  const m = /(?:p\.|쪽\s*)(\d+)|(\d+)\s*쪽|page\s*(\d+)/i.exec(text || '');
  return m ? +(m[1] || m[2] || m[3]) : null;
}

export class DocView {
  constructor(root, id, opts = {}) {
    this.root = root;
    this.id = id;
    this.opts = opts;  // {block, page, ref, q}: 검색 결과에서 왔을 때 갈 곳
    this.base = '/api/docs/' + encodeURIComponent(id);
    this.sel = null;
    this.mode = 'rendered';
    this.md = null;
    this.onKey = (e) => this.key(e);
  }

  destroy() {
    this.pdf?.destroy();
    document.removeEventListener('keydown', this.onKey);
    this.dead = true;
  }

  async load() {
    this.root.append(h('div', { class: 'loading' }, '문서를 불러오는 중…'));
    let info;
    try { info = await api(this.base); } catch (e) {
      this.root.textContent = '';
      this.root.append(h('div', { class: 'empty' }, errorView(e), h('a', { class: 'btn', href: '#/library' }, '서재로')));
      return;
    }
    if (this.dead) return;
    this.info = info;
    this.doc = info.document;
    this.root.textContent = '';
    this.build();
    document.addEventListener('keydown', this.onKey);
  }

  build() {
    const { doc: rec, meta, files } = this.info;
    const d = this.doc;
    const title = (d && d.meta && d.meta.title) || rec.title || rec.slug;
    document.title = title + ' — paperparse';
    const tok = rec.tokens || {};
    const rank = (p) => { const i = Object.keys(FILE_LABEL).indexOf(p); return i < 0 ? 50 : i; };
    const inDir = (f) => f.path.includes('/') && !f.path.startsWith('source/');
    const outFiles = files.filter((f) => !inDir(f)).sort((a, b) => rank(a.path) - rank(b.path) || a.path.localeCompare(b.path));
    const dirs = new Map();
    files.filter(inDir).forEach((f) => { const d = f.path.split('/')[0]; dirs.set(d, (dirs.get(d) || 0) + 1); });
    const hasMd = files.some((f) => f.path === 'paper.md');

    const dl = h('details', { class: 'menu' }, h('summary', { class: 'btn' }, '받기 ▾'),
      h('div', { class: 'menu-list' },
        h('a', { class: 'menu-item strong', href: this.base + '/zip', download: rec.slug + '.zip' }, '전체 묶음 (zip)', h('span', { class: 'muted' }, '원문 제외')),
        outFiles.map((f) => h('a', { class: 'menu-item', href: this.base + '/files/' + f.path, download: f.path.split('/').pop() },
          h('span', {}, FILE_LABEL[f.path] || f.path), h('span', { class: 'muted' }, f.path + ' · ' + bytes(f.size)))),
        [...dirs].map(([d, n]) => h('div', { class: 'menu-item muted' }, (DIR_LABEL[d] || d) + ' ' + d + '/ ' + n + '개는 zip에 들어 있습니다'))));
    dl.addEventListener('toggle', () => {
      if (dl.open) setTimeout(() => document.addEventListener('click', function close(e) { if (!dl.contains(e.target)) { dl.open = false; } document.removeEventListener('click', close); }), 0);
    });

    this.copyBtn = h('button', { class: 'btn', disabled: !hasMd, title: hasMd ? 'paper.md를 클립보드에 복사' : 'Markdown 출력이 없습니다', onclick: () => this.copyMd() }, 'Markdown 복사');
    this.seg = h('div', { class: 'seg', role: 'tablist' },
      h('button', { class: 'on', 'data-mode': 'rendered', onclick: () => this.setMode('rendered') }, '보기'),
      h('button', { 'data-mode': 'raw', disabled: !hasMd, onclick: () => this.setMode('raw') }, 'Markdown 원문'));

    const head = h('div', { class: 'doc-head' },
      h('a', { class: 'back', href: '#/library', title: '서재로' }, '←'),
      h('div', { class: 'doc-titles' },
        h('h2', { class: 'doc-h', html: inline(title) }),
        h('div', { class: 'chips' },
          h('span', { class: 'pill' }, ROUTE_LABEL[rec.route] || rec.route || ''),
          rec.pages ? h('span', {}, rec.pages + '쪽') : null,
          h('span', {}, '본문 ' + num(tok.paper) + ' 토큰'),
          tok.references ? h('span', {}, '참고문헌 ' + num(tok.references) + ' 토큰') : null,
          h('span', { class: 'muted', title: rec.source_input }, fullDate(rec.updated || rec.created)))),
      h('span', { class: 'spacer' }),
      h('div', { class: 'doc-actions' }, this.seg, this.copyBtn, dl,
        h('button', { class: 'btn ghost', title: rec.source?.mineru_zip ? '남겨 둔 MinerU 결과로 다시 만듭니다(GPU 없이)' : '원래 입력으로 다시 변환합니다',
          onclick: () => window.paperparseRerunDoc(rec) }, '다시 만들기')));

    // 왼쪽: PDF
    this.pageInfo = h('span', { class: 'muted' }, '');
    const pdfTools = h('div', { class: 'pane-tools' }, h('b', {}, '원문'), this.pageInfo, h('span', { class: 'spacer' }),
      h('button', { class: 'icon-btn', title: '작게', 'aria-label': '작게', onclick: () => this.pdf?.setZoom(this.pdf.zoom - 0.15) }, '−'),
      h('button', { class: 'icon-btn', title: '폭에 맞추기', 'aria-label': '폭에 맞추기', onclick: () => this.pdf?.setZoom(1) }, '⤢'),
      h('button', { class: 'icon-btn', title: '크게', 'aria-label': '크게', onclick: () => this.pdf?.setZoom(this.pdf.zoom + 0.15) }, '+'));
    this.pdfEl = h('div', { class: 'pdf-view' });
    const left = h('section', { class: 'pane pdf-pane' }, pdfTools, this.pdfEl);

    // 오른쪽: 결과
    this.contentEl = h('div', { class: 'content', tabindex: '-1' });
    const issues = this.issueList();
    this.sync = h('input', { type: 'checkbox' });
    const rightTools = h('div', { class: 'pane-tools' }, h('b', {}, '변환 결과'),
      h('span', { class: 'muted' }, d ? d.blocks.filter((b) => !FURNITURE.has(b.type)).length + '개 블록' : ''),
      h('span', { class: 'spacer' }),
      this.info.has_pdf && this.hasBoxes() ? h('label', { class: 'check small', title: '결과를 넘기면 원문도 같은 쪽으로' }, this.sync, h('span', {}, '스크롤 맞추기')) : null,
      issues.button);
    this.citeBtn = h('button', { class: 'btn small', 'aria-expanded': 'false', title: '서재 안 인용 관계', onclick: () => this.toggleCites() }, '인용');
    rightTools.append(this.citeBtn);
    this.citePanel = h('div', { class: 'cites', hidden: true });
    const right = h('section', { class: 'pane content-pane' }, rightTools, issues.panel, this.citePanel, this.contentEl);
    this.loadCites();

    const splitter = h('div', { class: 'splitter', title: '끌어서 폭 바꾸기', role: 'separator' });
    this.body = h('div', { class: 'doc-body' }, left, splitter, right);
    const ratio = +localStorage.getItem('pp.split') || 0.46;
    this.body.style.gridTemplateColumns = ratio + 'fr 6px ' + (1 - ratio) + 'fr';
    splitter.addEventListener('pointerdown', (e) => {
      splitter.setPointerCapture(e.pointerId);
      const rect = this.body.getBoundingClientRect();
      const move = (ev) => {
        const r = Math.min(0.75, Math.max(0.2, (ev.clientX - rect.left) / rect.width));
        this.body.style.gridTemplateColumns = r + 'fr 6px ' + (1 - r) + 'fr';
        localStorage.setItem('pp.split', r);
      };
      const up = () => { splitter.removeEventListener('pointermove', move); splitter.removeEventListener('pointerup', up); this.pdf?.rerenderVisible(); };
      splitter.addEventListener('pointermove', move);
      splitter.addEventListener('pointerup', up);
    });

    this.root.append(head, this.body);
    if (!this.info.has_pdf) {
      this.body.classList.add('no-pdf');
      this.pdfEl.append(h('div', { class: 'empty' }, '원문 PDF가 없습니다', h('div', { class: 'muted small' }, 'arXiv HTML·LaTeX 원본·Office 문서로 만든 문서이거나 원문을 받지 못했습니다.')));
    } else {
      this.openPdf();
    }
    this.renderContent();
    this.contentEl.addEventListener('scroll', () => this.onContentScroll(), { passive: true });
  }

  // 인쇄된 쪽 번호(MinerU가 찾은 것): PDF 쪽 순서와 다를 수 있다(표지, 학술지 쪽 번호)
  printed(pg) {
    const p = (this.doc?.pages || []).find((x) => x.number === pg);
    return p && p.label ? p.label : null;
  }

  pageText(n, total) {
    const lab = this.printed(n);
    return n + ' / ' + total + '쪽' + (lab ? ' · 인쇄 ' + lab + '쪽' : '');
  }

  hasBoxes() {
    return !!(this.doc && this.doc.blocks.some((b) => b.bbox && b.page));
  }

  async openPdf() {
    this.pdf = new PdfView(this.pdfEl, {
      onBoxClick: (id) => this.select(id, 'pdf'),
      onPageChange: (n, total) => { this.pageInfo.textContent = this.pageText(n, total); },
    });
    try {
      const n = await this.pdf.open(this.base + '/pdf');
      if (this.dead) return;
      this.pageInfo.textContent = this.pageText(1, n);
      if (this.doc) {
        this.pdf.setBlocks(this.doc.blocks.filter((b) => !FURNITURE.has(b.type)).map((b) => ({ ...b, title: (TYPE_LABEL[b.type] || b.type) + (b.page ? ' · ' + b.page + '쪽' : '') })));
      }
      if (this.sel) this.pdf.highlight(this.sel, { scroll: true });
      else if (this.opts.page) this.pdf.scrollToPage(this.opts.page);
      if (!this.hasBoxes()) {
        this.pdfEl.prepend(h('div', { class: 'note' }, '이 문서(arXiv HTML·LaTeX 원본 경로)에는 원문 위치 정보가 없어 블록과 PDF를 잇지 못합니다.'));
      }
    } catch (e) {
      this.pdfEl.textContent = '';
      this.pdfEl.append(h('div', { class: 'empty' }, 'PDF를 열지 못했습니다: ' + e.message));
    }
  }

  renderContent() {
    const el = this.contentEl;
    el.textContent = '';
    if (!this.doc) {
      el.append(h('div', { class: 'empty' }, '문서 JSON(document.json)이 없어 결과를 블록으로 보여 줄 수 없습니다.',
        h('div', { class: 'muted small' }, '"Markdown 원문"으로 보거나, 출력 형식에 문서 JSON을 넣어 다시 만드세요.')));
      if (this.info.files.some((f) => f.path === 'paper.md')) this.setMode('raw');
      return;
    }
    const ctx = { fileBase: this.base + '/files/', referencesHtml: () => this.referencesHtml() };
    const blocks = this.doc.blocks.filter((b) => !FURNITURE.has(b.type));
    let page = null, i = 0;
    const cover = new Set((this.doc.pages || []).filter((p) => p.kind === 'cover').map((p) => p.number));
    const step = () => {
      if (this.dead) return;
      const frag = document.createDocumentFragment();
      const end = Math.min(blocks.length, i + 40);
      for (; i < end; i++) {
        const b = blocks[i];
        const pg = b.spans?.length ? b.spans[0].page : b.page;
        if (pg && pg !== page) {
          page = pg;
          const lab = this.printed(pg);
          frag.append(h('div', { class: 'page-mark', id: 'pm-' + pg, 'data-page': pg,
            title: '원문 ' + pg + '쪽으로' + (lab ? ' (PDF ' + pg + '번째 쪽, 인쇄된 쪽 번호 ' + lab + ')' : ''), onclick: () => this.gotoPage(pg) },
            h('span', {}, pg + '쪽' + (lab ? ' · 인쇄 ' + lab : ''))));
        }
        const div = h('div', { class: 'blk t-' + b.type + (b.bbox ? ' has-box' : ''), 'data-id': b.id, id: 'blk-' + b.id,
          'data-page': pg || '', title: (TYPE_LABEL[b.type] || b.type) + (pg ? ' · ' + pg + '쪽' : '') + (b.source ? ' · ' + b.source : '') });
        div.innerHTML = renderBlock(b, ctx);
        const spanPages = [...new Set((b.spans || []).map((s) => s.page))];  // 같은 쪽의 두 단에 걸친 것은 표시하지 않는다
        if (spanPages.length > 1) div.append(h('span', { class: 'span-note' }, spanPages.map((p) => p + '쪽').join(' → ') + '에 걸침'));
        if (this.issueBlocks?.has(b.id)) div.classList.add('has-issue');
        frag.append(div);
      }
      el.append(frag);
      if (i < blocks.length) { requestAnimationFrame(step); return; }
      if (cover.size) el.prepend(h('div', { class: 'note' }, '출판사 표지(' + [...cover].join(', ') + '쪽)는 결과에서 뺐습니다.'));
      this.rendered = true;
      this.linkRefs();
      this.jump();
    };
    step();
    if (this._wired) return;
    this._wired = true;
    el.addEventListener('click', (e) => {
      if (e.target.closest('a')) return;
      const blk = e.target.closest('.blk');
      if (blk) this.select(blk.dataset.id, 'content');
    });
    el.addEventListener('mouseover', (e) => {
      const blk = e.target.closest('.blk');
      if (blk !== this._hov) {
        if (this._hov) this.pdf?.hover(this._hov.dataset.id, false);
        this._hov = blk;
        if (blk) this.pdf?.hover(blk.dataset.id, true);
      }
    });
  }

  referencesHtml() {
    const refs = this.doc.references || [];
    if (!refs.length) return '';
    const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
    const ids = (r) => {
      const x = r.extra || {}, out = [];
      if (x.doi) out.push('<a class="ref-id" href="https://doi.org/' + esc(x.doi) + '" target="_blank" rel="noopener noreferrer" title="' + (x.resolved?.via === 'crossref' ? 'Crossref에서 찾음' : '글에 있음') + '">doi:' + esc(x.doi) + '</a>');
      if (x.arxiv_id) out.push('<a class="ref-id" href="https://arxiv.org/abs/' + esc(x.arxiv_id) + '" target="_blank" rel="noopener noreferrer">arXiv:' + esc(x.arxiv_id) + '</a>');
      return out.join(' ');
    };
    return '<details class="refs"><summary>참고문헌 ' + refs.length + '개</summary><ol>' +
      refs.map((r, i) => '<li data-ref="' + i + '">' + inline(r.text) + ' ' + ids(r) + '</li>').join('') + '</ol></details>';
  }

  // 검색 결과에서 왔으면 그 블록(또는 참고문헌·쪽)으로 가고 찾은 낱말을 칠한다
  jump() {
    const o = this.opts;
    if (o.ref !== null && o.ref !== undefined) {
      const li = this.contentEl.querySelector('.refs li[data-ref="' + o.ref + '"]');
      if (li) {
        li.closest('details').open = true;
        li.classList.add('ref-hit');
        this.mark(li, o.q);
        if (o.block) { this.sel = o.block; this.pdf?.highlight(o.block, { scroll: false }); }
        if (o.page) this.pdf?.scrollToPage(o.page);
        setTimeout(() => li.scrollIntoView({ block: 'center' }), 30);
        return;
      }
    }
    if (o.block && document.getElementById('blk-' + o.block)) {
      const el = document.getElementById('blk-' + o.block);
      this.select(o.block, 'search');
      this.mark(el, o.q);
      // 위쪽 그림이 늦게 읽혀 자리가 밀리면 한 번 더 맞춘다(그 사이 사용자가 넘기지 않았을 때만)
      setTimeout(() => {
        if (this.dead || this.sel !== o.block) return;
        const r = el.getBoundingClientRect(), box = this.contentEl.getBoundingClientRect();
        if (r.bottom < box.top || r.top > box.bottom) el.scrollIntoView({ block: 'center' });
      }, 1200);
    } else if (o.page) {
      this.gotoPage(o.page, true);
    }
  }

  mark(el, q) {
    const terms = (q || '').replace(/"/g, ' ').split(/\s+/).filter((t) => t && !t.startsWith('-')).map((t) => t.replace(/[^\p{L}\p{N}]/gu, '')).filter((t) => t.length > 1);
    if (!el || !terms.length) return;
    const re = new RegExp('(' + terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')[\\p{L}\\p{N}]*', 'giu');
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, { acceptNode: (n) => n.parentElement.closest('.katex,mark') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT });
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const n of nodes) {
      const t = n.nodeValue;
      re.lastIndex = 0;
      if (!re.test(t)) continue;
      re.lastIndex = 0;
      const frag = document.createDocumentFragment();
      let last = 0;
      for (const m of t.matchAll(re)) {
        frag.append(t.slice(last, m.index), h('mark', { class: 'q' }, m[0]));
        last = m.index + m[0].length;
      }
      frag.append(t.slice(last));
      n.replaceWith(frag);
    }
  }

  // 서재 안 인용 ---------------------------------------------------------------
  async loadCites() {
    try { this.cites = await api(this.base + '/citations'); } catch (e) { this.cites = null; this.citeBtn.hidden = true; return; }
    if (this.dead) return;
    const c = this.cites;
    const n = c.cites.length + c.cited_by.length;
    this.citeBtn.textContent = n ? '인용 ' + c.cites.length + ' · 인용됨 ' + c.cited_by.length : '인용 0';
    this.citeBtn.title = '서재 안에서 이 문서가 인용한 문서 ' + c.cites.length + '개, 이 문서를 인용한 문서 ' + c.cited_by.length + '개';
    this.citeBtn.classList.toggle('has', n > 0);
    this.renderCites();
    this.linkRefs();
  }

  toggleCites() {
    this.citePanel.hidden = !this.citePanel.hidden;
    this.citeBtn.setAttribute('aria-expanded', String(!this.citePanel.hidden));
    this.citeBtn.classList.toggle('on', !this.citePanel.hidden);
  }

  renderCites() {
    const c = this.cites;
    const p = this.citePanel;
    p.textContent = '';
    const item = (x) => h('li', {},
      h('a', { href: '#/doc/' + encodeURIComponent(x.doc), html: inline(x.title || x.doc) }),
      h('span', { class: 'pill', title: '참고문헌의 ' + (VIA_LABEL[x.via] || x.via) + '로 이음' }, VIA_LABEL[x.via] || x.via),
      x.ref_text ? h('div', { class: 'muted small cite-ref', title: x.ref_text }, (/^\s*\[/.test(x.ref_text) ? '' : '[' + (x.ref + 1) + '] ') + x.ref_text) : null);
    const total = (this.doc?.references || []).length;
    p.append(
      h('div', { class: 'cite-sec' }, h('b', {}, '이 문서가 인용한 서재 문서 (' + c.cites.length + ')'),
        c.cites.length ? h('ul', {}, c.cites.map(item)) : h('div', { class: 'muted small' }, '없음')),
      h('div', { class: 'cite-sec' }, h('b', {}, '이 문서를 인용한 서재 문서 (' + c.cited_by.length + ')'),
        c.cited_by.length ? h('ul', {}, c.cited_by.map(item)) : h('div', { class: 'muted small' }, '없음')),
      h('div', { class: 'cite-foot small' },
        h('span', { class: 'muted' }, '식별한 참고문헌(DOI·arXiv) ' + c.identified_refs.length + ' / ' + total),
        h('span', { class: 'spacer' }),
        total ? h('button', { class: 'btn small', title: 'Crossref에서 참고문헌마다 DOI를 찾습니다(인터넷)', onclick: (e) => this.resolveRefs(e.target) }, 'DOI 찾기 (Crossref)') : null,
        h('a', { class: 'btn small ghost', href: '#/graph?focus=' + encodeURIComponent(this.id) }, '그래프')));
  }

  async resolveRefs(btn) {
    const on = this.opts.lookups?.();
    if (on === false) { toast('설정에서 네트워크 조회를 켜야 합니다', 'warn'); return; }
    btn.disabled = true;
    btn.textContent = '찾는 중… (참고문헌마다 1초)';
    try {
      const r = await api(this.base + '/references/resolve', { method: 'POST', json: {} });
      const s = r.stats;
      toast('DOI 찾기: Crossref ' + s.resolved + ' · 글에 있음 ' + s.text + ' · 못 찾음 ' + s.unresolved + (s.error ? ' · 멈춤: ' + s.error : ''), s.error ? 'warn' : 'ok', 6000);
      const info = await api(this.base);
      this.info = info; this.doc = info.document;
      this.cites = r.citations;
      this.rendered = false;
      this.opts = { lookups: this.opts.lookups };
      this.renderContent();
      this.renderCites();
    } catch (e) {
      toast(errorText(e) || e.message, 'bad');
    }
    btn.disabled = false;
    btn.textContent = 'DOI 찾기 (Crossref)';
  }

  // 참고문헌 목록에서 서재 문서를 가리키는 항목에 '서재에서 열기'
  linkRefs() {
    if (!this.cites || !this.rendered) return;
    for (const x of this.cites.cites) {
      const li = this.contentEl.querySelector('.refs li[data-ref="' + x.ref + '"]');
      if (li && !li.querySelector('.ref-lib')) li.append(' ', h('a', { class: 'ref-lib', href: '#/doc/' + encodeURIComponent(x.doc), title: x.title || '' }, '서재에서 열기'));
    }
  }

  issueList() {
    const d = this.doc;
    const items = [];
    this.issueBlocks = new Set();
    if (d) {
      for (const it of d.issues || []) {
        items.push({ kind: 'issue', label: ISSUE_LABEL[it.kind] || it.kind, text: it.detail, page: it.page, block: it.block });
        if (it.block) this.issueBlocks.add(it.block);
      }
      for (const t of d.fixes || []) items.push({ kind: 'fix', label: '고침', text: t, page: pageOf(t) });
      for (const t of d.warnings || []) items.push({ kind: 'warn', label: '경고', text: t, page: pageOf(t) });
      for (const t of d.notes || []) items.push({ kind: 'info', label: '참고', text: t });
    }
    const rej = this.info.meta?.arxiv_rejected;
    if (rej?.length) items.push({ kind: 'info', label: 'arXiv HTML 안 씀', text: rej.join(' · ') });
    const n = items.length;
    const panel = h('div', { class: 'issues', hidden: true },
      n ? h('ul', {}, items.map((it) => h('li', { class: 'iss k-' + it.kind + (it.page || it.block ? ' jump' : ''),
        onclick: () => { if (it.block) this.select(it.block, 'issue'); else if (it.page) this.gotoPage(it.page, true); } },
      h('span', { class: 'iss-label' }, it.label), it.page ? h('span', { class: 'iss-page' }, it.page + '쪽') : null,
      h('span', { class: 'iss-text' }, it.text || '')))) : h('div', { class: 'muted' }, '찾은 문제가 없습니다.'));
    const counts = { issue: 0, fix: 0, warn: 0 };
    items.forEach((it) => { if (counts[it.kind] !== undefined) counts[it.kind]++; });
    const button = h('button', { class: 'btn small' + (counts.warn || counts.issue ? ' warn' : ''), 'aria-expanded': 'false',
      onclick: () => { panel.hidden = !panel.hidden; button.setAttribute('aria-expanded', String(!panel.hidden)); button.classList.toggle('on', !panel.hidden); } },
    '검사 ' + n + (n ? ' (문제 ' + counts.issue + ' · 고침 ' + counts.fix + ' · 경고 ' + counts.warn + ')' : ''));
    if (counts.warn || counts.issue) setTimeout(() => { panel.hidden = false; button.classList.add('on'); }, 0);
    return { panel, button };
  }

  select(id, from) {
    if (!id) return;
    this.contentEl.querySelectorAll('.blk.sel').forEach((x) => x.classList.remove('sel'));
    const el = document.getElementById('blk-' + id);
    this.sel = id;
    if (el) {
      el.classList.add('sel');
      if (from !== 'content') el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
    const found = this.pdf?.highlight(id, { scroll: from !== 'pdf' });
    if (from === 'content' && this.pdf && !found && this.hasBoxes()) {
      const pg = +(el?.dataset.page || 0);
      if (pg) this.pdf.scrollToPage(pg);
    }
  }

  gotoPage(n, both = false) {
    this.pdf?.scrollToPage(n);
    if (both || !this.pdf) document.getElementById('pm-' + n)?.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }

  onContentScroll() {
    if (!this.sync?.checked || !this.pdf) return;
    clearTimeout(this._cs);
    this._cs = setTimeout(() => {
      const top = this.contentEl.getBoundingClientRect().top + 40;
      const marks = [...this.contentEl.querySelectorAll('.blk[data-page]')];
      const first = marks.find((m) => m.getBoundingClientRect().bottom > top);
      const pg = first && +first.dataset.page;
      if (pg && pg !== this._syncPage) { this._syncPage = pg; this.pdf.scrollToPage(pg); }
    }, 120);
  }

  key(e) {
    if (e.target.closest('input,textarea,select') || e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === 'Escape') {
      this.root.querySelectorAll('details.menu[open]').forEach((m) => { m.open = false; });
      this.contentEl.querySelectorAll('.blk.sel').forEach((x) => x.classList.remove('sel'));
      this.pdf?.highlight(null, { scroll: false });
      this.sel = null;
    } else if ((e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'j' || e.key === 'k') && this.sel && this.mode === 'rendered') {
      const all = [...this.contentEl.querySelectorAll('.blk')];
      const i = all.findIndex((x) => x.dataset.id === this.sel);
      const nx = all[i + ((e.key === 'ArrowDown' || e.key === 'j') ? 1 : -1)];
      if (nx) { e.preventDefault(); this.select(nx.dataset.id, 'key'); }
    }
  }

  async getMd() {
    if (this.md === null) {
      const r = await fetch(this.base + '/files/paper.md');
      if (!r.ok) throw new Error('paper.md 없음');
      this.md = await r.text();
    }
    return this.md;
  }

  async copyMd() {
    try {
      const md = await this.getMd();
      await navigator.clipboard.writeText(md);
      toast('Markdown을 복사했습니다 (' + num(md.length) + '자)', 'ok');
    } catch (e) {
      toast('복사하지 못했습니다: ' + e.message, 'bad');
    }
  }

  async setMode(mode) {
    this.mode = mode;
    this.seg.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.mode === mode));
    let raw = this.root.querySelector('.raw-md');
    if (mode === 'raw') {
      if (!raw) {
        raw = h('pre', { class: 'raw-md', tabindex: '0' }, '불러오는 중…');
        this.contentEl.after(raw);
        try { raw.textContent = await this.getMd(); } catch (e) { raw.textContent = e.message; }
      }
      raw.hidden = false;
      this.contentEl.hidden = true;
    } else {
      if (raw) raw.hidden = true;
      this.contentEl.hidden = false;
    }
  }
}
