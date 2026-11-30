# 구조

paperparse는 논문 문서를 **입력기 → 문서 중간 표현(Document IR) → 처리기 사슬 → 출력기**로 바꾼다. CLI와 로컬 웹앱이 같은 엔진을 쓴다. AI(LLM API) 기능은 범위 밖이다.

## 엔진

```
src/paperparse/
├ core/document.py     Document, Block, Asset, Reference 자료형. JSON 저장/읽기(스키마 버전 포함)
├ core/registry.py     입력기·처리기·출력기 등록(이름 → 클래스), 입력 형식 판별
├ importers/           mineru_pdf(PDF·이미지·DOCX·PPTX via MinerU), arxiv_html(LaTeXML)
├ processors/          repair(깨진 표·반복 환각·글자층 대조), covers(출판사 표지), references(분리·구조화)
├ exporters/           markdown, latex(.tex+figures), typst, html, docx(pandoc), json_chunks(RAG), assets(그림·표 CSV), bibtex
├ jobs/                queue(GPU 작업 한 번에 하나), store(SQLite: 작업·문서·설정)
├ library/             서재: 처리 결과 색인, 전체 글 검색(SQLite FTS5), 인용 관계
├ watch.py             감시 폴더
├ cli.py               명령줄(지금 명령과 출력 유지)
└ app/                 FastAPI 서버 + 빌드 없는 웹 화면(app/web/)
```

- Block: `type`(title, heading, paragraph, equation, table, figure, code, footnote, caption …), 내용(Markdown 인라인 + LaTeX 수식, 표는 HTML/셀 배열), `level`, `page`, `bbox`(0–1 정규화), `source`(어느 입력기·모드), `label`(Figure 3, (2) 등).
- 위치(쪽·좌표)는 모든 출력기와 화면의 원문 대조에 쓴다.
- 출력기는 Document만 읽는다. 새 출력 형식은 출력기 하나만 더한다.

## 앱

- 더블클릭(`launch.vbs`) → `paperparse serve`(127.0.0.1:8765) → 브라우저.
- 화면: 끌어다 놓기·arXiv ID 입력, 출력 형식 고르기, 대기열과 진행률(SSE), 결과 보기(원문 PDF 쪽 ⇆ 변환 결과, 블록을 누르면 원문 위치 강조), 경고 목록, 받기(개별·zip), 서재(목록·검색), 감시 폴더 설정.

## 실행 환경

- 엔진: `.envs/base`(Python 3.12). MinerU는 따로 `.envs/mineru`(`PAPERPARSE_MINERU`로 바꿈). pandoc, MiKTeX(xelatex)는 PATH.
- GPU(RTX 4060 8GB)는 MinerU 한 프로세스만 쓴다. 시험은 캐시된 MinerU 결과로 하고, MinerU를 새로 돌리는 시험은 한 번에 하나.
