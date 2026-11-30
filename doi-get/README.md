# doi-get

DOI 하나를 넣으면 한양대학교 기관 인증(서울 백남학술정보관 → ERICA학술정보관)으로 논문 PDF를 받아 저장하는 명령줄 도구.

- DOI를 Crossref에서 찾아 출판사·저널·제목을 알아낸다.
- Unpaywall에 공개 버전이 있으면 로그인 없이 그 PDF를 받는다. 공개 주소가 PDF를 주지 않으면(안내 페이지, 403 등) 캠퍼스 경로로 넘어간다.
- 없으면 도서관에 로그인하고 OpenAthens 학외접속으로 출판사 페이지를 열어 PDF 주소를 찾는다. 서울에서 구독하지 않으면 ERICA로 한 번 더 시도한다.
- 자동화 브라우저를 막는 출판사는 Aside 브라우저가 깔려 있으면 그 브라우저(사용자의 실제 브라우저)로 연다(아래 "실제 브라우저").
- 결과를 판정 코드 하나와 PDF 주소로 내고, `OK`·`OPEN_ACCESS`면 PDF를 파일로 저장한다(아래 "PDF 저장"). `--no-save`를 주면 판정만 한다.

## 설치

Python 3.11 이상과 uv가 필요하다. PyPI에는 올리지 않았으므로 저장소를 받아 설치한다.

```
git clone https://github.com/Gudals0320/gudals
cd gudals/doi-get
uv tool install . --with-executables-from playwright
playwright install chromium
```

출판사 페이지는 Playwright가 띄우는 Chromium으로 연다. 패키지에 브라우저가 들어 있지 않아 위 둘째 줄로 한 번 받아야 한다.

`uv tool install .`처럼 덧붙임 없이 설치하면 `playwright` 명령이 PATH에 생기지 않는다. 이때는 브라우저가 필요한 순간 doi-get이 `ERROR`와 함께 그 설치 환경의 파이썬으로 칠 명령을 그대로 알려 준다. 예(Windows, uv tool):

```
[ERROR] 오류가 났습니다: 브라우저(Chromium)가 설치돼 있지 않습니다. 이 명령을 한 번 실행하세요: C:\Users\<사용자>\AppData\Roaming\uv\tools\doi-get\Scripts\python.exe -m playwright install chromium
```

## 처음 쓰는 법

```
doi-get vault set          # 한양대 도서관 아이디·비밀번호를 OS 보안 저장소에 넣는다(비밀번호는 화면에 보이지 않음)
doi-get login --check      # 로그인되는지 확인하고 세션을 저장한다
doi-get 10.1038/nature14539
```

오픈 액세스 확인을 쓰려면 설정 파일에 `unpaywall_email`을 넣는다(아래 "설정 파일"). 넣지 않으면 오픈 액세스 확인을 건너뛰고 바로 캠퍼스로 시도한다.

## 명령

```
doi-get <DOI|doi.org URL> [-o 경로] [--no-save] [--campus seoul|erica|auto] [--json] [--verbose]
doi-get login --check
doi-get vault set|clear
```

