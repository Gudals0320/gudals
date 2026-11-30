# 구조

paperparse는 논문 문서를 **입력기 → 문서 중간 표현(Document IR) → 처리기 사슬 → 출력기**로 바꾼다. CLI와 로컬 웹앱이 같은 엔진을 쓴다. AI(LLM API) 기능은 범위 밖이다.

## 엔진

```
src/paperparse/
├ core/document.py     Document, Block, Span, Reference, Asset, Page(number, label=인쇄 쪽 번호), Meta, Issue. warnings(믿기 전에 볼 것)와 notes(알림)를 나눈다. JSON 저장/읽기(schema_version 1)
├ core/registry.py     입력기·처리기·출력기 등록과 메타데이터, 입력 형식 판별(detect_input: pdf, pdf_dir, arxiv, mineru_zip, arxiv_html, office, image, latex), importer_info()·input_extensions(), exporter_info()(도구 유무 포함)
├ core/progress.py     진행 알림(JSON 사전: stage, message, level, doc, current, total, data)
├ core/context.py      처리 맥락(원문 PDF·글자층, 작업 폴더, MinerU, fix, 진행 알림)
├ core/tables.py       표 글(HTML/파이프) → 셀 배열
├ errors.py            PaperparseError와 기계용 code(input_not_found, unsupported_input, mineru_failed, arxiv_unavailable, …)
├ home.py              데이터 홈(PAPERPARSE_HOME, 기본 <저장소>/library)
├ gpu.py               프로세스 사이 GPU 잠금(<home>/gpu.lock). mineru.run이 잡는다
├ importers/           mineru_pdf(MinerU zip → Document), arxiv_html(LaTeXML → Document), mineru_office(DOCX·PPTX·XLSX의 MinerU flash zip),
│                      image(그림 → PDF로 감싸 mineru_pdf 경로), latex_source(LaTeX 원본 → pandoc JSON AST → Document).
│                      mineru_pdf는 page_number(없으면 머리글·바닥글) 블록에서 인쇄 쪽 번호를 얻는다(쪽 차이 다수결, 사이 메움)
├ texsource.py         LaTeX 원본 안전하게 풀기(tarfile data 거르개·zip 이름 검사·크기 한도), 주 .tex 찾기, \input 펼치기, 구문 정리, .bbl, pandoc --sandbox
├ processors/          covers(출판사 표지: IOP, AIP Publishing; 표지 제목이면 문서 제목을 바로잡음), repair(깨진 표·반복 환각·글자층 대조, MinerU 재처리), references,
│                      crossref(참고문헌 DOI 찾기, 제목 없는 참고문헌은 연도·첫 저자·권·쪽으로 검증. 기본 사슬 밖: network_lookups/--crossref가 끝에 붙인다)
├ library/             index(<home>/library.sqlite: 블록 FTS5, 참고문헌 열쇠, 서재 안 인용), refs(DOI(링크 주소 속 DOI 포함)·arXiv·제목 맞춤). 열쇠 규칙이 바뀌면 KEYS_VERSION으로 한 번 다시 색인, crossref(조회·캐시·검증)
├ watch.py             감시 폴더: WatchService(서버, sha256 중복 막기, 결과 복사)와 paperparse watch
├ exporters/           markdown, document_json, latex(paper.tex), typst(paper.typ), html(paper.html+KaTeX), docx(pandoc),
│                      json_chunks(chunks.jsonl), assets(figures.json·tables/*.csv), bibtex(references.bib)
│                      공용: _inline(블록 글 → 노드), _texmath(LaTeX 수식 다듬기), _layout(읽는 차례·캡션·표 격자), _pandoc
├ jobs/                store(SQLite: jobs·documents·settings·doc_keys(입력 열쇠 → 문서), claim(jid), 다시 켤 때 running → failed/interrupted), queue(작업자 스레드 하나, 취소, 진행 알림, JobContext.publish: 끝난 문서부터 서재·색인에), runner(작업 → pipeline(on_done=) → <home>/docs/<doc_id>, migrate_notes: 예전 경고 속 알림을 notes로 한 번)
├ app/server.py        FastAPI: /api/jobs(events SSE·cancel·rerun), /api/docs(files·zip·pdf·rerun), formats, inputs, health, settings, shutdown
├ app/library_api.py   /api/search, /api/docs/{id}/citations, /api/docs/{id}/references/resolve, /api/graph, /api/library, /api/watch
├ app/web/             빌드 없는 화면(ES 모듈) + vendor/(pdf.js, KaTeX, marked)
├ agentcli/            parse-cli: main(명령 → help --json 계약), contract(종료 코드·오류 code·hint), backend(서버 대기열+SSE 또는 제자리 실행, 같은 입력 잠금),
│                      library(입력 열쇠 doc_keys, 형식 추가, -o 복사, 신뢰 요약), mdselect(쪽·절·목차·토큰 자르기), texts(help·guide)
├ mineru.py arxiv.py latexml.py   외부 도구·원본 받기. mineru.run은 Popen으로 돌리며 몇 초마다 on_tick(경과, 끝난 쪽, 단계)을 부르고, 취소되면 프로세스 트리를 끝낸다. Windows 경로 한도(260자) 때문에 mineru-kit은 짧은 임시 폴더에서 짧은 입력 이름(in0.pdf …)으로 돌리고, 결과 zip을 원래 입력에 다시 짝지어 돌려준다
├ pipeline.py          라이브러리 진입점: run(inputs, out, Options, progress, on_done=) · convert_mineru_zip(zip, out, pdf=…, input=원래 입력) → DocResult
└ cli.py               paperparse 명령(pipeline 위의 얇은 껍데기, serve 포함)
```

