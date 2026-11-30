# 구조

paperparse는 논문 문서를 **입력기 → 문서 중간 표현(Document IR) → 처리기 사슬 → 출력기**로 바꾼다. CLI와 로컬 웹앱이 같은 엔진을 쓴다. AI(LLM API) 기능은 범위 밖이다.

## 엔진

```
src/paperparse/
├ core/document.py     Document, Block, Span, Reference, Asset, Page, Meta, Issue. JSON 저장/읽기(schema_version 1)
├ core/registry.py     입력기·처리기·출력기 등록과 메타데이터, 입력 형식 판별(detect_input), exporter_info()(도구 유무 포함)
├ core/progress.py     진행 알림(JSON 사전: stage, message, level, doc, current, total, data)
├ core/context.py      처리 맥락(원문 PDF·글자층, 작업 폴더, MinerU, fix, 진행 알림)
├ core/tables.py       표 글(HTML/파이프) → 셀 배열
├ errors.py            PaperparseError와 기계용 code(input_not_found, unsupported_input, mineru_failed, arxiv_unavailable, …)
├ home.py              데이터 홈(PAPERPARSE_HOME, 기본 <저장소>/library)
├ gpu.py               프로세스 사이 GPU 잠금(<home>/gpu.lock). mineru.run이 잡는다
├ importers/           mineru_pdf(MinerU zip → Document), arxiv_html(LaTeXML → Document)
├ processors/          covers(출판사 표지), repair(깨진 표·반복 환각·글자층 대조, MinerU 재처리), references
├ exporters/           markdown, document_json, latex(paper.tex), typst(paper.typ), html(paper.html+KaTeX), docx(pandoc),
│                      json_chunks(chunks.jsonl), assets(figures.json·tables/*.csv), bibtex(references.bib)
│                      공용: _inline(블록 글 → 노드), _texmath(LaTeX 수식 다듬기), _layout(읽는 차례·캡션·표 격자), _pandoc
├ jobs/                store(SQLite: jobs·documents·settings, 다시 켤 때 running → failed/interrupted), queue(작업자 스레드 하나, 취소, 진행 알림), runner(작업 → pipeline → <home>/docs/<doc_id>)
├ app/server.py        FastAPI: /api/jobs(events SSE·cancel·rerun), /api/docs(files·zip·pdf·rerun), formats, health, settings, shutdown
├ app/web/             빌드 없는 화면(ES 모듈) + vendor/(pdf.js, KaTeX, marked)
├ mineru.py arxiv.py latexml.py   외부 도구·원본 받기
├ pipeline.py          라이브러리 진입점: run(inputs, out, Options, progress) · convert_mineru_zip(zip, out, pdf=…) → DocResult
└ cli.py               paperparse 명령(pipeline 위의 얇은 껍데기, serve 포함)
```

- Block: `type`(title, heading, paragraph, equation, table, figure, code, caption, footnote, references, 출력에서 빠지는 header·footer·page_number·aside), `content`(Markdown 인라인 + LaTeX 수식, equation은 $$ 없는 LaTeX, 표는 HTML/파이프 표 + `cells`, figure는 그림 주소), `level`, `page`(1부터), `bbox`(0–1), `spans`(여러 쪽에 걸친 문단의 쪽별 조각), `label`, `parent`(캡션 → 그림·표), `source`(mineru:txt, mineru:ocr, arxiv-html), `extra`.
- 처리기 사슬: mineru = covers → repair → references, arxiv-html = references(Options.processors로 바꾼다).
- 출력기는 Document만 읽고 register("exporter", name, label, extensions, description, when, tools, optional_tools, options)로 등록한다. 옵션은 Options.export_options({"latex": {"body_only": true}}). Crossref 보강은 bibtex.ENRICHERS 고리에 붙인다.
- 이후 단계에 생길 것: library/(서재 검색·인용 관계), watch.py(감시 폴더), 입력기 docx·pptx·이미지, parse-cli(AI 친화 명령).

## 앱

- 더블클릭(`launch.vbs` → `launch.ps1`) → 서버가 없으면 `.envs/base`의 python으로 `paperparse serve`(127.0.0.1:8765)를 숨겨 띄우고 → 브라우저. 끄기는 화면의 '끄기'(POST /api/shutdown).
- 작업 하나 = 한 번 넣은 입력들(MinerU는 한 번에 돌림). 입력 종류 pdf · arxiv · mineru_zip(GPU 없이 다시 만들기).
- 문서 폴더 <home>/docs/<doc_id>/: 출력기 결과, meta.json, source/original.pdf, source/mineru.zip.
- 화면: 변환(끌어다 놓기·arXiv, 출력 형식, 고급 선택), 대기열(SSE 진행률, 취소, 다시 실행, 오류 code와 문장), 결과 보기(원문 PDF 쪽 ⇆ document.json 블록, 블록·bbox를 눌러 오가기, 검사 목록 → 쪽, 받기·zip·Markdown 복사), 서재(목록·다시 만들기·지우기).
- 지킴: 127.0.0.1에만 묶고, Host가 localhost가 아니면 403, 다른 사이트 Origin의 쓰기 요청은 403. 실행 파일 경로는 API로 받지 않는다.

## 실행 환경

- 엔진·앱: `.envs/base`(Python 3.12). MinerU는 따로 `.envs/mineru`(`PAPERPARSE_MINERU`로 바꿈). pandoc, typst, MiKTeX(xelatex, kotex)는 PATH.
- GPU(RTX 4060 8GB)는 MinerU 한 프로세스만 쓴다(GPU 잠금). 시험은 캐시된 MinerU 결과로 한다.
