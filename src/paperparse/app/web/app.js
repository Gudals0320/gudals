// paperparse 앱: 화면 넷(변환, 대기열, 결과 보기, 서재). 빌드 없이 ES 모듈로.
import { h, api, toast, confirmDialog, errorView, errorText, when, fullDate, num, duration,
  ROUTE_LABEL, STATUS_LABEL, DOC_STATUS } from './ui.js';
import { DocView } from './docview.js';

const view = document.getElementById('view');
const state = { formats: null, settings: {}, jobs: [], sources: new Map(), highlight: null, current: null, health: null };

// 길잡이(#/, #/queue, #/doc/<id>, #/library) -----------------------------------------
function route() {
  const hash = location.hash.replace(/^#/, '') || '/';
  const [, a, b] = hash.split('/');
  state.current?.destroy?.();
  state.current = null;
  document.querySelectorAll('.tabs a').forEach((x) => x.classList.toggle('on', x.dataset.tab === (a || 'home') ||
    (a === 'doc' && x.dataset.tab === 'library')));
  view.textContent = '';
  view.className = 'view';
  if (!a) return homeView();
  if (a === 'queue') return queueView(b);
  if (a === 'library') return libraryView();
  if (a === 'doc' && b) { view.className = 'view wide'; state.current = new DocView(view, decodeURIComponent(b)); return state.current.load(); }
  view.append(h('div', { class: 'empty' }, '없는 화면입니다. ', h('a', { href: '#/' }, '처음으로')));
}
window.addEventListener('hashchange', route);

// 상태(머리줄) --------------------------------------------------------------------
async function pollHealth() {
  const btn = document.getElementById('status-btn');
  try {
    const hl = await api('/api/health');
    state.health = hl;
    const q = hl.queue || {};
    const active = (q.queued || 0) + (q.running || 0);
    const badge = document.getElementById('queue-badge');
    badge.hidden = !active;
    badge.textContent = active;
    const bits = [];
    if (!hl.mineru.found) bits.push('MinerU 없음');
    if (!hl.pandoc.found) bits.push('pandoc 없음');
    btn.className = 'status ' + (bits.length ? 'warn' : hl.gpu.locked ? 'busy' : 'ok');
    btn.textContent = bits.length ? bits.join(' · ') : hl.gpu.locked ? 'GPU 사용 중' : '준비됨';
    btn.title = 'paperparse ' + hl.version + '\n데이터: ' + hl.home + '\nMinerU: ' + (hl.mineru.found ? hl.mineru.path : '찾지 못함') +
      '\npandoc: ' + (hl.pandoc.path || '찾지 못함') + '\nGPU: ' + (hl.gpu.locked ? '사용 중' + (hl.gpu.holder ? ' (pid ' + hl.gpu.holder.pid + ')' : '') : '비어 있음');
    document.body.classList.remove('offline');
  } catch (e) {
    btn.className = 'status bad';
    btn.textContent = '서버 연결 끊김';
    btn.title = errorText(e);
    document.body.classList.add('offline');
  }
}
setInterval(pollHealth, 5000);

document.getElementById('status-btn').addEventListener('click', () => {
  const hl = state.health;
  if (!hl) return;
  const row = (k, v, ok) => h('tr', {}, h('th', {}, k), h('td', { class: ok === false ? 'bad' : '' }, v));
  const dlg = document.getElementById('dialog');
  dlg.textContent = '';
  dlg.append(h('div', { class: 'dlg' }, h('h3', {}, '상태'),
    h('table', { class: 'kv' },
      row('판', 'paperparse ' + hl.version + ' · Python ' + hl.python),
      row('데이터 폴더', hl.home),
      row('MinerU', hl.mineru.found ? hl.mineru.path : '찾지 못함 (PAPERPARSE_MINERU)', hl.mineru.found),
      row('pandoc', hl.pandoc.found ? hl.pandoc.path : '찾지 못함 (arXiv HTML 변환에 필요)', hl.pandoc.found),
      row('GPU', hl.gpu.locked ? '사용 중' + (hl.gpu.holder ? ' — pid ' + hl.gpu.holder.pid + ' ' + (hl.gpu.holder.what || '') : '') : '비어 있음'),
      row('대기열', '대기 ' + hl.queue.queued + ' · 진행 ' + hl.queue.running + ' · 완료 ' + hl.queue.done + ' · 실패 ' + hl.queue.failed)),
    h('div', { class: 'dlg-actions' }, h('button', { class: 'btn primary', onclick: () => dlg.close() }, '닫기'))));
  dlg.showModal();
});

document.getElementById('shutdown-btn').addEventListener('click', async () => {
  const running = (state.health?.queue?.running || 0) + (state.health?.queue?.queued || 0);
  const ok = await confirmDialog({
    title: '앱을 끌까요?',
    body: running ? '진행 중이거나 기다리는 작업이 ' + running + '개 있습니다. 끄면 진행 중인 작업은 중단되고, 다음에 켤 때 다시 실행할 수 있습니다.'
      : '서버를 끕니다. 다시 쓰려면 launch.vbs를 두 번 누르세요.',
    ok: '끄기', danger: true,
  });
  if (!ok) return;
  try { await api('/api/shutdown', { method: 'POST' }); } catch (e) { /* 이미 꺼졌을 수 있다 */ }
  document.body.classList.add('offline');
  view.textContent = '';
  view.append(h('div', { class: 'shutdown' }, h('h2', {}, '앱을 껐습니다'), h('p', {}, '이 창은 닫아도 됩니다. 다시 쓰려면 launch.vbs를 두 번 누르세요.')));
});

// 변환(처음 화면) -----------------------------------------------------------------
async function loadFormats() {
  if (!state.formats) {
    const [f, s] = await Promise.all([api('/api/formats'), api('/api/settings').catch(() => ({ settings: {} }))]);
    state.formats = f;
    state.settings = s.settings || {};
  }
  return state.formats;
}

// 받는 입력(GET /api/inputs의 확장자). 서버가 답하지 않으면 PDF·zip만
let inputsCache = null;
async function loadInputs() {
  if (!inputsCache) {
    try { inputsCache = await api('/api/inputs'); } catch { inputsCache = { accept: ['.pdf', '.zip'], importers: [] }; }
  }
  return inputsCache;
}
const FTYPE = [[/\.pdf$/i, 'pdf', 'PDF'], [/\.zip$/i, 'zip', 'ZIP'], [/\.docx$/i, 'doc', 'DOCX'], [/\.pptx$/i, 'doc', 'PPTX'],
  [/\.xlsx$/i, 'doc', 'XLSX'], [/\.(png|jpe?g|tiff?|webp|bmp|gif)$/i, 'img', 'IMG'], [/\.(tex|ltx|latex)$/i, 'tex', 'TEX'],
  [/\.(tar\.gz|tgz|tar|gz)$/i, 'tex', 'TGZ']];
function ftype(name) { return (FTYPE.find(([re]) => re.test(name)) || [null, 'pdf', '?']).slice(1); }

const SOURCE_HELP = {
  auto: '자동: arXiv 논문이면 arXiv HTML(원본 LaTeX 수식)을 먼저 쓰고, 안 되면 arXiv LaTeX 원본, 그다음 PDF를 MinerU로 읽습니다.',
  arxiv: 'arXiv HTML만: HTML이 없으면 실패로 남깁니다(GPU를 쓰지 않음).',
  latex: 'arXiv LaTeX 원본만: 저자가 올린 LaTeX를 pandoc으로 바꿉니다(GPU를 쓰지 않음). 없으면 실패로 남깁니다.',
  pdf: 'PDF만: 항상 MinerU(GPU)로 PDF를 읽습니다. 원문 위치(쪽·좌표)가 필요할 때.',
};

async function homeView() {
  const files = [];
  const [fmt, inp] = await Promise.all([loadFormats(), loadInputs()]);
  const accept = inp.accept || ['.pdf', '.zip'];
  const saved = state.settings.home_options || {};
  const chosen = new Set(saved.formats || fmt.default);

  const list = h('ul', { class: 'file-list' });
  const input = h('input', { type: 'file', accept: accept.join(','), multiple: true, hidden: true,
    onchange: () => { addFiles(input.files); input.value = ''; } });
  const drop = h('div', { class: 'drop', tabindex: '0', role: 'button', 'aria-label': 'PDF 파일 고르기',
    onclick: () => input.click(), onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } } },
    h('div', { class: 'drop-icon', html: '<svg viewBox="0 0 24 24" width="40" height="40" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M12 18v-6M9 15l3-3 3 3"/></svg>' }),
    h('div', { class: 'drop-title' }, 'PDF를 여기에 끌어다 놓거나 눌러서 고르세요'),
    h('div', { class: 'drop-sub' }, '여러 개를 한 번에 넣을 수 있습니다 · Word·PowerPoint·Excel, 그림(스캔·사진), LaTeX 원본(.tex·zip·tar.gz), MinerU 결과 zip도 받습니다'), input);
  ['dragenter', 'dragover'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => addFiles(e.dataTransfer.files));

  const arxiv = h('textarea', { class: 'arxiv', rows: 3, placeholder: '예: 1512.03385  또는  https://arxiv.org/abs/2611.22461\n줄마다 하나씩', oninput: refresh, spellcheck: 'false' });
  const err = h('div', { class: 'form-err', 'aria-live': 'polite' });

  function addFiles(fl) {
    for (const f of fl) {
      const low = f.name.toLowerCase();
      const ok = accept.some((ext) => low.endsWith(ext));
      if (!ok) { toast(f.name + ': 받지 않는 형식이라 뺐습니다 (' + accept.join(' ') + ')', 'warn'); continue; }
      if (files.some((x) => x.name === f.name && x.size === f.size)) continue;
      files.push(f);
    }
    refresh();
  }
  function refresh() {
    list.textContent = '';
    files.forEach((f, i) => list.append(h('li', {},
      h('span', { class: 'ftype ' + ftype(f.name)[0] }, ftype(f.name)[1]),
      h('span', { class: 'fname', title: f.name }, f.name),
      h('span', { class: 'fsize' }, (f.size / 1048576).toFixed(1) + ' MB'),
      h('button', { class: 'icon-btn', title: '빼기', 'aria-label': f.name + ' 빼기', onclick: () => { files.splice(i, 1); refresh(); } }, '×'))));
    const ids = arxiv.value.split(/[\s,]+/).filter(Boolean);
    // 같은 이름의 PDF와 MinerU zip은 한 문서(zip을 원문 PDF와 짝지어 다시 만든다)
    const zipStems = new Set(files.filter((f) => /\.zip$/i.test(f.name)).map((f) => f.name.replace(/\.zip$/i, '')));
    const n = files.filter((f) => !(/\.pdf$/i.test(f.name) && zipStems.has(f.name.replace(/\.pdf$/i, '')))).length + ids.length;
    go.disabled = !n;
    go.textContent = n ? '변환 시작 (' + n + '편)' : '변환 시작';
  }

  const fmtBoxes = fmt.formats.map((f) => h('label', { class: 'check card-check' },
    h('input', { type: 'checkbox', name: 'formats', value: f.name, checked: chosen.has(f.name) }),
    h('span', { class: 'cc-body' }, h('span', { class: 'cc-title' }, f.label, f.extension ? h('span', { class: 'ext' }, f.extension) : null),
      f.description ? h('span', { class: 'cc-desc' }, f.description) : null)));

  const sourceSel = h('select', { name: 'source' }, ['auto', 'arxiv', 'latex', 'pdf'].map((v) =>
    h('option', { value: v, selected: (saved.source || 'auto') === v }, { auto: '자동 (arXiv HTML 먼저)', arxiv: 'arXiv HTML만', latex: 'arXiv LaTeX 원본만', pdf: 'PDF만 (MinerU)' }[v])));
  const sourceHelp = h('div', { class: 'help' }, SOURCE_HELP[sourceSel.value]);
  sourceSel.addEventListener('change', () => { sourceHelp.textContent = SOURCE_HELP[sourceSel.value]; });
  const ocrSel = h('select', { name: 'ocr_mode' }, ['auto', 'txt', 'ocr'].map((v) =>
    h('option', { value: v, selected: (saved.ocr_mode || 'auto') === v }, { auto: '자동', txt: '글자층(txt)', ocr: 'OCR (스캔본)' }[v])));
  const fix = h('input', { type: 'checkbox', name: 'fix', checked: saved.fix !== false });
  const fetchPdf = h('input', { type: 'checkbox', name: 'fetch_pdf', checked: saved.fetch_pdf !== false });

  const go = h('button', { class: 'btn primary big', disabled: true, onclick: submit }, '변환 시작');

  async function submit() {
    err.textContent = '';
    const fd = new FormData();
    files.forEach((f) => fd.append('files', f, f.name));
    fd.append('arxiv', arxiv.value);
    const formats = [...document.querySelectorAll('input[name=formats]:checked')].map((x) => x.value);
    if (!formats.length) { err.append(errorView({ code: 'invalid_option', message: '출력 형식을 하나 이상 고르세요' })); return; }
    const opts = { formats, source: sourceSel.value, ocr_mode: ocrSel.value, fix: fix.checked, fetch_pdf: fetchPdf.checked };
    fd.append('formats', formats.join(','));
    fd.append('source', opts.source); fd.append('ocr_mode', opts.ocr_mode);
    fd.append('fix', String(opts.fix)); fd.append('fetch_pdf', String(opts.fetch_pdf));
    go.disabled = true; go.textContent = '올리는 중…';
    try {
      const job = await api('/api/jobs', { method: 'POST', body: fd });
      api('/api/settings', { method: 'PUT', json: { home_options: opts } }).then((s) => { state.settings = s.settings; }).catch(() => {});
      toast('작업을 대기열에 넣었습니다', 'ok');
      state.highlight = job.id;
      location.hash = '#/queue/' + job.id;
    } catch (e) {
      err.append(errorView(e));
      refresh();
    }
  }

  view.append(
    h('section', { class: 'hero' }, h('h1', {}, '논문을 Markdown으로'),
      h('p', {}, 'PDF나 arXiv 논문을 AI가 읽기 좋은 Markdown으로 바꿉니다. 수식은 LaTeX 그대로, 표·그림·참고문헌은 따로 정리합니다.')),
    h('div', { class: 'card' },
      drop, list,
      h('div', { class: 'or' }, h('span', {}, '또는 arXiv 논문')),
      arxiv,
      h('h3', { class: 'sec' }, '출력 형식'),
      h('div', { class: 'fmt-grid' }, fmtBoxes),
      h('details', { class: 'adv', open: !!saved.advanced_open, ontoggle: (e) => { saved.advanced_open = e.target.open; } },
        h('summary', {}, '고급 선택'),
        h('div', { class: 'adv-grid' },
          h('label', { class: 'field' }, h('span', {}, '읽는 경로'), sourceSel, sourceHelp),
          h('label', { class: 'field' }, h('span', {}, 'MinerU OCR 모드'), ocrSel,
            h('div', { class: 'help' }, '자동이 보통 맞습니다. 스캔한 옛 논문은 OCR을 고르세요.')),
          h('label', { class: 'check' }, fix, h('span', {}, '깨진 표·반복·글자 누락을 찾으면 그 쪽만 다시 읽기 (GPU를 더 씁니다)')),
          h('label', { class: 'check' }, fetchPdf, h('span', {}, 'arXiv 논문의 원문 PDF도 받아 두기 (결과 화면에서 나란히 보기)')))),
      err,
      h('div', { class: 'actions' }, go)),
    h('p', { class: 'foot-note' }, 'GPU(MinerU)는 한 번에 한 작업만 씁니다. arXiv HTML로 끝나는 논문은 GPU를 쓰지 않습니다.'));
  refresh();
}

