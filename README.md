# paperparse

논문 PDF를 AI가 싸게 읽을 수 있는 Markdown으로 바꾼다. arXiv 논문은 arXiv HTML(LaTeXML)에서 원본 LaTeX 수식을 그대로 가져오고, 그 밖의 PDF는 로컬 MinerU(RTX 4060 8GB)로 읽은 뒤 검사·재처리한다. 도구 선택 근거는 [bench/RESULTS.md](bench/RESULTS.md).

## 사용

AI 에이전트는 `parse-cli`를 쓴다: `parse-cli help`로 시작하고, `parse-cli read <PDF|arXiv ID>`가 변환(서재 캐시)과 Markdown 출력을 한 번에 한다. 설치 `scripts/install_cli.ps1`(cmd·PowerShell용 `parse-cli.cmd`와 Git Bash용 확장자 없는 `parse-cli`를 함께 쓴다, 지우기 `-Uninstall`), 다른 프로젝트에 붙일 안내는 [docs/AGENTS.md](docs/AGENTS.md). `parse-cli`는 앱이 켜져 있고 같은 서재를 열고 있으면 작업을 앱 대기열에 넣고, 아니면 제자리에서 같은 GPU 잠금으로 돈다. MinerU를 쓰는 변환은 먼저 예상 시간을 말하고 15초마다 진행 줄(단계, 끝난 쪽, 대기열 순서, GPU 대기)을 stderr에 찍는다(`PARSE_CLI_PROGRESS_SECONDS`, 0이면 끔). 변환 중인 입력은 다른 셸에서 `parse-cli status <입력>`이 그 작업을 보여 준다. `parse-cli status`의 판정(verdict)은 진짜 경고나 글자층 대조 0.6 미만 쪽이 있을 때만 check다(규칙: `parse-cli guide trust`).

```bash
.envs/base/Scripts/paperparse <PDF | PDF 폴더 | arXiv ID/URL | DOCX·PPTX·XLSX | 그림 | LaTeX 원본>... -o out/
  --source auto|arxiv|latex|pdf   # auto(기본): arXiv HTML → arXiv LaTeX 원본 → MinerU
  --no-arxiv-latex          # auto에서 arXiv LaTeX 원본을 건너뛴다
  --crossref                # 참고문헌 DOI를 Crossref에서 찾는다(네트워크, 캐시)
  --list-inputs [--json]    # 입력기와 받는 확장자
  --no-fix                  # 검사·경고만 하고 재처리는 하지 않는다
  --ocr-mode auto|txt|ocr   # MinerU OCR 모드(기본 auto)
  --formats markdown,document_json   # 출력기(기본 둘 다). all이면 모두: latex, typst, html, docx, json_chunks, assets, bibtex
  --export-option NAME.KEY=VALUE     # 출력기 옵션(여러 번), 예: latex.body_only=true, json_chunks.max_tokens=800
  --list-formats [--json]            # 출력기와 설명, 필요한 도구가 있는지
  --json                    # 결과를 JSON으로 stdout(진행 글은 stderr). 입력 오류는 exit 2와 {"ok": false, "error": {"code", "message"}}
  --from-mineru-zip ZIP [--pdf PDF]  # MinerU 없이 이미 있는 MinerU zip에서 다시 만든다

paperparse watch <폴더>... [-o 출력] [--formats …] [--recursive] [--once] [--json]   # 서버 없이 감시 폴더
```

논문마다 `out/<slug>/`에 다음을 쓴다.

