# ARCH

코드·데이터·흐름의 지금 구조. 길을 찾는 데 필요한 것만 적고, 조율 값(수치·상한)과 지난 경위는 적지 않는다.

흐름 전체가 돈다. 출판사 규칙은 Elsevier, IEEE, Springer, Wiley, ACS, Taylor & Francis 파일이 있다(Nature는 표준 태그만으로 된다). 창 없는 브라우저로 끝까지 되는 곳은 Nature와 Springer뿐이고, 자동화 브라우저를 막는 다섯 곳은 실제 브라우저(Aside)가 있으면 처음부터 그것으로 연다. 여섯 곳 모두 `OK`까지 실제로 확인했다.

## 흐름

```
DOI
 └─ resolve      표준 DOI 형식으로 정리, Crossref에서 출판사·저널·제목
 └─ openaccess   Unpaywall에 공개 버전이 있으면 그 PDF를 받아 OPEN_ACCESS. PDF를 주지 않으면 캠퍼스로 (설정으로 끌 수 있음)
 └─ 캠퍼스마다 (--campus auto면 서울 → ERICA)
     ├─ auth      도서관 토큰이 살아 있으면 쓰고, 만료됐으면 로그인 API. 그 캠퍼스 지점으로 OpenAthens 세션을 연다
     ├─ institution  논문 주소를 학외접속 주소(redirector)로 변환
     ├─ fetch     브라우저로 논문 페이지 열기. 자동화를 막는 출판사는 실제 브라우저로, 창 없는 브라우저가 막히면 실제 브라우저로 한 번 더(사람 확인은 사용자가 누를 때까지 기다린다)
     ├─ locate    citation_pdf_url 태그 → 출판사별 규칙으로 PDF 주소 찾기
     └─ verdict   판정. 서울이 NOT_SUBSCRIBED일 때만 ERICA로 넘어가고, 그 밖의 결과는 바로 낸다
 └─ save         OK·OPEN_ACCESS면 판정에 쓴 응답의 PDF 전체를 파일로 저장(--no-save면 하지 않음)
 └─ 출력         사람이 읽는 형식 또는 JSON
```

단계는 `pipeline.Stages`에 끼운다: `resolve`(`Resolver`: DOI → `Paper`), `open_access`(`OpenAccessFinder`: `Paper` → 공개 PDF 주소 또는 None), `access`(`CampusAccessor`: `Paper`, 캠퍼스 → `Access`). 단계가 판정을 정해 끝내려면 `StageVerdict`를 던진다. 조립은 `cli.build_stages`가 한다.

공개 PDF 받기는 `download`(`PdfDownloader`: 주소 → PDF 바이트, 아니면 `NotPdf`)다. 저장은 단계가 아니라 `run(saver=)`로 넘긴다(`Saver`: `check`·`save`, 실패는 `SaveFailed`). saver가 있으면 `CampusAccessor`를 `keep_pdf=True`로 불러 `Access.pdf`에 PDF 전체를 받는다.

판정은 PDF 주소에서 받은 내용의 앞부분(`Content-Type`과 `%PDF` 머리)을 보고 한다. 저장할 때는 같은 요청으로 전체를 받아 판정과 저장에 함께 쓰고, `--no-save`면 앞부분만 보고 버린다.

## 출력

`--json`은 키 열두 개를 늘 같은 순서로 낸다: `code`, `doi`, `campus`, `pdf_url`, `file`, `manual_url`, `publisher`, `journal`, `title`, `reason`, `attempts`(캠퍼스별 `campus`·`code`·`reason`·`url`), `alternatives`. `file`은 저장한 PDF 경로이고 저장하지 않았거나 못 했으면 `null`이다. `manual_url`은 `BLOCKED`일 때 사용자가 브라우저로 직접 열 학외접속 주소이고 다른 판정에서는 `null`이다. 없는 값은 `null`이나 빈 목록이다. 종료 코드는 `OK`·`OPEN_ACCESS` 0(저장만 실패했으면 3, 까닭은 `reason`), 그 밖의 판정 1, 잘못된 사용법 2.

## 학외접속 경로