// 대기열 --------------------------------------------------------------------------
function jobTitle(job) {
  const names = job.inputs.map((i) => i.name || i.value);
  return names.length > 2 ? names.slice(0, 2).join(', ') + ' 외 ' + (names.length - 2) + '개' : names.join(', ');
}

function inputKind(i) {
  return { pdf: 'PDF', arxiv: 'arXiv', mineru_zip: 'MinerU zip', office: 'Office', image: '그림', latex: 'LaTeX' }[i.kind] || i.kind;
}

function jobCard(job) {
  const p = job.progress || {};
  const st = job.cancel_requested && job.status === 'running' ? 'cancelling' : job.status;
  const active = job.status === 'queued' || job.status === 'running';
  const bar = h('div', { class: 'bar' + (job.status === 'running' && p.indeterminate ? ' indet' : '') },
    h('div', { class: 'fill', style: { width: (job.status === 'done' ? 100 : job.status === 'queued' ? 0 : (p.percent || 0)) + '%' } }));
  const docs = (p.docs && p.docs.length ? p.docs : (job.result?.docs || []));
  const resultDocs = new Map((job.result?.docs || []).map((d) => [d.slug, d]));
  const actions = h('div', { class: 'job-actions' },
    active ? h('button', { class: 'btn', disabled: st === 'cancelling', onclick: () => cancelJob(job) }, st === 'cancelling' ? '취소 중…' : '취소') : null,
    !active ? h('button', { class: 'btn', onclick: () => rerunJob(job) }, '다시 실행') : null,
    !active ? h('button', { class: 'btn ghost', title: '목록에서 지우기(결과 문서는 서재에 남습니다)', onclick: () => deleteJob(job) }, '지우기') : null);
  const stageLine = job.status === 'running'
    ? h('div', { class: 'stage' }, h('b', {}, p.label || p.stage || '진행 중'), p.message ? ' · ' + p.message : '',
      p.gpu_wait ? h('span', { class: 'pill warn' }, 'GPU 대기') : null)
    : job.status === 'queued' ? h('div', { class: 'stage muted' }, '앞의 작업이 끝나면 시작합니다')
      : h('div', { class: 'stage muted' }, STATUS_LABEL[job.status] + (job.started ? ' · ' + duration(job.started, job.finished) : ''));
  const docRows = docs.length ? h('ul', { class: 'doc-rows' }, docs.map((d) => {
    const r = resultDocs.get(d.slug) || d;
    const status = r.status || d.status;
    return h('li', { class: 'doc-row s-' + status },
      h('span', { class: 'dot', title: DOC_STATUS[status] || status }),
      h('span', { class: 'doc-name', title: d.input || '' }, r.title || d.slug),
      r.pages ? h('span', { class: 'muted' }, r.pages + '쪽') : null,
      r.route ? h('span', { class: 'pill' }, ROUTE_LABEL[r.route] || r.route) : null,
      r.tokens?.paper ? h('span', { class: 'muted' }, num(r.tokens.paper) + ' 토큰') : null,
      r.counts?.warnings ? h('span', { class: 'pill warn' }, '경고 ' + r.counts.warnings) : null,
      r.doc_id ? h('a', { class: 'btn small primary', href: '#/doc/' + r.doc_id }, '결과 보기') : null,
      status === 'failed' && r.error ? errorView(r.error, { compact: true }) : null);
  })) : h('ul', { class: 'doc-rows' }, job.inputs.map((i) => h('li', { class: 'doc-row s-pending' },
    h('span', { class: 'dot' }), h('span', { class: 'doc-name' }, i.name || i.value), h('span', { class: 'pill' }, inputKind(i)))));
  const docErr = docs.some((d) => (resultDocs.get(d.slug) || d).error);  // 문서 줄에 이미 보인 오류는 되풀이하지 않는다
  const showErr = job.error && job.status !== 'cancelled' && job.error.code !== 'partial' && !docErr;
  return h('article', { class: 'job s-' + st + (state.highlight === job.id ? ' flash' : ''), id: 'job-' + job.id, 'data-id': job.id },
    h('div', { class: 'job-head' },
      h('span', { class: 'badge-st s-' + st }, st === 'cancelling' ? '취소 중' : STATUS_LABEL[job.status]),
      h('span', { class: 'job-title' }, jobTitle(job)),
      h('span', { class: 'muted', title: fullDate(job.created) }, when(job.created)),
      h('span', { class: 'spacer' }), actions),
    job.status === 'running' || job.status === 'queued' ? bar : null,
    stageLine,
    docRows,
    showErr ? errorView(job.error) : null,
    job.error?.code === 'partial' ? errorView(job.error, { compact: true }) : null,
    job.rerun_of ? h('div', { class: 'muted small' }, '다시 실행한 작업') : null);
}

