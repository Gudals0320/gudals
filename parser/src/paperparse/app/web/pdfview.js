// 원문 PDF 보기(pdf.js): 쪽을 보일 때 그리고, 블록 위치(bbox, 0–1)를 덧씌운다.
import * as pdfjsLib from './vendor/pdfjs/pdf.min.mjs';

pdfjsLib.GlobalWorkerOptions.workerSrc = '/static/vendor/pdfjs/pdf.worker.min.mjs';

export class PdfView {
  constructor(container, { onBoxClick, onPageChange } = {}) {
    this.el = container;
    this.onBoxClick = onBoxClick;
    this.onPageChange = onPageChange;
    this.pages = [];   // {num, wrap, canvas, overlay, rendered, width}
    this.boxes = new Map(); // block id → [box 요소]
    this.zoom = 1;
    this.pdf = null;
  }

  async open(url) {
    const task = pdfjsLib.getDocument({
      url, cMapUrl: '/static/vendor/pdfjs/cmaps/', cMapPacked: true,
      standardFontDataUrl: '/static/vendor/pdfjs/standard_fonts/', isEvalSupported: false,
    });
    this.pdf = await task.promise;
    this.el.textContent = '';
    this.inner = document.createElement('div');
    this.inner.className = 'pdf-pages';
    this.el.append(this.inner);
    const first = await this.pdf.getPage(1);
    const vp1 = first.getViewport({ scale: 1 });
    for (let n = 1; n <= this.pdf.numPages; n++) {
      const wrap = document.createElement('div');
      wrap.className = 'pdf-page';
      wrap.dataset.page = n;
      wrap.style.aspectRatio = vp1.width + ' / ' + vp1.height;
      const canvas = document.createElement('canvas');
      const overlay = document.createElement('div');
      overlay.className = 'pdf-overlay';
      const label = document.createElement('div');
      label.className = 'pdf-page-no';
      label.textContent = n + '쪽';
      wrap.append(canvas, overlay, label);
      this.inner.append(wrap);
      this.pages.push({ num: n, wrap, canvas, overlay, rendered: 0 });
    }
    this.io = new IntersectionObserver((ents) => {
      for (const e of ents) if (e.isIntersecting) this.render(+e.target.dataset.page);
    }, { root: this.el, rootMargin: '600px 0px' });
    this.pages.forEach((p) => this.io.observe(p.wrap));
    this.ro = new ResizeObserver(() => this.rerenderVisible());
    this.ro.observe(this.el);
    this.el.addEventListener('scroll', () => this.trackPage(), { passive: true });
    return this.pdf.numPages;
  }

  destroy() {
    this.io?.disconnect();
    this.ro?.disconnect();
    this.pdf?.destroy();
  }

  setZoom(z) {
    this.zoom = Math.min(3, Math.max(0.5, z));
    this.inner.style.width = (this.zoom * 100) + '%';
    this.rerenderVisible();
  }

  rerenderVisible() {
    clearTimeout(this._rt);
    this._rt = setTimeout(() => {
      for (const p of this.pages) {
        const w = p.wrap.clientWidth;
        if (p.rendered && Math.abs(w - p.rendered) > 40) { p.rendered = 0; if (this.isNear(p)) this.render(p.num); }
      }
    }, 200);
  }

  isNear(p) {
    const r = p.wrap.getBoundingClientRect(), v = this.el.getBoundingClientRect();
    return r.bottom > v.top - 600 && r.top < v.bottom + 600;
  }

  async render(n) {
    const p = this.pages[n - 1];
    if (!p || p.rendered || p.busy) return;
    p.busy = true;
    try {
      const page = await this.pdf.getPage(n);
      const w = p.wrap.clientWidth || 600;
      const vp0 = page.getViewport({ scale: 1 });
      p.wrap.style.aspectRatio = vp0.width + ' / ' + vp0.height;
      const scale = (w / vp0.width) * (window.devicePixelRatio || 1);
      const vp = page.getViewport({ scale });
      p.canvas.width = Math.floor(vp.width);
      p.canvas.height = Math.floor(vp.height);
      await page.render({ canvasContext: p.canvas.getContext('2d'), viewport: vp }).promise;
      p.rendered = w;
    } catch (e) {
      console.warn('pdf page', n, e);
    } finally {
      p.busy = false;
    }
  }

  // blocks: [{id, page, bbox, spans:[{page,bbox}], type}]
  setBlocks(blocks) {
    this.boxes.clear();
    for (const p of this.pages) p.overlay.textContent = '';
    for (const b of blocks) {
      const parts = (b.spans && b.spans.length) ? b.spans : [{ page: b.page, bbox: b.bbox }];
      for (const s of parts) {
        if (!s.page || !s.bbox) continue;
        const p = this.pages[s.page - 1];
        if (!p) continue;
        const [x0, y0, x1, y1] = s.bbox;
        const box = document.createElement('div');
        box.className = 'bbox t-' + b.type;
        box.style.left = (x0 * 100) + '%';
        box.style.top = (y0 * 100) + '%';
        box.style.width = ((x1 - x0) * 100) + '%';
        box.style.height = ((y1 - y0) * 100) + '%';
        box.dataset.id = b.id;
        box.title = b.title || '';
        box.addEventListener('click', (ev) => { ev.stopPropagation(); this.onBoxClick?.(b.id); });
        p.overlay.append(box);
        if (!this.boxes.has(b.id)) this.boxes.set(b.id, []);
        this.boxes.get(b.id).push(box);
      }
    }
  }

  highlight(id, { scroll = true } = {}) {
    this.el.querySelectorAll('.bbox.sel').forEach((x) => x.classList.remove('sel'));
    const bs = this.boxes.get(id) || [];
    bs.forEach((x) => x.classList.add('sel'));
    if (scroll && bs[0]) {
      const page = bs[0].closest('.pdf-page');
      const top = page.offsetTop + bs[0].offsetTop - this.el.clientHeight * 0.25;
      this.el.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
    }
    return bs.length > 0;
  }

  hover(id, on) {
    (this.boxes.get(id) || []).forEach((x) => x.classList.toggle('hov', on));
  }

  scrollToPage(n) {
    const p = this.pages[n - 1];
    if (p) this.el.scrollTo({ top: p.wrap.offsetTop - 8, behavior: 'smooth' });
  }

  trackPage() {
    clearTimeout(this._tp);
    this._tp = setTimeout(() => {
      const mid = this.el.scrollTop + this.el.clientHeight / 3;
      let cur = 1;
      for (const p of this.pages) if (p.wrap.offsetTop <= mid) cur = p.num;
      if (cur !== this.current) { this.current = cur; this.onPageChange?.(cur, this.pages.length); }
    }, 80);
  }
}
