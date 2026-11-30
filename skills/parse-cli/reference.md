# parse-cli 참고

## 설치
- gudals 저장소를 받아 둔 Windows PC: `parser/README.md`의 "설치"대로 `.envs/base`(와 GPU 변환용 `.envs/mineru`)를 만든 뒤 `powershell -NoProfile -ExecutionPolicy Bypass -File parser/scripts/install_cli.ps1`
- 그 밖: `uv tool install "git+https://github.com/Gudals0320/gudals#subdirectory=parser"`. arXiv 입력은 바로 되고, 그 밖의 PDF는 MinerU가 필요하다(`parse-cli doctor`로 확인).
- 직접 설치하지 말고 사용자에게 안내한다.

## 명령
| 목표 | 명령 |
|---|---|
| 변환·보존 | `parse-cli convert X [X…] -o DIR [--to md,tex,typ,html,docx,chunks,bib,assets,json,all]` |
| 읽기(없으면 변환) | `parse-cli read X` · `--toc` · `--section NAME` · `--pages A-B` · `--max-tokens N` · `--with-refs` |
| 서재 | `parse-cli library list [-k 제목]` · `parse-cli get <doc> --file paper.md --path` |
| 찾기 | `parse-cli search "질의"` |
| 믿을 만한가 | `parse-cli status <doc|입력|작업>` |
| 작업 | `parse-cli jobs` · `parse-cli cancel <job>` |
| 환경 | `parse-cli doctor` · `parse-cli formats` |
| 자세히 | `parse-cli guide [formats|sources|reading|trust|library|limits|errors]` · `parse-cli help --json` |

X는 PDF·DOCX/PPTX/XLSX·그림·LaTeX 경로, PDF 폴더, arXiv ID/URL, doc id(d…).

## 경로와 시간
- auto: arXiv HTML → arXiv LaTeX → MinerU(PDF). PDF도 파일 이름이나 1쪽의 arXiv 표시로 arXiv를 알아본다. 출판사 PDF는 MinerU로 간다.
- 쪽 번호로 인용해야 하면 PDF를 `--source pdf`로(`<!-- p.N printed=M -->`의 M이 학술지 쪽).
- 서재에 있으면 약 1초. 같은 파일(sha256)·같은 arXiv ID는 같은 문서로 돌아온다. `--force`만 다시 변환한다.
- `-o DIR`은 `DIR/<slug>/`에 복사하며, parse-cli가 만든 폴더 밖의 파일은 건드리지 않는다.

## 종료 코드
0 성공 · 1 일부 실패(나머지는 정상) · 2 사용법·입력 오류 · 3 도구 없음(`parse-cli doctor`) · 4 GPU·서버 대기 시간 초과(작업은 남아 있음, 같은 명령을 나중에 다시) · 5 내부 오류.
`--json`의 오류는 `{"ok": false, "error": {"code", "message", "hint"}}`이고 hint가 다음 할 일이다. `gpu_busy`·`mineru_missing`이면 arXiv ID로 돌릴 수 있는지 먼저 본다.