실제 로그인으로 따라가 확인한 것. 주소 앞부분을 바꾸는 프록시가 아니라 OpenAthens 기관 인증이다. 두 캠퍼스는 같은 계정, 같은 도서관 API를 쓰고 OpenAthens 세션을 어느 지점으로 여느냐만 다르다.

1. 로그인: `POST https://lib.hanyang.ac.kr/pyxis-api/api/login`, JSON `{loginId, password, isFamilyLogin: false, isMobile: false}`. 성공이면 `code`가 `success.loggedIn`이고 `data.accessToken`이 온다. 틀리면 HTTP 200에 `success: false`, `code`가 `warning.authentication.invalidCredential.expansion`이고, 다섯 번 틀리면 10분 동안 잠긴다. 화면 폼이나 포털 SSO 리디렉션은 없다.
2. 토큰 쓰기: 요청 머리 `pyxis-auth-token`. 살아 있는지는 `POST /pyxis-api/api/validate`로 본다(`success.loggedIn` 또는 `error.authentication.needLogin`).
3. OpenAthens 세션 시작: `POST /pyxis-api/<홈페이지 번호>/api/oa-auth`, JSON `{returnUrlType, branchId, returnUrlPath}`. 응답의 `data.data.sessionInitiatorUrl`(`login.openathens.net/account/sso?t=…`)을 브라우저로 열면 그 지점의 OpenAthens 세션이 생긴다.

   | 캠퍼스 | 홈페이지 번호 | `branchId` | `returnUrlType` | OpenAthens에 보이는 소속 |
   |---|---|---|---|---|
   | 서울 | 1 | 3 | `PAIKNAM_PROXY` | 백남 (PAIKNAM) |
   | ERICA | 2 | 9 | `ERICA_PROXY` | 에리카 (ERICA) |

   서울 소속 계정으로 두 지점의 세션이 모두 열린다.
4. 논문 열기: `https://go.openathens.net/redirector/hanyang.ac.kr?url=<논문 주소>`. 출판사의 기관 로그인(SAML, 자동 제출 폼)을 거쳐 논문 페이지로 돌아온다. 기관 식별자는 `https://idp.hanyang.ac.kr/entity`.
5. 출판사별로 확인된 것(두 지점 같음):

   | 출판사 | 창 없는 브라우저 | 실제 브라우저(Aside) | PDF 길 |
   |---|---|---|---|
   | Nature 계열 | 끝까지 됨 | 쓰지 않음 | `citation_pdf_url`. 구독하지 않는 저널은 구매 권유 글 |
   | Springer(link.springer.com) | 끝까지 됨 | 쓰지 않음 | Crossref의 `link.springer.com/<DOI>`를 `/article/<DOI>`(책의 장은 `/chapter/<DOI>`)로 바꿔 넘긴다. `citation_pdf_url`. 구독하지 않으면 "This is a preview of subscription content" |
   | Elsevier(ScienceDirect) | 논문 주소에서 403 안내 화면 | 됨. Cloudflare 사람 확인이 뜰 수 있다 | 태그가 없다. 그 논문 PII가 든 `pdfft` 링크(추천 논문의 것도 함께 있다)가 `pdf.sciencedirectassets.com`의 PDF로 간다 |
   | IEEE Xplore | `/servlet/wayf.jsp`에서 HTTP 418 | 됨 | 태그가 없다. `stampPDF/getPDF.jsp?arnumber=` |
   | Wiley | `/action/ssostart`에서 Cloudflare | 됨. Cloudflare가 뜨기도 한다 | `citation_pdf_url`(`/doi/pdf/`)은 읽기 화면이라 `/doi/pdfdirect/`로 고쳐 쓴다 |
   | ACS | 논문 페이지까지 열리고 PDF 주소에서 Cloudflare | 됨. PDF 주소에서 확인 화면이 뜨기도 한다 | `citation_pdf_url` |
   | Taylor & Francis | `/action/ssostart`에서 Cloudflare | 됨 | 태그가 없다. `/doi/pdf/<DOI>`. `?download=true`를 붙이면 파일 내려받기로 바뀐다 |

   실제 브라우저에서도 브라우저 밖 요청(Aside의 `fetch`)으로 PDF 주소를 받으면 403이 난다. PDF 확인은 탭으로 열고 그 탭 안에서 앞부분을 받는다. 저장할 때는 그 탭 안의 요청 한 번으로 전체를 받아 조각으로 넘겨받는다(출판사에는 탭 열기와 이 요청 두 번이 간다. 저장하지 않을 때의 앞부분 요청을 대신하므로 늘지 않는다). 파일 내려받기로 열리는 주소는 쓰지 않는다(Aside에서는 내려받기를 취소해도 파일이 저장된다).

   사람 확인이 뜬 실제 실행에서 끝까지 확인했다(ScienceDirect, 세션 시작 뒤 논문 주소에서 확인 화면): 새 작은 창에 체크박스가 보였고, 사용자가 직접 누르자 창이 닫히고, 논문 페이지와 PDF(`%PDF`)까지 가서 `OK`.

   Aside에서 도구가 연 탭은 뒤쪽 탭이고 앞으로 가져올 수 없으며, 뒤쪽 탭에는 사람 확인 위젯이 그려지지 않는다. 사용자 창의 탭은 스크립트로 닫을 수 없다(떼어지기만 한다). 그래서 사람 확인은 새 창으로 띄우고 창째 닫는다.

   실제 브라우저는 사용자 프로필이라 앞 캠퍼스의 출판사 쿠키가 남는다. 캠퍼스마다 세션 시작 주소를 새로 받아 열어 출판사 로그인을 다시 거치게 한다.

   redirector는 위 출판사의 논문 주소를 받고 `doi.org` 주소는 받지 않는다(출판사 주소로 바꿔서 넘겨야 한다). 로그인 없이 redirector 주소를 열면 OpenAthens의 "백남학술정보관 로그인 / ERICA학술정보관 로그인" 고르기 화면으로 간다. 막는 출판사 다섯 곳의 구독 권유 문구는 구독하지 않는 논문을 열어 보지 못해 확인하지 못한 것이다.