- Block: `type`(title, heading, paragraph, equation, table, figure, code, caption, footnote, references, 출력에서 빠지는 header·footer·page_number·aside), `content`(Markdown 인라인 + LaTeX 수식, equation은 $$ 없는 LaTeX, 표는 HTML/파이프 표 + `cells`, figure는 그림 주소), `level`, `page`(1부터), `bbox`(0–1), `spans`(여러 쪽에 걸친 문단의 쪽별 조각), `label`, `parent`(캡션 → 그림·표), `source`(mineru:txt, mineru:ocr, arxiv-html), `extra`.
- 쪽 표시: paper.md의 <!-- p.N -->은 PDF 쪽 순서(1부터, 표지 포함), 인쇄 쪽 번호가 다르면 <!-- p.N printed=M -->. meta.json은 warnings·notes·timings(mineru, 처리기별 초)를 가진다.
- 경로(route): arxiv-html, latex(arXiv e-print 또는 로컬 LaTeX), mineru(PDF, 그림), mineru-office. Options.source=auto는 arXiv HTML → arXiv LaTeX(Options.arxiv_latex, 문턱: PDF 글자층 회수율 0.85·표시 수식 90%) → MinerU.
- 처리기 사슬: mineru = covers → repair → references, arxiv-html·latex·mineru-office = references(Options.processors로 바꾼다).
- 입력기도 register("importer", label, kinds, extensions, description, when, tools, requires)로 등록한다(API `GET /api/inputs`, CLI `--list-inputs`).
- 출력기는 Document만 읽고 register("exporter", name, label, extensions, description, when, tools, optional_tools, options)로 등록한다. 옵션은 Options.export_options({"latex": {"body_only": true}}). Crossref 보강은 bibtex.ENRICHERS 고리에 붙인다.

## 앱

- 더블클릭(`launch.vbs` → `launch.ps1`) → 서버가 없으면 `.envs/base`의 python으로 `paperparse serve`(127.0.0.1:8765)를 숨겨 띄우고 → 브라우저. 끄기는 화면의 '끄기'(POST /api/shutdown).
- 작업 하나 = 한 번 넣은 입력들(MinerU는 PDF·그림 한 번, office는 flash로 한 번). 입력 종류 pdf · arxiv · mineru_zip(GPU 없이 다시 만들기) · office · image · latex.
- 대기열 listeners: 문서를 넣을 때 서재 색인, 작업이 끝날 때 감시 폴더 결과 복사. 설정 network_lookups(기본 켬, PAPERPARSE_OFFLINE=1이면 끔)는 새 작업의 사슬 끝에 crossref를 붙인다(일반 User-Agent, 요청 사이 1초, 캐시).
- 문서 폴더 <home>/docs/<doc_id>/: 출력기 결과, meta.json, source/original.<ext>, source/mineru.zip.
- 화면: 변환(끌어다 놓기·arXiv, 출력 형식, 고급 선택), 대기열(SSE 진행률, 취소, 다시 실행, 오류 code와 문장), 결과 보기(원문 PDF 쪽 ⇆ document.json 블록, 블록·bbox를 눌러 오가기, 검사 목록 → 쪽, 받기·zip·Markdown 복사), 서재(거르기·정렬·본문 검색·다시 만들기·지우기), 검색(#/search), 인용 그래프(#/graph, SVG), 설정(#/settings: 네트워크 조회, 감시 폴더). 결과 보기는 #/doc/<id>?b=<블록>&p=<쪽>&q=<검색어>로 그 블록에 간다.
- 지킴: 127.0.0.1에만 묶고, Host가 localhost가 아니면 403, 다른 사이트 Origin의 쓰기 요청은 403. 실행 파일 경로는 API로 받지 않는다.

## parse-cli

- AI 에이전트용 명령. `parse-cli read <입력>`이 변환(서재 캐시)과 Markdown 출력을 한 번에 한다. 결과는 늘 서재에 남고 `-o`는 사본.
- 앱 서버가 답하고 같은 서재를 열고 있으면 작업을 앱 대기열에 넣어 따라가고(SSE), 아니면 제자리에서 같은 GPU 잠금으로 돈다. 결과는 같다.
- 진행: MinerU 변환은 먼저 예상 시간(서재 timings 중앙값, 없으면 20초+3초/쪽)을 말하고 PARSE_CLI_PROGRESS_SECONDS(기본 15)마다 stderr에 진행 줄.
- 신뢰 판정: check ⇔ warnings 또는 글자층 대조 0.6 미만인 쪽. notes·fixes·0.6–0.8 쪽(soft_pages)은 판정에 들지 않는다. status <입력>은 그 입력을 변환 중인 작업을 exit 0으로 보이고 --wait면 끝난 뒤 판정.
- 종료 코드 0 ok · 1 일부 실패 · 2 사용/입력 오류 · 3 도구·환경 없음 · 4 GPU/서버 대기 시간 끝 · 5 내부 오류. 오류 JSON에는 code·message·hint.
- 설치: `scripts/install_cli.ps1` → `%USERPROFILE%\.local\bin\parse-cli.cmd`(cmd·PowerShell)와 `parse-cli`(확장자 없는 sh, Git Bash). 지우기 `-Uninstall`은 둘 다. 다른 프로젝트용 안내는 docs/AGENTS.md.

## 실행 환경

- 엔진·앱: `.envs/base`(Python 3.12). 시험 의존성은 `uv pip install -e ".[test]"`. MinerU는 따로 `.envs/mineru`(`PAPERPARSE_MINERU`로 바꿈). pandoc, typst, MiKTeX(xelatex, kotex)는 PATH.
- GPU(RTX 4060 8GB)는 MinerU 한 프로세스만 쓴다(GPU 잠금). 시험은 캐시된 MinerU 결과로 한다.
