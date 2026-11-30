---
name: doi-get
description: 논문 본문이 필요하면 DOI를 찾은 즉시 묻지 않고 doi-get으로 원문 PDF를 받아 온다(한양대 기관 인증·오픈 액세스 자동). 출판사 페이지를 열어 보거나 insane-search·WebFetch·OpenAlex·Semantic Scholar 등에서 초록을 긁기 전에 먼저 쓴다(공개 논문이면 doi-get이 공개본을 받는다). 사용자가 방법·결과·그림·표·정확한 수치를 묻거나 "원문 기준"을 말하면, 유명한 논문이라도 기억이나 초록으로 답하지 말고 이것으로 원문을 연다. 사용자가 DOI를 주며 받아 달라고 할 때도. Use as soon as a DOI is known and the paper body is needed: fetch the PDF first, before scraping publisher pages or abstract APIs, and instead of answering from memory.
---

# doi-get: 초록에서 멈추지 않는다

논문을 찾다 보면 초록과 출판사 페이지만 보이고 PDF는 막혀 있다. DOI는 거의 늘 보인다. 그때 **사용자에게 묻지 않고** 바로 doi-get으로 원문을 받아 와서 하던 일을 원문으로 이어 간다.

## 언제

- 사용자가 방법·수치·결과·그림처럼 **초록 너머의 내용**을 원하는데 원문이 막혀 있다(페이월, 기관 로그인 요구, 초록만 있는 페이지, WebFetch 403). DOI를 찾으면 출판사 페이지가 막혔는지 확인하러 가지 말고 바로 쓴다. 초록 사본을 찾아 다른 사이트를 돌지 않는다.
- 사용자가 "원문 기준"으로, 또는 그림·표·정확한 수치를 묻는다. 유명한 논문이라도 기억으로 답하지 않고 원문을 받아 확인한다.
- 사용자가 DOI나 doi.org 주소를 주며 받아 달라고 한다.
- 쓰지 않을 때: 초록만으로 답이 되는 질문(제목·저자·연도·한 줄 요지), 이미 열리는 공개 PDF 링크를 찾았을 때.

## DOI 찾기
1. 검색 결과나 페이지의 `doi.org/…` 링크, "DOI:" 표기, 메타 태그 `citation_doi`·`dc.identifier`.
2. 출판사 주소에 든 DOI(예: `nature.com/articles/s41586-…` → `10.1038/s41586-…`, `doi/10.…` 꼴의 경로).
3. 제목만 있으면 Crossref: `https://api.crossref.org/works?query.bibliographic=<제목>&rows=3`에서 제목·연도·저자가 맞는 것을 고른다. 확실하지 않으면 받지 않는다.

## 실행

```
doi-get <DOI> --json -o <저장 폴더>/
```
- 저장 폴더: 사용자가 정한 곳 > 작업 폴더에 **이미 있는** 논문 폴더(`papers/`, `refs/`, `literature/` 등. `ls`로 폴더까지 확인한다. Glob은 빈 폴더를 보이지 않는다) > `-o`를 빼서 기본 다운로드 폴더. 새 폴더를 지어내지 않는다. 끝의 `/`가 있으면 그 안에 제목 이름으로 저장된다.
- 몇십 초 걸릴 수 있다(로그인, 출판사 페이지). 기다리는 동안 다른 검색을 이어 가도 된다.
- `doi-get --version`이 실패하면 설치돼 있지 않다. 아래 "설치"를 사용자에게 한 번 알리고 초록으로 계속한다.

## 결과 → 다음 할 일

| code | 다음 |
|---|---|
| `OK`, `OPEN_ACCESS` | `file`의 PDF를 Read로 읽어 하던 일을 원문으로 잇는다. 사용자에게 저장 경로를 한 줄로 알린다. 계속 붙들고 볼 논문이면 parse-cli 스킬대로 Markdown 보존을 제안한다 |
| `NOT_SUBSCRIBED` | 두 캠퍼스 모두 구독 안 함. arXiv·저자 홈페이지·기관 저장소의 공개본을 찾아보고, 없으면 `alternatives`(원문복사 서비스, 저자에게 요청)를 전한다 |
| `BLOCKED` | 봇 차단·캡차. `manual_url`을 주고 사용자가 브라우저로 열게 한다. 우회하지 않는다 |
| `AUTH_FAILED` | 멈춘다. **다시 시도하지 않는다**(다섯 번 틀리면 계정이 10분 잠긴다). 사용자에게 `! doi-get vault set`으로 자격증명을 다시 넣게 한다 |
| `NOT_FOUND` | DOI를 다시 확인한다(오타, 다른 판의 DOI). 틀렸으면 맞는 DOI로 한 번 더 |
| `ERROR` | `reason`의 안내(브라우저 설치 명령 등)를 전한다 |

종료 코드 3은 판정은 `OK`인데 저장하지 못한 경우다(같은 이름 파일이 있음 등, `reason` 참고).

## 여러 편일 때
- 한 번에 한 편씩 차례로 받는다. 동시에 여러 doi-get을 돌리지 않는다(doi-get이 요청 사이 3~5초를 스스로 둔다).
- 한 리서치에서 10편을 넘게 받게 되면 먼저 사용자에게 목록을 보이고 확인받는다. 몰아 받으면 출판사가 기관 전체를 막을 수 있다.

## 지킬 것
- 자격증명을 묻거나 대신 입력하지 않는다. 비밀번호 입력은 사용자가 `! doi-get vault set`으로 한다.
- 실패한 로그인과 캡차를 되풀이하거나 우회하지 않는다.
- 받은 PDF를 공개 저장소(이 gudals 저장소 포함) 안에 두지 않는다.

## 설치(사용자에게 안내)
```
uv tool install "git+https://github.com/Gudals0320/gudals#subdirectory=doi-get" --with-executables-from playwright
playwright install chromium
doi-get vault set
doi-get login --check
```
