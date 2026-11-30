// document.json 블록 → HTML. Markdown 인라인(marked) + 수식(KaTeX) + 허용 목록 정화(sanitize).
import { marked } from './vendor/marked/marked.esm.js';
import katex from './vendor/katex/katex.mjs';

marked.setOptions({ gfm: true, breaks: false });

const ALLOWED = new Set(('TABLE THEAD TBODY TFOOT TR TD TH CAPTION COLGROUP COL B STRONG I EM U S SUB SUP BR SPAN P ' +
  'CODE PRE A IMG UL OL LI BLOCKQUOTE H1 H2 H3 H4 H5 H6 HR DEL INS SMALL MARK DIV DL DT DD').split(' '));
const DROP = new Set('SCRIPT STYLE IFRAME OBJECT EMBED LINK META FORM INPUT BUTTON TEXTAREA SELECT SVG MATH NOSCRIPT TEMPLATE'.split(' '));
const ATTRS = { TD: ['colspan', 'rowspan'], TH: ['colspan', 'rowspan'], A: ['href', 'title'], IMG: ['src', 'alt', 'title'], OL: ['start'] };

function safeUrl(u, kind) {
  u = (u || '').trim();
  if (/^https?:\/\//i.test(u)) return u;
  if (kind === 'a' && /^(mailto:|#)/i.test(u)) return u;
  if (u.startsWith('/api/')) return u;
  return null;
}

// 허용한 태그·속성만 남긴다(나머지 태그는 글만 남기고, 위험한 태그는 통째로 뺀다).
export function sanitize(html, { fileBase } = {}) {
  const t = document.createElement('template');
  t.innerHTML = html;
  const walk = (node) => {
    for (const el of [...node.children]) {
      const tag = el.tagName.toUpperCase();
      if (DROP.has(tag)) { el.remove(); continue; }
      walk(el);
      if (!ALLOWED.has(tag)) { el.replaceWith(...el.childNodes); continue; }
      const keep = ATTRS[tag] || [];
      for (const a of [...el.attributes]) if (!keep.includes(a.name.toLowerCase())) el.removeAttribute(a.name);
      if (tag === 'A') {
        const href = safeUrl(el.getAttribute('href'), 'a');
        if (href) { el.setAttribute('href', href); el.setAttribute('target', '_blank'); el.setAttribute('rel', 'noopener noreferrer'); }
        else el.removeAttribute('href');
      }
      if (tag === 'IMG') {
        let src = el.getAttribute('src') || '';
        if (fileBase && src && !/^[a-z]+:/i.test(src) && !src.startsWith('/')) src = fileBase + src.replace(/^\.\//, '');
        const ok = safeUrl(src, 'img');
        if (ok) { el.setAttribute('src', ok); el.setAttribute('loading', 'lazy'); } else el.remove();
      }
    }
  };
  walk(t.content);
  const div = document.createElement('div');
  div.append(t.content);
  return div.innerHTML;
}

// 수식을 자리표로 빼 두었다가(Markdown이 _ 나 * 를 먹지 않게) KaTeX로 그린다.
const MATH_RE = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<![\\$])\$(?!\s)((?:\\\$|[^$\n])+?)(?<!\s)\$(?!\d)/g;

export function tex(src, display) {
  try {
    return katex.renderToString(src, { displayMode: display, throwOnError: false, output: 'html', strict: 'ignore', trust: false });
  } catch (e) {
    const s = document.createElement('code');
    s.className = 'math-error';
    s.textContent = src;
    return s.outerHTML;
  }
}

function protect(text) {
  const maths = [];
  const out = text.replace(MATH_RE, (m, d1, d2, i1, i2) => {
    const display = d1 !== undefined || d2 !== undefined;
    maths.push(tex(d1 ?? d2 ?? i1 ?? i2, display));
    return 'MATHTOKEN' + (maths.length - 1) + 'X';
  });
  return [out, maths];
}

function restore(html, maths) {
  return html.replace(/MATHTOKEN(\d+)X/g, (m, i) => maths[+i] ?? m);
}

// 인라인 Markdown(+ HTML 조각, 수식)
export function inline(text, opts) {
  const [p, maths] = protect(text || '');
  return restore(sanitize(marked.parseInline(p), opts), maths);
}

// 블록 Markdown(파이프 표 등)
export function blockMd(text, opts) {
  const [p, maths] = protect(text || '');
  return restore(sanitize(marked.parse(p), opts), maths);
}

export function tableHtml(text, opts) {
  const s = (text || '').trim();
  if (s.startsWith('<')) {
    const [p, maths] = protect(s);
    return restore(sanitize(p, opts), maths);
  }
  return blockMd(s, opts);
}

export const TYPE_LABEL = {
  title: '제목', heading: '절 제목', paragraph: '문단', equation: '수식', table: '표', figure: '그림', code: '코드',
  caption: '캡션', footnote: '각주', references: '참고문헌', header: '머리글', footer: '바닥글', page_number: '쪽 번호', aside: '옆글',
};

// 블록 하나의 내용 HTML
export function renderBlock(b, ctx) {
  const opts = { fileBase: ctx.fileBase };
  const c = b.content || '';
  switch (b.type) {
    case 'title': return '<h1 class="doc-title">' + inline(c, opts) + '</h1>';
    case 'heading': {
      const lv = Math.min(Math.max((b.level || 2) + 0, 2), 5);
      return '<h' + lv + '>' + inline(c, opts) + '</h' + lv + '>';
    }
    case 'equation': return '<div class="eq">' + tex(c.replace(/^\$\$|\$\$$/g, ''), true) + '</div>';
    case 'table': return '<div class="tbl">' + tableHtml(c, opts) + '</div>';
    case 'figure': {
      if (!c) return '<div class="fig empty">그림</div>';
      const src = /^https?:/i.test(c) ? c : ctx.fileBase + c;
      const img = document.createElement('img');
      img.src = src; img.alt = b.label || '그림'; img.loading = 'lazy';
      return '<figure class="fig">' + img.outerHTML + '</figure>';
    }
    case 'caption': return '<div class="cap">' + inline(c, opts) + '</div>';
    case 'code': {
      const pre = document.createElement('pre');
      pre.textContent = c;
      return pre.outerHTML;
    }
    case 'footnote': return '<div class="fn">' + (b.label ? '<sup>' + escapeHtml(b.label) + '</sup> ' : '') + inline(c, opts) + '</div>';
    case 'references': return ctx.referencesHtml ? ctx.referencesHtml() : '<div class="refs-ptr">참고문헌</div>';
    default:
      // 목록(Office의 글머리표, LaTeX itemize/enumerate): 줄마다 '- ' 또는 '1. '이면 블록 Markdown으로
      if (/^\s*(?:[-*]|\d+\.)\s/.test(c) && c.includes('\n') && c.split('\n').every((l) => /^\s*(?:[-*]|\d+\.)\s|^\s{2,}\S/.test(l))) {
        return '<div class="list">' + blockMd(c, opts) + '</div>';
      }
      return '<p>' + inline(c, opts) + '</p>';
  }
}

export function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
}