| 명령·선택 | 뜻 |
|---|---|
| `<DOI>` | `10.1038/nature14539` 같은 DOI 또는 `https://doi.org/...` 주소 |
| `-o`, `--output <경로>` | 저장 자리. 있는 폴더이거나 끝이 `/`·`\`이면 그 폴더 안에 자동 이름으로, 그 밖에는 그 파일 이름으로 저장한다(확장자가 없으면 `.pdf`를 붙인다). 없는 폴더는 만든다 |
| `--no-save` | PDF를 저장하지 않고 판정만 한다(PDF 주소는 앞부분만 받아 확인하고 버린다) |
| `--campus auto` | 기본값. 설정의 순서(기본 서울 → ERICA)대로 시도한다. 앞 캠퍼스가 `NOT_SUBSCRIBED`일 때만 다음으로 넘어간다 |
| `--campus seoul`, `--campus erica` | 그 캠퍼스 하나만 시도한다 |
| `--json` | 판정 결과를 JSON으로 낸다 |
| `-v`, `--verbose` | 자세한 로그를 표준 오류로 내고, 시도한 경로를 늘 보인다 |
| `--version` | 판 번호 |
| `login --check` | 자격증명이 어디서 오는지, 저장한 세션이 살아 있는지 보이고, 없거나 만료됐으면 한 번 로그인해 세션을 저장한다 |
| `vault set` | 자격증명을 OS 보안 저장소에 넣는다. 저장해 둔 세션은 지운다 |
| `vault clear` | 보안 저장소의 자격증명과 저장한 세션을 지운다 |

## 판정 코드

| 코드 | 뜻 | 함께 보이는 것 |
|---|---|---|
| `OK` | PDF 접근 성공 | 어느 캠퍼스를 통했는지, PDF 주소, 저장한 파일 경로 |
| `OPEN_ACCESS` | 인증 없이 받을 수 있음 | 공개 PDF 주소, 저장한 파일 경로 |
| `NOT_SUBSCRIBED` | 서울과 ERICA 모두 구독하지 않거나 해당 연도가 구독 범위 밖 | 출판사·저널 이름, 시도한 경로, 대안(원문복사서비스, 저자 요청, 오픈 액세스 버전) |
| `AUTH_FAILED` | 로그인 실패(비밀번호 오류, 계정 잠금, 2단계 인증 요구) | 원인과 `doi-get vault set` 안내 |
| `BLOCKED` | 봇 차단, 캡차, 출판사의 비정상 접근 차단. 실제 브라우저가 있으면 그것으로도 사람 확인을 넘지 못했을 때 | 직접 열 학외접속 주소(브라우저에서 열고 도서관 계정으로 로그인) |
| `NOT_FOUND` | DOI가 없거나 PDF 위치를 찾지 못함 | DOI 확인, 지원하지 않는 출판사일 수 있음 |
| `ERROR` | 네트워크 오류, 설정 파일 오류, 브라우저 미설치 등 | 원인. 자세한 내용은 `--verbose` 로그 |

`AUTH_FAILED`·`BLOCKED`·`NOT_FOUND`·`ERROR`는 다음 캠퍼스로 넘어가지 않고 바로 알린다. 틀린 비밀번호로 다시 로그인하지 않는다(도서관 계정은 다섯 번 틀리면 10분 동안 잠긴다).

## 종료 코드

| 코드 | 언제 |
|---|---|
| 0 | `OK`, `OPEN_ACCESS`(저장했거나 `--no-save`) |
| 1 | 그 밖의 판정 |
| 2 | 잘못된 사용법(인자 오류) |
| 3 | `OK`, `OPEN_ACCESS`인데 PDF를 저장하지 못함(`-o`로 준 파일이 이미 있음, 쓸 수 없는 폴더 등). 판정 코드는 그대로이고 까닭은 `reason`과 "저장하지 못했습니다:" 줄에 있다 |

## 출력

사람이 읽는 출력:

```
$ doi-get 10.1038/nature14539
[OK] 서울 경로로 PDF에 접근했습니다.
DOI: 10.1038/nature14539
제목: Deep learning
출판사: Springer Science and Business Media LLC
저널: Nature
PDF: https://www.nature.com/articles/nature14539.pdf
저장: C:\Users\<사용자>\Downloads\Deep learning.pdf
```

`--json`은 키 열두 개를 늘 같은 순서로 낸다. 없는 값은 `null`이나 빈 목록이다. 아래는 서울에서는 구독 권유 화면이 나오고 ERICA로 된 경우의 꼴이다.

```json
{
  "code": "OK",
  "doi": "10.1038/nature14539",
  "campus": "erica",
  "pdf_url": "https://www.nature.com/articles/nature14539.pdf",
  "file": "/home/<사용자>/Downloads/Deep learning.pdf",
  "manual_url": null,
  "publisher": "Springer Science and Business Media LLC",
  "journal": "Nature",
  "title": "Deep learning",
  "reason": null,
  "attempts": [
    {
      "campus": "seoul",
      "code": "NOT_SUBSCRIBED",
      "reason": "구매·구독 권유 화면('buy this article')",
      "url": "https://www.nature.com/articles/nature14539"
    },
    {
      "campus": "erica",
      "code": "OK",
      "reason": null,
      "url": "https://www.nature.com/articles/nature14539"
    }
  ],
  "alternatives": []
}
```

| 키 | 뜻 |
|---|---|
| `code` | 판정 코드 |
| `doi` | 정리한 DOI |
| `campus` | `OK`일 때 통한 캠퍼스(`seoul`, `erica`) |
| `pdf_url` | `OK`·`OPEN_ACCESS`일 때 PDF 주소 |
| `file` | 저장한 PDF 파일 경로. 저장하지 않았거나(`--no-save`, 다른 판정) 저장하지 못했으면 `null` |
| `manual_url` | `BLOCKED`일 때 사용자가 브라우저로 직접 열 학외접속 주소. 다른 판정에서는 `null` |
| `publisher`, `journal`, `title` | Crossref에서 가져온 값 |
| `reason` | 판정 이유. `OK`·`OPEN_ACCESS`인데 저장하지 못했으면 "PDF를 저장하지 못했습니다: <까닭>" |
| `attempts` | 캠퍼스별 시도(`campus`, `code`, `reason`, `url`) |
| `alternatives` | `NOT_SUBSCRIBED`일 때 대안 |

## 설정 파일

자리: Windows는 `%APPDATA%\doi-get\config.toml`, 그 밖에는 `$XDG_CONFIG_HOME/doi-get/config.toml`(없으면 `~/.config/doi-get/config.toml`). 파일이 없으면 기본값으로 돈다. 모르는 키나 틀린 값이 있으면 `ERROR`로 무엇이 틀렸는지 알린다.

```toml
campus_order = ["seoul", "erica"]   # --campus auto의 순서. 하나만 둘 수도 있다
open_access = true                  # Unpaywall로 공개 버전을 먼저 찾을지
unpaywall_email = "you@example.com" # Unpaywall이 요청마다 받는 연락 이메일. 없으면 오픈 액세스 확인을 건너뛴다
request_interval = [3, 5]           # 바깥 요청 사이 간격(초, [최소, 최대])
fallback_browser = "auto"           # 차단 대체 경로의 실제 브라우저: "auto", "aside", "none"
challenge_popup = true              # 사람 확인 화면을 마우스 옆 새 작은 브라우저 창으로 띄울지
# download_dir = "~/Papers"         # PDF를 저장할 폴더(-o가 없을 때). 없으면 OS의 다운로드 폴더
```

| 키 | 기본값 | 꼴 |
|---|---|---|
| `campus_order` | `["seoul", "erica"]` | `"seoul"`, `"erica"` 가운데 겹치지 않게 고른 목록 |
| `open_access` | `true` | `true` 또는 `false` |
| `unpaywall_email` | 없음 | 이메일 주소 문자열 |
| `request_interval` | `[3, 5]` | 숫자 두 개, 0 이상, 최소 ≤ 최대 |
| `download_dir` | 없음(OS의 다운로드 폴더) | 폴더 경로 문자열(`~` 쓸 수 있음). `-o`가 없을 때 PDF를 이 폴더에 저장한다. 없는 폴더는 만든다 |
| `fallback_browser` | `"auto"` | `"auto"`(`aside` 명령이 있으면 쓴다), `"aside"`(없으면 경고하고 없이 간다), `"none"`(쓰지 않는다) |
| `challenge_popup` | `true` | `true` 또는 `false`. 사람 확인 화면을 마우스 옆 새 작은 Aside 창으로 띄워 맨 앞에 두고, 끝나면 그 창만 닫는다(Windows에서만). 사용자의 Aside 창은 옮기지 않는다 |

## 환경변수

| 이름 | 뜻 |
|---|---|
| `DOIGET_HYU_ID`, `DOIGET_HYU_PASSWORD` | 도서관 아이디·비밀번호. 둘 다 있으면 OS 보안 저장소보다 먼저 쓴다(서버·CI용) |
| `DOIGET_CONFIG_DIR` | 설정 폴더를 바꾼다. `config.toml`과 `session/`을 이 폴더에서 찾는다 |

## 무엇이 어디에 저장되나

| 무엇 | 자리 |
|---|---|
| 아이디·비밀번호 | OS 보안 저장소(Windows 자격 증명 관리자, macOS 키체인, Linux Secret Service). 서비스 이름 `doi-get`. `doi-get vault set`으로 넣고 `vault clear`로 지운다 |
| 도서관 세션(로그인 토큰) | 설정 폴더 아래 `session/library-token.json`. Windows 밖에서는 소유자만 읽게 권한을 둔다. 살아 있으면 다음 실행에서 다시 로그인하지 않고, 만료됐으면 저장한 자격증명으로 한 번 다시 로그인한다 |
| 출판사 쿠키 | 창 없는 브라우저는 저장하지 않는다(캠퍼스마다 새 컨텍스트를 열고 끝나면 닫는다). 실제 브라우저(Aside)로 연 출판사의 쿠키는 그 브라우저 프로필에 남는다 |
| PDF | `-o` > 설정 `download_dir` > OS의 다운로드 폴더(아래 "PDF 저장"). `--no-save`면 저장하지 않는다 |

로그와 출력에는 비밀번호, 토큰, 쿠키, OpenAthens 세션 시작 주소의 일회용 값을 가려서(`***`) 남긴다. 결과의 `pdf_url`은 열 수 있게 출판사 파일 주소의 서명 값(Elsevier의 `md5`·`pid` 같은)을 그대로 두고, 로그에서만 가린다.

## PDF 저장

`OK`·`OPEN_ACCESS`면 PDF를 파일로 저장한다. `--no-save`를 주면 저장하지 않고 판정만 한다.

- 자리: 명령줄 `-o` > 설정 `download_dir` > OS의 다운로드 폴더. OS의 다운로드 폴더는 Windows에서는 알려진 폴더(사용자가 옮겼으면 옮긴 자리, 못 찾으면 `~\Downloads`), macOS는 `~/Downloads`, Linux는 `xdg-user-dir DOWNLOAD`(정해 두지 않았으면 `~/Downloads`).
- `-o`가 있는 폴더이거나 끝이 `/`·`\`이면 그 폴더 안에 자동 이름으로, 그 밖에는 그 파일 이름으로 저장한다. 확장자가 없으면 `.pdf`를 붙인다. 없는 폴더는 만든다.
- 자동 이름: 논문 제목(Crossref)으로 짓는다. 파일 이름에 못 쓰는 글자(`< > : " / \ | ? *`, 제어 문자)는 빈칸으로 바꾸고, 앞뒤 점과 빈칸을 떼고, 길면 120자 안에서 낱말 경계로 자른다. Windows 예약 이름(`CON`, `NUL`, `COM1` 같은)은 뒤에 `_`를 붙인다. 제목이 없으면 DOI로 짓는다(`/`는 `_`). 같은 이름이 있으면 `이름 (2).pdf`처럼 번호를 붙인다.
- 이미 있는 파일은 덮어쓰지 않는다. `-o`로 준 파일이 이미 있으면 PDF를 받지 않고(판정만 한다) 종료 코드 3과 함께 무엇이 있는지 알린다.
- 받은 내용은 `Content-Type: application/pdf`이고 `%PDF`로 시작해야 저장한다. 저장 폴더에 임시 파일(`.doi-get-….part`)로 쓰고 `%PDF`를 다시 확인한 뒤 이름을 바꿔 완성하므로, 도중에 끊기거나 PDF가 아니면 파일이 남지 않는다. 200MB보다 큰 PDF는 저장하지 않는다.
- 출판사에는 PDF를 한 번만 요청한다. 창 없는 브라우저는 판정에 쓰는 같은 응답을 저장한다. 실제 브라우저(Aside)는 PDF를 띄운 탭 안에서 한 번 받아 그 내용으로 판정하고 저장한다(브라우저의 내려받기를 쓰지 않아 사용자의 다운로드 폴더에 사본이 생기지 않는다). 공개 PDF는 HTTP로 한 번 받는다.