async function cancelJob(job) {
  try {
    const j = await api('/api/jobs/' + job.id + '/cancel', { method: 'POST' });
    toast(j.status === 'cancelled' ? '취소했습니다' : '취소를 요청했습니다. 지금 단계가 끝나면 멈춥니다(MinerU가 도는 중이면 그 뒤)');
  }
  catch (e) { toast(e.message, 'bad'); }
  refreshQueue();
}
async function rerunJob(job) {
  try { const j = await api('/api/jobs/' + job.id + '/rerun', { method: 'POST' }); state.highlight = j.id; toast('다시 실행합니다', 'ok'); }
  catch (e) { toast((errorText(e) || e.message), 'bad'); }
  refreshQueue();
}
async function deleteJob(job) {
  try { await api('/api/jobs/' + job.id, { method: 'DELETE' }); } catch (e) { toast(e.message, 'bad'); }
  refreshQueue();
}

let queueTimer = null;
async function refreshQueue() {
  const box = document.getElementById('jobs');
  if (!box) return;
  try {
    const data = await api('/api/jobs?limit=100');
    state.jobs = data.jobs;
    renderJobs(box);
    for (const j of data.jobs) if (j.status === 'queued' || j.status === 'running') watchJob(j.id);
  } catch (e) {
    box.textContent = '';
    box.append(errorView(e));
  }
}

