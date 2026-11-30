---
name: parse-cli
description: 논문·문서(PDF, arXiv ID/URL, DOCX/PPTX/XLSX, 그림, LaTeX)를 parse-cli로 Markdown으로 바꿔 읽는다. 사용자가 논문을 읽어 달라·요약해 달라·특정 절이나 쪽을 보여 달라·수식이나 참고문헌을 뽑아 달라·TeX/BibTeX/DOCX로 바꿔 달라고 할 때 쓴다. Use when asked to read, summarize, quote or convert a paper or document file.
---

# parse-cli로 논문 읽기

PDF를 직접 Read로 열지 말고 `parse-cli`를 쓴다. 결과는 공유 서재에 캐시되므로 같은 입력을 다시 부르면 바로 나온다.

## 먼저 확인

`parse-cli version`이 실패하면 설치돼 있지 않다. 사용자에게 아래 중 하나를 안내하고 멈춘다(직접 설치하지 않는다).

- gudals 저장소를 받아 둔 Windows PC: `parser/README.md`의 "설치" 절대로 `.envs/base`를 만든 뒤 `powershell -NoProfile -ExecutionPolicy Bypass -File parser/scripts/install_cli.ps1`
- 그 밖: `uv tool install "git+https://github.com/Gudals0320/gudals#subdirectory=parser"` (arXiv 입력은 바로 된다. arXiv가 아닌 PDF는 로컬 GPU의 MinerU가 필요하다 → `parse-cli doctor`)

## 흔한 동작

| 목표 | 명령 |
|---|---|
| 논문 읽기 | `parse-cli read paper.pdf` (Markdown은 stdout, 진행은 stderr) |
| arXiv 논문 | `parse-cli read 1512.03385` (정확한 LaTeX 수식, GPU 없음. PDF보다 낫다) |
| 토큰 아끼기 | `parse-cli read X --toc`로 목차를 보고 `--section "Method"`나 `--pages 3-4` |
| 길이 제한 | `parse-cli read X --max-tokens 8000` (마지막 줄이 이어 읽는 법을 알려 준다) |
| 참고문헌 | `parse-cli read X --with-refs` |
| 파일로 | `parse-cli convert X --to tex,bib -o out/` (md tex typ html docx chunks bib assets json all) |
| 믿을 만한가 | `parse-cli status X` (판정, 경고, 약한 쪽) |
| 여러 논문에서 찾기 | `parse-cli search "query"` |

- 긴 논문은 먼저 `--toc`로 구조를 보고 필요한 절만 읽는다.
- arXiv에 있는 논문이면 PDF보다 arXiv ID를 넣는다.
- DOI만 있고 arXiv에 없으면 먼저 doi-get 스킬로 PDF를 받은 뒤 그 파일을 `parse-cli read`에 넣는다.
- arXiv가 아닌 PDF는 로컬 GPU로 쪽당 1~3초 걸리고 한 번에 하나씩 돈다. 예상 시간이 먼저 찍히니 긴 변환은 사용자에게 알린다.
- 모든 명령은 `--json`을 받는다. 오류는 `{"ok": false, "error": {"code", "message", "hint"}}`이고 hint가 다음 할 일이다.
- 종료 코드: 0 성공, 1 일부 실패, 2 사용법·입력 오류, 3 도구 없음(`parse-cli doctor`), 4 GPU·서버 대기 시간 초과(작업은 남아 있다), 5 내부 오류.
- 자세한 것: `parse-cli help`, `parse-cli guide`, `parse-cli help --json`.
