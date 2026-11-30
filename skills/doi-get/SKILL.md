---
name: doi-get
description: DOI 하나로 한양대 기관 인증(서울 → ERICA)이나 오픈 액세스를 거쳐 논문 PDF를 받는다. 사용자가 DOI나 doi.org 주소를 주며 논문 PDF를 받아 달라·구할 수 있는지 봐 달라·읽어 달라고 할 때 쓴다. Use when given a DOI and asked to download or access the paper PDF.
---

# doi-get으로 논문 PDF 받기

## 먼저 확인

`doi-get --version`이 실패하면 설치돼 있지 않다. 사용자에게 안내하고 멈춘다(직접 설치하지 않는다).

```
uv tool install "git+https://github.com/Gudals0320/gudals#subdirectory=doi-get" --with-executables-from playwright
playwright install chromium
doi-get vault set        # 사용자가 직접: 도서관 아이디·비밀번호를 OS 보안 저장소에
doi-get login --check
```

`vault set`은 비밀번호를 숨겨 입력받으므로 사용자가 `! doi-get vault set`으로 직접 친다. 자격증명을 묻거나 대신 넣지 않는다.

## 쓰기

```
doi-get <DOI|doi.org URL> --json [-o <폴더/>] [--no-save] [--campus seoul|erica|auto]
```

- 늘 `--json`을 붙여 `code`, `file`, `pdf_url`, `manual_url`, `reason`, `alternatives`를 읽는다.
- 저장 자리를 정하려면 `-o <폴더>/`(끝에 `/`)를 준다. 없으면 설정의 `download_dir`이나 OS 다운로드 폴더에 제목 이름으로 저장된다.
- 받을 수 있는지만 볼 때는 `--no-save`.

## 판정 코드와 다음 할 일

| code | 뜻 | 다음 |
|---|---|---|
| `OK` / `OPEN_ACCESS` | 받았다(종료 0) | `file` 경로를 알리고, 읽어 달라는 요청이면 parse-cli 스킬로 `parse-cli read <file>` |
| `NOT_SUBSCRIBED` | 두 캠퍼스 모두 구독 안 함 | `alternatives`(원문복사, 저자 요청, 공개 버전)를 전한다 |
| `AUTH_FAILED` | 로그인 실패 | 사용자에게 `doi-get vault set`을 안내한다. **다시 시도하지 않는다**(다섯 번 틀리면 계정이 잠긴다) |
| `BLOCKED` | 봇 차단·캡차 | `manual_url`을 주고 사용자가 브라우저로 열게 한다. 캡차를 우회하지 않는다 |
| `NOT_FOUND` | DOI가 없거나 PDF 위치를 못 찾음 | DOI를 확인하게 한다 |
| `ERROR` | 네트워크·설정·브라우저 미설치 | `reason`의 안내(설치 명령 등)를 전한다 |

종료 코드 3은 판정은 `OK`인데 저장을 못 한 경우다(`reason` 참고).

## 지킬 것

- 한 번에 DOI 하나씩, 사이에 간격을 둔다. 여러 DOI를 한꺼번에 돌리지 않는다(기관 전체가 출판사에 차단될 수 있다).
- 실패한 로그인을 되풀이하지 않는다.
- 받은 PDF를 저장소 안에 두지 않는다.
