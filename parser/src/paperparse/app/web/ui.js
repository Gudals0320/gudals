// 작은 도우미: DOM 만들기, API 부르기, 알림, 대화상자, 날짜·숫자, 오류 문장.

export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v === null || v === undefined) continue;
    if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2), v);
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  for (const c of kids.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

export class ApiError extends Error {
  constructor(status, err) {
    super(err?.message || ('HTTP ' + status));
    this.status = status;
    this.code = err?.code || 'http_' + status;
    this.detail = err?.detail;
  }
}

export async function api(path, { method = 'GET', json, body, signal } = {}) {
  const opt = { method, signal, headers: {} };
  if (json !== undefined) { opt.body = JSON.stringify(json); opt.headers['Content-Type'] = 'application/json'; }
  else if (body !== undefined) opt.body = body;
  let r;
  try { r = await fetch(path, opt); }
  catch (e) { throw new ApiError(0, { code: 'offline', message: '서버에 연결할 수 없다' }); }
  const ct = r.headers.get('content-type') || '';
  const data = ct.includes('json') ? await r.json() : await r.text();
  if (!r.ok) throw new ApiError(r.status, data && data.error ? data.error : { message: String(data).slice(0, 200) });
  return data;
}

// 오류 code → 사람이 읽는 문장(무엇을 하면 되는지)
const ERROR_TEXT = {
  input_not_found: '입력 파일을 찾을 수 없습니다. 파일이 옮겨졌거나 지워졌는지 확인하세요.',
  unsupported_input: '이 입력은 변환할 수 없습니다. PDF 파일, MinerU 결과 zip, arXiv ID/주소만 받습니다.',
  invalid_option: '선택한 옵션이 올바르지 않습니다.',
  unknown_component: '없는 출력 형식이나 처리기를 골랐습니다.',
  mineru_failed: 'MinerU(PDF 읽기)가 실패했습니다. GPU 메모리가 모자라거나 설치에 문제가 있을 수 있습니다. 잠시 뒤 다시 실행해 보세요.',
  mineru_output_invalid: 'MinerU 결과가 비었거나 형식이 맞지 않습니다.',
  arxiv_unavailable: 'arXiv에서 이 논문의 HTML을 쓸 수 없습니다. 경로를 "자동"으로 두면 PDF로 다시 읽습니다.',
  arxiv_conversion_failed: 'arXiv HTML을 바꾸다 실패했습니다.',
  pandoc_missing: 'pandoc이 설치되어 있지 않습니다(arXiv HTML 변환에 필요).',
  schema_unsupported: '이 문서 파일(document.json)은 지원하지 않는 판입니다.',
  interrupted: '앱이 꺼져서 작업이 중단되었습니다. 다시 실행할 수 있습니다.',
  cancelled: '취소한 작업입니다.',
  partial: '일부 문서만 변환되었습니다. 실패한 문서의 까닭을 확인하세요.',
  internal_error: '예상하지 못한 오류입니다. 같은 일이 반복되면 기록과 함께 알려 주세요.',
  no_input: 'PDF 파일이나 arXiv ID를 하나 이상 넣어 주세요.',
  upload_too_large: '파일이 너무 큽니다(512MB까지).',
  input_missing: '원래 입력 파일이 남아 있지 않아 다시 실행할 수 없습니다.',
  offline: '서버에 연결할 수 없습니다. 앱이 꺼졌다면 launch.vbs로 다시 켜세요.',
  job_finished: '이미 끝난 작업입니다.',
  job_active: '아직 진행 중인 작업입니다.',
  no_pdf: '원문 PDF가 없습니다.',
  doc_busy: '이 문서를 다시 만드는 작업이 진행 중입니다.',
  no_query: '찾을 낱말을 넣어 주세요.',
  invalid_query: '검색어를 읽을 수 없습니다. 낱말이나 "구절"로 찾아 보세요.',
  lookups_disabled: '네트워크 조회가 꺼져 있습니다. 설정에서 켜면 Crossref로 DOI를 찾습니다.',
  no_document_json: '이 문서에는 document.json이 없어 참고문헌을 고칠 수 없습니다. 문서 JSON을 넣어 다시 만드세요.',
  watch_not_found: '그 감시 폴더가 없습니다(이미 뺐을 수 있습니다).',
};

export function errorText(err) {
  if (!err) return '';
  return ERROR_TEXT[err.code] || '';
}

export function errorView(err, { compact = false } = {}) {
  if (!err) return null;
  const human = errorText(err);
  return h('div', { class: 'err' + (compact ? ' compact' : '') },
    h('div', { class: 'err-head' }, h('span', { class: 'err-code' }, err.code || 'error'), h('span', {}, human || err.message)),
    human && err.message && err.message !== human ? h('div', { class: 'err-msg' }, err.message) : null);
}

export function toast(msg, kind = 'info', ms = 3200) {
  const box = document.getElementById('toasts');
  const t = h('div', { class: 'toast ' + kind, role: 'status' }, msg);
  box.append(t);
  setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 300); }, ms);
}

// 확인 대화상자(브라우저 confirm 대신)
export function confirmDialog({ title, body, ok = '확인', cancel = '취소', danger = false }) {
  return new Promise((resolve) => {
    const dlg = document.getElementById('dialog');
    dlg.textContent = '';
    const done = (v) => { dlg.close(); resolve(v); };
    dlg.append(h('form', { method: 'dialog', class: 'dlg', onsubmit: (e) => { e.preventDefault(); done(true); } },
      h('h3', {}, title),
      body ? h('p', {}, body) : null,
      h('div', { class: 'dlg-actions' },
        h('button', { type: 'button', class: 'btn', onclick: () => done(false) }, cancel),
        h('button', { type: 'submit', class: 'btn ' + (danger ? 'danger' : 'primary'), autofocus: true }, ok))));
    dlg.onclose = () => resolve(false);
    dlg.showModal();
  });
}

const fmtDate = new Intl.DateTimeFormat('ko-KR', { dateStyle: 'medium', timeStyle: 'short' });
export function when(iso) {
  if (!iso) return '';
  const d = new Date(iso), s = (Date.now() - d) / 1000;
  if (s < 45) return '방금';
  if (s < 3600) return Math.round(s / 60) + '분 전';
  if (s < 86400 && new Date().toDateString() === d.toDateString()) return Math.round(s / 3600) + '시간 전';
  return fmtDate.format(d);
}
export function fullDate(iso) { return iso ? fmtDate.format(new Date(iso)) : ''; }
export function num(n) { return n === null || n === undefined ? '—' : Number(n).toLocaleString('ko-KR'); }
export function bytes(n) {
  if (n < 1024) return n + ' B';
  if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
  return (n / 1048576).toFixed(1) + ' MB';
}
export function duration(a, b) {
  if (!a) return '';
  const s = Math.max(0, ((b ? new Date(b) : new Date()) - new Date(a)) / 1000);
  if (s < 60) return Math.round(s) + '초';
  return Math.floor(s / 60) + '분 ' + Math.round(s % 60) + '초';
}

export const ROUTE_LABEL = { 'arxiv-html': 'arXiv HTML', mineru: 'MinerU(PDF)', latex: 'LaTeX 원본', 'mineru-office': 'MinerU(Office)' };
export const STATUS_LABEL = { queued: '대기 중', running: '진행 중', done: '완료', failed: '실패', cancelled: '취소됨' };
export const DOC_STATUS = { pending: '대기', running: '진행 중', ok: '완료', failed: '실패' };