| 파일 | 내용 |
|---|---|
| `paper.md` | 본문. 머리말(제목, 출처, 쪽 수, 인쇄 쪽 번호 범위, 경고 수), 쪽마다 `<!-- p.N -->`(N은 PDF 쪽 순서, 표지 포함). 인쇄된 쪽 번호를 찾았고 N과 다르면 `<!-- p.N printed=M -->`. 수식은 `$…# paperparse

논문 PDF를 AI가 싸게 읽을 수 있는 Markdown으로 바꾼다. arXiv 논문은 arXiv HTML(LaTeXML)에서 원본 LaTeX 수식을 그대로 가져오고, 그 밖의 PDF는 로컬 MinerU(RTX 4060 8GB)로 읽은 뒤 검사·재처리한다. 도구 선택 근거는 [bench/RESULTS.md](bench/RESULTS.md).

## 사용

AI 에이전트는 `parse-cli`를 쓴다: `parse-cli help`로 시작하고, `parse-cli read <PDF|arXiv ID>`가 변환(서재 캐시)과 Markdown 출력을 한 번에 한다. 설치 `scripts/install_cli.ps1`(cmd·PowerShell용 `parse-cli.cmd`와 Git Bash용 확장자 없는 `parse-cli`를 함께 쓴다, 지우기 `-Uninstall`), 다른 프로젝트에 붙일 안내는 [docs/AGENTS.md](docs/AGENTS.md). `parse-cli`는 앱이 켜져 있고 같은 서재를 열고 있으면 작업을 앱 대기열에 넣고, 아니면 제자리에서 같은 GPU 잠금으로 돈다. MinerU를 쓰는 변환은 먼저 예상 시간을 말하고 15초마다 진행 줄(단계, 끝난 쪽, 대기열 순서, GPU 대기)을 stderr에 찍는다(`PARSE_CLI_PROGRESS_SECONDS`, 0이면 끔). 변환 중인 입력은 다른 셸에서 `parse-cli status <입력>`이 그 작업을 보여 준다. `parse-cli status`의 판정(verdict)은 진짜 경고나 글자층 대조 0.6 미만 쪽이 있을 때만 check다(규칙: `parse-cli guide trust`).

```bash
.envs/base/Scripts/paperparse <PDF | PDF 폴더 | arXiv ID/URL | DOCX·PPTX·XLSX | 그림 | LaTeX 원본>... -o out/
  --source auto|arxiv|latex|pdf   # auto(기본): arXiv HTML → arXiv LaTeX 원본 → MinerU
  --no-arxiv-latex          # auto에서 arXiv LaTeX 원본을 건너뛴다
  --crossref                # 참고문헌 DOI를 Crossref에서 찾는다(네트워크, 캐시)
  --list-inputs [--json]    # 입력기와 받는 확장자
  --no-fix                  # 검사·경고만 하고 재처리는 하지 않는다
  --ocr-mode auto|txt|ocr   # MinerU OCR 모드(기본 auto)
  --formats markdown,document_json   # 출력기(기본 둘 다). all이면 모두: latex, typst, html, docx, json_chunks, assets, bibtex
  --export-option NAME.KEY=VALUE     # 출력기 옵션(여러 번), 예: latex.body_only=true, json_chunks.max_tokens=800
  --list-formats [--json]            # 출력기와 설명, 필요한 도구가 있는지
  --json                    # 결과를 JSON으로 stdout(진행 글은 stderr). 입력 오류는 exit 2와 {"ok": false, "error": {"code", "message"}}
  --from-mineru-zip ZIP [--pdf PDF]  # MinerU 없이 이미 있는 MinerU zip에서 다시 만든다