function renderJobs(box) {
  box.textContent = '';
  if (!state.jobs.length) {
    box.append(h('div', { class: 'empty' }, h('p', {}, '아직 작업이 없습니다.'), h('a', { class: 'btn primary', href: '#/' }, 'PDF 넣으러 가기')));
    return;
  }
  // 진행 중인 것 먼저, 대기는 들어온 차례대로
  const active = state.jobs.filter((j) => j.status === 'queued' || j.status === 'running')
    .sort((a, b) => (a.status === 'running' ? 0 : 1) - (b.status === 'running' ? 0 : 1) || a.created.localeCompare(b.created));
  const done = state.jobs.filter((j) => !(j.status === 'queued' || j.status === 'running'));
  if (active.length) box.append(h('h3', { class: 'sec' }, '진행 중 · 대기 (' + active.length + ')'), ...active.map((j) => jobCard(j)));
  if (done.length) box.append(h('h3', { class: 'sec' }, '끝난 작업 (' + done.length + ')'), ...done.map((j) => jobCard(j)));
  if (state.highlight) {
    const el = document.getElementById('job-' + state.highlight);
    if (el && !el.dataset.scrolled) { el.scrollIntoView({ block: 'center' }); el.dataset.scrolled = '1'; }
  }
}

function updateJob(job) {
  const i = state.jobs.findIndex((j) => j.id === job.id);
  if (i >= 0) state.jobs[i] = job; else state.jobs.unshift(job);
  const el = document.getElementById('job-' + job.id);
  if (el) el.replaceWith(jobCard(job));
}