## 되는 출판사와 안 되는 출판사

서울 지점으로 실제 확인한 결과다(창 없는 브라우저는 서울·ERICA 같음).

| 출판사 | 창 없는 브라우저 | 실제 브라우저(Aside) |
|---|---|---|
| Nature 계열 | 끝까지 된다. 구독하지 않는 저널은 `NOT_SUBSCRIBED` | 쓰지 않는다 |
| Springer(link.springer.com, 논문과 책의 장) | 끝까지 된다. 구독하지 않으면 `NOT_SUBSCRIBED` | 쓰지 않는다 |
| Elsevier(ScienceDirect) | 막힌다 | 처음부터 실제 브라우저로 열어 `OK` |
| IEEE Xplore | 막힌다 | 처음부터 실제 브라우저로 열어 `OK` |
| Wiley | 막힌다(Cloudflare 확인 화면) | 처음부터 실제 브라우저로 열어 `OK` |
| ACS | PDF 주소에서 막힌다 | 처음부터 실제 브라우저로 열어 `OK`(PDF 주소에서 확인 화면이 뜰 수 있다) |
| Taylor & Francis | 막힌다(Cloudflare 확인 화면) | 처음부터 실제 브라우저로 연다. 논문 페이지까지 확인했고 PDF 주소는 아직 확인하지 못했다 |

