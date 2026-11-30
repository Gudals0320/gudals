# 브라우저 스냅샷 예시 응답

가짜 브라우저(`tests/browser_fakes.py`)가 돌려주는 페이지 스냅샷과 PDF 확인 결과.

- 페이지: `<이름>.json`(끝 주소 `url`, `status`, `title`, 거친 주소 `chain`, 보이는 글 `text`)과 `<이름>.html`.
- PDF 확인: `<이름>.json`(`url`, `status`, `content_type`, 내용 앞부분 `head`. latin-1 글자로 적는다).

판정에 필요한 부분만 남겨 줄였고 이름·IP·참조 번호·토큰 같은 값은 지웠다.

| 파일 | 출처 |
|---|---|
| `nature_article`, `nature_pdf` | 실제 응답(서울 세션으로 연 10.1038/nature14539)을 줄임 |
| `sciencedirect_blocked` | 실제 응답(headless Chromium으로 연 10.1016/j.cell.2018.02.010, HTTP 403)을 줄임 |
| `nature_paywall`, `nature_paywall_pdf` | Nature 구매 권유 화면을 본떠 손으로 만듦(구독하지 않는 논문은 열어 보지 않았다) |
| `springer_article`, `springer_pdf` | 실제 응답(서울 세션으로 연 10.1007/s11263-015-0816-y)을 줄임 |
| `springer_paywall`, `springer_paywall_pdf` | 실제 응답(서울 세션으로 연 10.1134/s1061830920080082, 구매 권유)을 줄임. PDF 주소는 `text/html`을 줬고 그 앞부분은 손으로 채움 |
| `ieee_blocked` | 실제 응답(headless Chromium이 세션 시작 뒤 닿은 wayf.jsp, HTTP 418 "Unusual Traffic Detected")을 줄임. 지원 번호는 지움 |
| `ieee_article`, `ieee_pdf` | IEEE 논문 페이지(citation_pdf_url 없음)와 getPDF.jsp 응답을 본떠 손으로 만듦(IEEE가 자동화 브라우저를 막아 실제로는 보지 못했다) |
| `openathens_404`, `openathens_login` | OpenAthens 화면을 본떠 손으로 만듦(실제로는 아직 보지 못했다) |
| `wiley_blocked` | 실제 응답(서울 세션 시작이 닿은 Wiley `/action/ssostart`, 10.1002/anie.201915233, headless Chromium, HTTP 403 Cloudflare 확인 화면)을 줄임 |
| `tandf_blocked` | 실제 응답(서울 세션 시작이 닿은 T&F `/action/ssostart`, 10.1080/01621459.2020.1759990, HTTP 403 Cloudflare 확인 화면)을 줄임 |
| `acs_article` | 실제 응답(서울 세션으로 연 10.1021/jacs.9b11333, 구독 표시 'Subscribed')을 줄임: citation 태그와 앞부분 글만 남김 |
| `acs_blocked` | 실제 응답(ERICA 세션 시작이 닿은 ACS `/Shibboleth.sso/Login`, 10.1021/acs.iecr.8b05933, HTTP 403 Cloudflare 확인 화면)을 줄임 |
| `acs_pdf_blocked` | 실제 응답(`acs_article`의 citation_pdf_url, HTTP 403)의 주소·상태에 `acs_blocked`와 같은 꼴의 Cloudflare 화면을 머리로 넣음(그때 머리 전체는 저장하지 않았다) |
| `acs_pdf` | `acs_article`의 PDF 주소가 PDF를 준다고 보고 손으로 만듦(실제로는 Cloudflare에 막혀 보지 못했다) |

| `sciencedirect_article`, `sciencedirect_pdf` | 실제 응답(서울 세션으로 실제 브라우저 Aside에서 연 10.1016/j.cell.2018.02.010)을 줄임: citation 태그, 이 논문과 추천 논문의 `pdfft` 링크(md5·pid 값은 지움), 앞부분 글. PDF 주소의 서명 값은 지움 |
| `sciencedirect_challenge` | ScienceDirect의 Cloudflare 사람 확인 화면(한국어 제목 "잠시만 기다리십시오…")을 본떠 손으로 만듦 |
| `wiley_article`, `wiley_pdf` | 실제 응답(서울 세션으로 Aside에서 연 10.1002/anie.201915233)을 줄임: `citation_pdf_url`이 읽기 화면(`/doi/pdf/`)을 가리키고 PDF는 `/doi/pdfdirect/` |

실제 브라우저(Aside)의 가짜는 `tests/aside_fakes.py`에 있고, 위 스냅샷을 aside repl이 돌려주는 꼴(dict)로 바꿔 쓴다.

새 출판사(M4)는 `<출판사>_article`, `<출판사>_pdf`처럼 같은 꼴로 더한다.