// 진행 알림(SSE). 작업마다 하나, 끝나면 닫는다.
function watchJob(id) {
  if (state.sources.has(id)) return;
  const es = new EventSource('/api/jobs/' + id + '/events');
  state.sources.set(id, es);
  es.addEventListener('job', (e) => updateJob(JSON.parse(e.data)));
  es.addEventListener('progress', (e) => {
    const ev = JSON.parse(e.data);
    const job = state.jobs.find((j) => j.id === id);
    if (!job) return;
    updateJob({ ...job, status: 'running', progress: ev.progress });
  });
  es.addEventListener('end', (e) => {
    const ev = JSON.parse(e.data);
    es.close();
    state.sources.delete(id);
    if (ev.job) {
      updateJob(ev.job);
      const n = ev.job.result?.docs?.filter((d) => d.status === 'ok').length || 0;
      if (ev.job.status === 'done') toast('변환 완료: ' + jobTitle(ev.job) + (n ? ' (' + n + '편)' : ''), 'ok', 5000);
      else if (ev.job.status === 'failed') toast('변환 실패: ' + jobTitle(ev.job), 'bad', 6000);
    }
    pollHealth();
    if (location.hash.startsWith('#/queue')) setTimeout(refreshQueue, 300);
  });
}

function queueView(focus) {
  if (focus) state.highlight = focus;
  view.append(h('div', { class: 'page-head' }, h('h2', {}, '대기열'),
    h('span', { class: 'muted' }, '작업은 들어온 차례로 하나씩 돕니다. 창을 닫아도 서버에서 계속됩니다.')),
  h('div', { id: 'jobs', class: 'jobs' }, h('div', { class: 'loading' }, '불러오는 중…')));
  refreshQueue();
  clearInterval(queueTimer);
  queueTimer = setInterval(() => { if (location.hash.startsWith('#/queue')) refreshQueue(); else clearInterval(queueTimer); }, 4000);
}