위 목록 밖의 출판사는 페이지의 `citation_pdf_url` 태그로 PDF 주소를 찾는다. 태그가 없거나 학외접속이 그 주소를 받지 않으면 `NOT_FOUND`가 난다.

## 실제 브라우저

Elsevier, IEEE, Wiley, ACS, Taylor & Francis는 자동화 브라우저(Playwright가 띄우는 창 없는 Chromium)를 막는다. Aside가 깔려 있어 `aside` 명령이 PATH에 있으면, doi-get은 이 출판사들을 처음부터 Aside(사용자가 평소 쓰는 브라우저)로 연다. 다른 출판사도 창 없는 브라우저가 막히면 Aside로 한 번 더 연다. Aside는 선택 기능이고 `fallback_browser = "none"`으로 끈다.

- doi-get은 Aside에 탭을 열어 읽고 닫는다. 다른 탭·기록·쿠키는 건드리지 않는다. 연 출판사의 쿠키는 그 브라우저에 남는다.
- doi-get이 읽는 탭은 Aside 창의 뒤쪽 탭이라 브라우저가 그리지 않고, 사람 확인 위젯도 뜨지 않는다. 그래서 사람 확인 화면(Cloudflare "Verify you are human", ScienceDirect "Are you a robot?" 같은 화면)이 뜨면 doi-get은 Windows에서 그 확인 화면 주소를 **새 Aside 창**(Aside 실행 파일에 `--new-window`)으로 띄우고, 그 창을 마우스 옆 작은 창(약 720×460)으로 맨 앞에 둔 뒤 표준 오류에 "마우스 옆에 뜬 작은 Aside 창에서 사람 확인을 눌러 주세요(100초 기다립니다)."를 터미널 벨과 함께 낸다. 확인 칸이 보이게 스크롤만 한다.
- 확인이 넘어가면 그 창을 곧바로 닫고, doi-get의 탭으로 같은 주소를 다시 열어 판정을 마저 한다(통과 쿠키는 브라우저 프로필에 남는다). 시간이 다 되거나, 사용자가 그 창을 닫거나, 도중에 멈추면(Ctrl+C 포함) 그 창을 닫고 `BLOCKED`로 끝난다. doi-get은 자기가 띄운 그 창만 닫고(창 닫기 메시지), 사용자의 다른 Aside 창·탭은 옮기거나 닫지 않는다. 띄운 뒤 새 창이 정확히 하나 생기고 그 창의 탭이 띄운 주소일 때만 자기 창으로 본다.
- 새 창을 띄우지 못하면(다른 OS, Aside 창을 찾지 못함, `challenge_popup = false`) 창을 띄우거나 옮기지 않고 "Aside에서 '<탭 제목>' 탭을 열어 사람 확인을 눌러 주세요(…)"로 알린다. 그 탭을 눌러 앞으로 가져오면 확인 칸이 그려진다.
- **확인은 사용자가 직접 누른다.** doi-get은 누르거나 풀지 않고, 페이지나 브라우저에 클릭·키 입력을 보내지 않는다.
- 확인 화면은 한 번 넘으면 한동안 다시 뜨지 않는 경우가 많다(Cloudflare 쿠키). 스스로 넘어가는 확인 화면도 있다.
- Aside가 없거나 꺼져 있고 출판사가 막으면 `BLOCKED`와 함께 직접 열 학외접속 주소(`manual_url`)를 알린다. 그 주소를 자기 브라우저에서 열면 OpenAthens의 "Choose how to sign in" 화면이 나오고, 소속 도서관(백남학술정보관 또는 ERICA학술정보관)으로 로그인하면 논문 페이지로 간다.