paperparse watch <폴더>... [-o 출력] [--formats …] [--recursive] [--once] [--json]   # 서버 없이 감시 폴더
```

논문마다 `out/<slug>/`에 다음을 쓴다.

| 파일 | 내용 |
|---|---|
/`$…$`(식 번호는 `\tag{n}`), 병합 셀이 있는 표는 속성을 걷은 HTML |
| `references.md` | 참고문헌. 본문에는 안내 한 줄만 남는다 |
| `images/` | 그림·차트(MinerU 경로). arXiv 경로는 arxiv.org 이미지 주소를 링크한다 |
| `document.json` | 문서 중간 표현(블록·쪽·좌표·캡션 연결·표 셀·참고문헌·경고). 다른 출력기와 앱의 입력 |
| `paper.tex`, `figures/` | LaTeX(latex). XeLaTeX로 컴파일, 한글은 kotex, 식 번호 \tag, 병합 셀은 multicolumn/multirow |
| `paper.typ` | Typst(typst). `typst compile paper.typ` |
| `paper.html`, `katex/` | HTML(html). 동봉 KaTeX로 인터넷 없이 수식을 그린다 |
| `paper.docx` | Word(docx, pandoc). 수식은 Word 수식 |
| `chunks.jsonl` | RAG 조각(json_chunks). 절·문단 단위, 제목 경로·쪽·좌표·토큰 수 |
| `figures.json`, `tables/` | 그림·표 자산(assets). 표는 CSV |
| `references.bib`, `references.json` | 참고문헌 BibTeX(bibtex). 규칙 기반, 원문 note와 confidence. Crossref로 찾은 DOI는 doi_source=crossref |
| `meta.json` | 경로, 토큰 수, 쪽별 글자층 대조 점수, 찾은 문제·수정, 경고(warnings: 믿기 전에 볼 것)와 알림(notes: 걷어 낸 LaTeX 구문처럼 품질과 상관없는 것), 단계별 시간(timings: mineru, repair, crossref …) |
| `structured_content.json` | MinerU 블록과 위치(MinerU 경로). 원문 좌표를 찾을 때 쓴다 |

### 앱

`launch.vbs`를 두 번 누르면 로컬 서버(`paperparse serve`, http://127.0.0.1:8765)를 켜고 브라우저를 연다. PDF를 끌어다 놓거나 arXiv ID/주소를 넣고 출력 형식을 골라 변환한다. 대기열에서 진행률(MinerU 쪽 수)을 보고, 결과 화면에서 원문 PDF와 변환 결과를 나란히 놓고 블록을 눌러 서로의 위치로 간다(쪽 표시에 인쇄된 쪽 번호도). 한 작업에 여러 문서를 넣으면 끝난 문서부터 서재에 들어간다. 취소는 MinerU가 도는 중에도 몇 초 안에 그 프로세스를 끝낸다. 결과와 원문 사본은 `library/`(`PAPERPARSE_HOME`)에 남고, 서재에서 다시 만들기(남겨 둔 MinerU 결과로 GPU 없이)·지우기를 한다. 끄기는 화면 오른쪽 위 '끄기'. 명령으로는 `.envs/base/Scripts/paperparse serve [--port 8765] [--open]`, API는 JSON(`GET /api`에 목록). MinerU는 서버와 CLI가 `<PAPERPARSE_HOME>/gpu.lock`을 함께 잡아 한 번에 하나만 돈다.

PDF 말고도 Word·PowerPoint·Excel, 그림, LaTeX 원본(.tex·zip·tar.gz)을 끌어다 놓을 수 있다(받는 형식은 `GET /api/inputs`). 서재에서 제목을 거르고 본문을 검색하며, 머리줄 검색은 서재 전체를 찾아 결과 화면의 그 블록과 원문 쪽으로 간다. 결과 화면의 '인용'은 서재 안에서 이 문서가 인용한·이 문서를 인용한 문서를, '인용 그래프'는 전체 관계를 보인다. '설정'에서 감시 폴더를 더하면 들어온 PDF를 변환하고(같은 PDF는 한 번만) 결과를 PDF 옆에도 복사할 수 있다. 'Crossref 참고문헌 DOI 찾기'는 기본으로 켜져 있다.

### 다른 입력

DOCX·PPTX·XLSX는 MinerU(flash, GPU 모델 없이)로 읽는다. 쪽은 문서·슬라이드·시트이고 Word 수식은 LaTeX로 나온다. 그림(PNG·JPG·TIFF·WebP)은 PDF로 감싸 MinerU(standard)로 읽어 결과 화면에서 원문과 블록이 이어진다. LaTeX 원본은 .tex 파일, 주 .tex가 있는 폴더, zip·tar.gz를 받고 옆에 같은 이름 PDF가 있으면 원문으로 쓴다(아무것도 실행하지 않는다).

## 동작

1. **arXiv HTML**: 입력이 arXiv ID/URL이거나, PDF의 파일 이름 또는 첫 쪽 옆면 도장(`arXiv:… [cs.CV]`)에 ID가 있으면 `arxiv.org/html/<id>`를 받는다(캐시, 요청 사이 3초). 수식은 LaTeXML이 남긴 원본 LaTeX(`alttext`)와 식 번호, 표는 LaTeX 원본 구조, 참고문헌은 따로 모은다. LaTeXML 오류가 20개를 넘거나 PDF 글자층 낱말 회수율이 0.8 미만이면 버리고 2로 간다.
   **arXiv LaTeX 원본**: HTML이 없거나 버려지면 `arxiv.org/e-print/<id>`(캐시)를 안전하게 풀어 pandoc으로 바꾼다. 식 번호·참조·참고문헌(.bbl)·그림 파일을 원본대로 담는다. PDF 글자층 회수율 0.85 미만이거나 표시 수식이 원본의 90% 미만이면 버리고 MinerU로 간다.
2. **MinerU**: 남은 PDF를 `mineru-kit parse --tier standard -f zip` 한 번에 넣고(모델 적재 1회), `structured_content.json`에서 Markdown을 만든다. 쪽 번호·머리글·바닥글·arXiv 도장·출판사 표지(IOP, AIP Publishing)는 버리고, 쪽 번호(page_number 블록, 없으면 머리글·바닥글 속 번호)는 인쇄 쪽 번호로 남긴다.
3. **검사와 재처리**(MinerU 경로)
   - 표 셀이 글자층의 겹친 글자로 깨졌다(`33××33,, 6644`): 그 쪽만 `--ocr-mode ocr`로 다시 돌려 위치가 맞는 표 블록으로 바꾼다.
   - VLM 반복 환각(같은 단위 8번 이상, 수식은 20번): 다른 모드 블록으로 바꾸고, 그것도 반복하면 반복 구간을 한 번으로 줄인다.
   - 쪽의 글자층 대조(회수율·정밀도 0.6 미만): 글자층으로 읽은 쪽(txt)만 OCR 모드 쪽과 비교해 나으면 바꾼다. 스캔본은 글자층이 OCR 결과라 기준이 못 되므로 경고만 남긴다.

## 검증 (2026-11-27, 9편 120쪽)

비교에 쓴 8편([bench/samples.yaml](bench/samples.yaml))과 arXiv 2611.22461v1을 한 번에 넣었다. 전체 124초(arXiv HTML은 캐시), GPU 최고 7.9GB(바탕화면 사용분 포함).

| 논문 | 경로 | 본문 토큰 | 참고문헌 토큰 | MinerU 원출력 대비 본문 | 비고 |
|---|---|---:|---:|---:|---|
| VAE (arXiv) | arXiv HTML | 15,326 | 824 | −5.2% | |
| ResNet (arXiv) | arXiv HTML | 15,634 | 2,122 | −8.5% | 표 1이 원본 그대로(MinerU auto는 깨짐) |
| 2611.22461v1 | arXiv HTML | 17,899 | 1,793 | — | ID만 입력 |
| FHM (IOP) | MinerU | 14,487 | 1,488 | −9.8% | IOP 표지 제거 |
| GAA (IEEE) | MinerU | 15,360 | 2,261 | −10.4% | |
| SAR ADC (IEEE) | MinerU | 18,659 | 2,085 | −8.3% | |
| Shockley 1–12쪽(스캔) | MinerU | 7,336 | 0 | −4.4% | 9쪽(전면 그래프) 글자층 대조 경고 |
| Haverlag 1991 | MinerU | 9,354 | 1,230 | −11.1% | |
| 한국어 보고서 | MinerU | 7,243 | 294 | −1.6% | |

- 출력 속 수식 1,840개가 모두 KaTeX로 렌더된다.
- `--source pdf`로 ResNet을 MinerU에 넣으면 5쪽 표 1의 깨진 셀 11개를 찾아 OCR 모드 블록으로 바꾼다(`[3×3,64; 3×3,64]×2`가 LaTeX 배열로 나온다).
- 토큰은 tiktoken o200k_base 기준(Claude 토크나이저의 대용).
- 속도(RTX 4060): MinerU 일괄 처리 26쪽 65초(모델 적재 약 25초 포함, 2.5초/쪽), 55쪽 스캔본 포함 103쪽 묶음 약 5분. 앱에서는 Crossref DOI 찾기(기본 켬)가 참고문헌 하나에 약 1초를 더한다. arXiv HTML 경로는 GPU 없이 받기 포함 수 초(앱에서 Crossref를 켜 두면 참고문헌 수만큼 더, 예: 40개 약 40초).

## 설치 (Windows 11, RTX 4060)

```bash
# 파이프라인(이 패키지)
uv venv .envs/base --python 3.12
uv pip install -p .envs/base/Scripts/python.exe -e ".[test]"   # [test]: pytest, httpx(앱 시험)
# MinerU(별도 환경). PyPI의 torch는 CPU판이라 CUDA판을 먼저 깐다.
uv venv .envs/mineru --python 3.12
uv pip install -p .envs/mineru/Scripts/python.exe torch==2.12.1 torchvision==0.27.1 --index-url https://download.pytorch.org/whl/cu130
uv pip install -p .envs/mineru/Scripts/python.exe "mineru[all]" "triton-windows<3.8"
.envs/mineru/Scripts/python scripts/patch_lmdeploy.py     # Windows int32 버그 한 줄 수정
.envs/mineru/Scripts/mineru-kit models download --tier standard -s huggingface
```

pandoc이 PATH에 있어야 한다(arXiv HTML 변환, typst·docx 출력). LaTeX 출력은 XeLaTeX(MiKTeX, kotex), Typst 출력은 typst로 컴파일한다. 앱 패키지(fastapi, uvicorn 등)는 같은 `uv pip install -e .`로 깔리고, 웹 화면 라이브러리(pdf.js, KaTeX, marked)는 저장소에 들어 있다([THIRD_PARTY.md](THIRD_PARTY.md)). mineru-kit 위치는 `--mineru` 또는 `PAPERPARSE_MINERU`로 바꿀 수 있다. uv 캐시는 `D:/workspace/.uv-cache`(하드링크)를 쓴다.

테스트: `.envs/base/Scripts/python -m pytest`

## 한계

- arXiv ID는 입력, 파일 이름(tarball 포함), 첫 쪽 도장에서만 찾는다. 출판사판 PDF는 arXiv에 같은 논문이 있어도 MinerU로 간다.
- arXiv HTML 경로의 그림은 내려받지 않고 arxiv.org 주소로 링크한다.
- 재처리는 표 깨짐·반복·글자층 대조만 본다. 수식 오인식은 잡지 못한다(비교에서 손 정답 20개 중 19개 정확).
- 인쇄 쪽 번호는 MinerU가 쪽 번호로 읽은 것만 쓴다(번호 없는 첫 쪽은 비어 있을 수 있다). arXiv HTML·LaTeX 경로에는 쪽 표시가 없다.
- 서재 안 인용은 참고문헌의 DOI·arXiv ID·제목으로 잇는다. 제목도 DOI도 없는 참고문헌(`J. Appl. Phys. 101, 033305 (2007)`)은 Crossref 조회가 연도·첫 저자·권·쪽까지 맞는 DOI를 찾았을 때만 이어진다.
- 작업 취소는 다음 진행 알림(MinerU 중에는 5초마다)에서 멈춘다.