도서관 사이트가 만드는 `gssapps.ebsco-gss.net/openathens/redirector/<번호>?url=` 주소(서울 81401085, ERICA 81401088)는 세션을 연 뒤 위 4번 주소로 넘기는 포장이고, 일부 주소를 404로 만든다. 쓰지 않는다.

## 폴더

```
src/doi_get/
  cli.py            명령 진입: doi-get <DOI>, login --check, vault set|clear, -o·--no-save·--campus·--json·--verbose
  pipeline.py       위 흐름을 캠퍼스 순서대로 돌린다
  campus.py         한 캠퍼스 시도: 토큰 → OpenAthens 세션 → 논문 열기 → PDF 찾기 → 판정
  config.py         config.toml과 사용자 폴더 경로
  save.py           PDF 저장: 자리 정하기(-o > download_dir > OS 다운로드 폴더), 이름 짓기(`file_stem` 하나에 모음), 임시 파일에 쓰고 %PDF 확인 뒤 이름 바꾸기(덮어쓰지 않음)
  resolve.py        DOI 정규화(`normalize_doi`), Crossref 조회(`CrossrefResolver`)
  openaccess.py     Unpaywall 조회(`UnpaywallFinder`). 이메일 설정이 없거나 요청이 실패하면 건너뛴다
  institution.py    기관 설정 읽기(API 주소, 지점 값, 학외접속 주소 규칙)
  institutions/     기관 설정 파일(패키지에 함께 싣는다): hanyang-seoul.toml, hanyang-erica.toml
  auth/
    credentials.py  환경변수 → OS 보안 저장소 순서로 자격증명 읽기
    library.py      도서관 로그인 API, 토큰 확인(`LibraryClient`)
    openathens.py   캠퍼스 지점의 OpenAthens 세션 시작 주소 받기(`session_initiator_url`)
    session.py      토큰 저장·읽기(`TokenStore`), 살아 있는 토큰 얻기(`get_live_token`: 만료되면 다시 로그인)
  fetch/
    http.py         요청 간격을 지키는 HTTP 부품(`HttpClient`, `make_client`)
    browser.py      출판사 구간을 여는 Playwright 부품(`PlaywrightBrowser`). 캠퍼스마다 새 컨텍스트, 페이지 스냅샷, PDF는 앞부분만 보고 버린다. 브라우저가 없으면 설치 명령을 안내한다. 사람 확인을 사용자 앞에 내놓는 고리(`ChallengePresenter.present_challenge`)는 구현이 선택으로 갖는다
    aside.py        실제 브라우저(Aside) 부품(`AsideBrowser`). 캠퍼스마다 `aside repl`을 대화형으로 띄워 주소마다 탭(뒤쪽 탭)을 열고 닫는다. 사람 확인 화면이면 그 주소를 새 작은 Aside 창(앞쪽 탭)으로 마우스 옆에 띄워 알리고, 앞쪽 탭이 넘어가면 그 창을 닫고 뒤쪽 탭으로 다시 열어 판정을 잇는다(`reopen_url`: 일회용 세션 시작 주소는 다시 열지 않는다). 시간 초과·창 닫힘·예외 때도 띄운 창만 닫는다(누르지 않는다)
    window.py       사람 확인 화면을 새 브라우저 창(실행 파일에 `--new-window`)으로 띄워 마우스 옆 작은 창으로 맨 앞에 두고, 끝나면 그 창만 닫는다(`ChallengeWindow`). 실행 전후 새 창이 하나이고 그 탭이 띄운 주소일 때만 자기 창으로 본다. Windows에서만 동작하고 `_win32.py`가 user32를 감싼다
    real.py         실제 브라우저 고르기(`fallback_browser` 값 → 부품). 다른 실제 브라우저는 이 표에 한 줄 더한다
    ratelimit.py    요청 간격
  locate.py         citation_pdf_url 태그 읽기, 없으면 publishers로 넘긴다
  judge.py          받은 내용으로 분류: PDF인지(`is_pdf`), 아니면 차단·OpenAthens 404·로그인 화면·구독 권유(`classify`)
  publishers/       출판사마다 파일 하나에 `PUBLISHER = Publisher(...)`: 호스트, 논문 주소 바꾸기, PDF 주소 규칙(`citation_pdf_url` 고치기 포함), 판정 문구, 자동화 브라우저를 막는지. 사람 확인 문구는 `COMMON.challenge`에 모은다. 파일을 더하면 저절로 등록된다
  verdict.py        판정 코드 일곱 가지, 결과 자료형, 사람용·JSON 출력
  redact.py         로그·출력 마스킹. 결과의 PDF 주소는 열 수 있게 서명 값을 남기고(`public_url`) 로그에서는 가린다(`redact_url`)
tests/
  fixtures/         저장해 둔 예시 응답(crossref, unpaywall, library, pages)
  browser_fakes.py, aside_fakes.py, library_fakes.py   가짜 브라우저·가짜 Aside·가짜 도서관 서버
  test_acceptance.py   BRIEF의 v0 수용 기준 여섯 가지를 cli까지
  test_save.py, test_save_cli.py   PDF 저장(자리, 이름, 덮어쓰지 않기, 오픈 액세스가 PDF가 아닐 때)
scripts/dev_run.py   개발용 실행(secret-run이 준 이름을 도구가 읽는 환경변수로 옮긴다). 패키지에 싣지 않는다
docs/               BRIEF, ARCH, PLAN
```

## 경계

- 기관마다 다른 것(API 주소, 지점 값, 학외접속 주소 규칙, OpenAthens 화면 문구)은 `institutions/*.toml`에만 둔다. 코드에 한양대 주소를 적지 않는다.
- 출판사마다 다른 것은 `publishers/`에만 둔다.
- 자격증명은 `auth/credentials.py`만 읽고, 쿠키 파일은 `auth/session.py`만 읽고 쓴다. 둘 다 리포 밖(OS 보안 저장소, 사용자 설정 폴더)에 있다.
- 바깥으로 나가는 요청은 모두 `fetch/`를 거쳐 속도 제한을 받는다.
- PDF 파일은 `save.py`만 쓴다. 시험은 `save.downloads_dir`을 임시 폴더로 바꿔 실제 다운로드 폴더에 쓰지 않는다.