## 예절

- 바깥으로 나가는 요청 사이에 3~5초 간격을 둔다(`request_interval`). 간격을 줄이지 않는 것을 권한다.
- 한 번에 DOI 하나만 받는다. 여러 DOI를 한꺼번에 받는 기능은 두지 않았고, 스크립트로 되풀이해 돌리지 않는다. 출판사가 과도한 다운로드를 감지하면 한양대 전체의 접근이 차단될 수 있다.
- 캡차나 사람 확인 화면을 기계로 풀거나 우회하지 않는다(스텔스, 지문 위장, 자동 풀이 없음). 실제 브라우저에서는 사용자가 직접 누를 때까지 기다리고, 넘어가지 않으면 `BLOCKED`로 알린다.
- 자동화 브라우저를 막는다고 알려진 출판사는 실제 브라우저가 있으면 창 없는 브라우저로 두드리지 않는다(막힐 줄 알면서 두드리면 그 IP의 평판만 나빠진다).

## 이용 안내

개인 이용을 전제로 한다. 받은 PDF를 재배포하지 않는다. 대량 다운로드에 쓰지 않는다. 출판사와 도서관의 이용 조건은 기관의 구독 계약을 따른다.

## 다른 기관

기관마다 다른 값(도서관 API 주소, OpenAthens 지점 값, 학외접속 주소 규칙, 화면 문구)은 패키지 안 `doi_get/institutions/*.toml`(`hanyang-seoul.toml`, `hanyang-erica.toml`)에 있다. 같은 방식(Pyxis 도서관 API와 OpenAthens)을 쓰는 기관은 이 파일을 하나 더 써서 더한다. 지금은 캠퍼스 이름(`seoul`, `erica`)이 코드에도 정해져 있어 새 이름을 쓰려면 `config.py`도 함께 고쳐야 한다.

## 개발

```
uv sync
uv run pytest
uv run ruff check .
```

시험은 저장한 예시 응답(`tests/fixtures/`)으로 돌고 실제 네트워크를 쓰지 않는다. 목표와 결정은 [docs/BRIEF.md](docs/BRIEF.md), 구조는 [docs/ARCH.md](docs/ARCH.md), 할 일은 [docs/PLAN.md](docs/PLAN.md)에 있다.