// 서재 ----------------------------------------------------------------------------
async function libraryView() {
  const tbody = h('tbody');
  const search = h('input', { type: 'search', class: 'search', placeholder: '제목으로 거르기', title: '본문 검색은 다음 판에서 들어옵니다', 'aria-label': '서재 거르기' });
  const count = h('span', { class: 'muted' });
  view.append(h('div', { class: 'page-head' }, h('h2', {}, '서재'), count, h('span', { class: 'spacer' }), search),
    h('div', { class: 'card flush' }, h('table', { class: 'lib' },
      h('thead', {}, h('tr', {}, h('th', {}, '제목'), h('th', { class: 'num' }, '쪽'), h('th', {}, '경로'),
        h('th', { class: 'num' }, '토큰'), h('th', {}, '날짜'), h('th', { class: 'act' }, ''))), tbody)));
  let docs = [];
  const render = () => {
    const q = search.value.trim().toLowerCase();
    const shown = docs.filter((d) => !q || (d.title || '').toLowerCase().includes(q) || d.slug.toLowerCase().includes(q));
    count.textContent = docs.length ? '문서 ' + docs.length + '개' : '';
    tbody.textContent = '';
    if (!docs.length) {
      tbody.append(h('tr', {}, h('td', { colspan: 6, class: 'empty' }, '아직 변환한 문서가 없습니다. ', h('a', { href: '#/' }, 'PDF 넣기'))));
      return;
    }
    for (const d of shown) {
      tbody.append(h('tr', { class: 'clickable', onclick: (e) => { if (!e.target.closest('button,a')) location.hash = '#/doc/' + d.id; } },
        h('td', { class: 'title' }, h('a', { href: '#/doc/' + d.id }, d.title || d.slug), h('div', { class: 'muted small' }, d.slug),
          d.counts?.warnings ? h('span', { class: 'pill warn' }, '경고 ' + d.counts.warnings) : null),
        h('td', { class: 'num' }, d.pages ?? '—'),
        h('td', {}, h('span', { class: 'pill' }, ROUTE_LABEL[d.route] || d.route || '')),
        h('td', { class: 'num' }, num(d.tokens?.paper)),
        h('td', { class: 'date', title: '만든 날 ' + fullDate(d.created) + (d.updated ? '\n고친 날 ' + fullDate(d.updated) : '') }, when(d.updated || d.created)),
        h('td', { class: 'act' },
          h('button', { class: 'btn small', title: d.source?.mineru_zip ? '남겨 둔 MinerU 결과로 다시 만듭니다(GPU 없이)' : '원래 입력으로 다시 변환합니다',
            onclick: () => rerunDoc(d) }, '다시 만들기'),
          h('button', { class: 'btn small ghost danger-text', onclick: () => deleteDoc(d) }, '지우기'))));
    }
  };
  search.addEventListener('input', render);
  try { docs = (await api('/api/docs')).docs; } catch (e) { view.append(errorView(e)); }
  render();
  async function deleteDoc(d) {
    if (!await confirmDialog({ title: '문서를 지울까요?', body: '"' + (d.title || d.slug) + '"의 변환 결과와 원문 사본을 지웁니다. 되돌릴 수 없습니다.', ok: '지우기', danger: true })) return;
    try { await api('/api/docs/' + d.id, { method: 'DELETE' }); docs = docs.filter((x) => x.id !== d.id); render(); toast('지웠습니다'); }
    catch (e) { toast(errorText(e) || e.message, 'bad'); }
  }
}

export async function rerunDoc(d) {
  try {
    const j = await api('/api/docs/' + d.id + '/rerun', { method: 'POST', json: {} });
    state.highlight = j.id;
    toast('다시 만들기를 대기열에 넣었습니다', 'ok');
    location.hash = '#/queue/' + j.id;
  } catch (e) { toast(errorText(e) || e.message, 'bad'); }
}
window.paperparseRerunDoc = rerunDoc;

pollHealth();
route();
