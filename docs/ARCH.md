# 구조

paperparse는 논문 문서를 **입력기 → 문서 중간 표현(Document IR) → 처리기 사슬 → 출력기**로 바꾼다. CLI와 로컬 웹앱이 같은 엔진을 쓴다. AI(LLM API) 기능은 범위 밖이다.

## 엔진

```
src/paperparse/
├ core/document.py     Document, Block, Span, Reference, Asset, Page, Meta, Issue. JSON 저장/읽기(schema_version 1)
├ core/registry.py     입력기·처리기·출력기 등록(이름 → 객체), 입력 형식 판별(detect_input)
├ core/progress.py     진행 알림(JSON 사전: stage, message, level, doc, current, total, data)
├ core/context.py      처리 맥락(원문 PDF·글자층, 작업 폴더, MinerU, fix, 진행 알림)
├ core/tables.py       표 글(HTML/파이프) → 셀 배열
├ errors.py            PaperparseError와 기계용 code(input_not_found, unsupported_input, mineru_failed, …)
├ importers/           mineru_pdf(MinerU zip → Document), arxiv_html(LaTeXML → Document)
├ processors/          covers(출판사 표지), repair(깨진 표·반복 환각·글자층 대조, MinerU 재처리), references
├ exporters/           markdown(paper.md·references.md·images/), document_json(document.json)
├ mineru.py arxiv.py latexml.py   외부 도구·원본 받기
├ pipeline.py          라이브러리 진입점: run(inputs, out, Options, progress) · convert_mineru_zip(zip, out, pdf=…) → DocResult
└ cli.py               paperparse 명령(pipeline 위의 얇은 껍데기)
```

- Block: `type`(title, heading, paragraph, equation, table, figure, code, caption, footnote, references, 출력에서 빠지는 header·footer·page_number·aside), `content`(Markdown 인라인 + LaTeX 수식, equation은 $$ 없는 LaTeX, 표는 HTML/파이프 표 + `cells`, figure는 그림 주소), `level`, `page`(1부터), `bbox`(0–1), `spans`(여러 쪽에 걸친 문단의 쪽별 조각), `label`, `parent`(캡션 → 그림·표), `source`(mineru:txt, mineru:ocr, arxiv-html), `extra`.
- 처리기 사슬: mineru = covers → repair → references, arxiv-html = references(Options.processors로 바꾼다).
- 출력기는 Document만 읽는다. 새 출력 형식은 출력기 하나만 더한다.
- 이후 단계에 생길 것: jobs/(GPU 작업 대기열, SQLite), library/(서재·검색·인용 관계), watch.py(감시 폴더), app/(FastAPI + 웹 화면), parse-cli(AI 친화 명령), 출력기 latex·typst·html·docx·json_chunks·assets·bibtex, 입력기 docx·pptx·이미지.

## 앱

- 더블클릭(`launch.vbs`) → `paperparse serve`(127.0.0.1:8765) → 브라우저.
- 화면: 끌어다 놓기·arXiv ID 입력, 출력 형식 고르기, 대기열과 진행률(SSE), 결과 보기(원문 PDF 쪽 ⇆ 변환 결과, 블록을 누르면 원문 위치 강조), 경고 목록, 받기(개별·zip), 서재(목록·검색), 감시 폴더 설정.

## 실행 환경

- 엔진: `.envs/base`(Python 3.12). MinerU는 따로 `.envs/mineru`(`PAPERPARSE_MINERU`로 바꿈). pandoc, MiKTeX(xelatex)는 PATH.
- GPU(RTX 4060 8GB)는 MinerU 한 프로세스만 쓴다. 시험은 캐시된 MinerU 결과로 하고, MinerU를 새로 돌리는 시험은 한 번에 하나.
