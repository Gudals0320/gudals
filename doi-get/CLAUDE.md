# doi-get

DOI 하나로 한양대 기관 인증을 거쳐 논문 PDF를 받는 명령줄 도구. 마일스톤 M0~M5로 v0를 만든다(`docs/PLAN.md`).

## 문서

- `docs/BRIEF.md`: 왜·무엇·정한 것. 여기 적힌 결정과 다르게 하려면 먼저 사용자에게 묻는다.
- `docs/ARCH.md`: 구조. 코드 구조를 바꾸면 같이 고친다.
- `docs/PLAN.md`: 지금 / 다음 / 열린 결정.

세 문서는 지금 상태만 담는다. 끝난 일과 지난 경위는 적지 않는다.

## 역할

- 저장소 루트의 세션이 head다. 마일스톤(보드 레인 `doi-get v0`, `atrium plan`), 작업 맡기기, 세 문서 갱신을 맡는다.
- 워커는 `atrium child --worktree`로 띄운 워크트리에서 맡은 조각만 고치고, 커밋한 뒤 `atrium done`으로 보고한다. `docs/BRIEF.md`·`ARCH.md`·`PLAN.md`는 고치지 않고 바꿀 문장을 보고에 적는다.

## 개발

- 준비 `uv sync`, 시험 `uv run pytest`, 검사 `uv run ruff check .`. 합치기 전에 둘 다 통과해야 한다.
- 사용자에게 보이는 명령줄 글은 한국어, 식별자는 영어, 주석은 짧게 한국어.
- 커밋 메시지는 한국어 한 줄로 무엇이 달라지는지 쓴다.

## 실제 확인

- 실행: `secret-run doi-get -- uv run python scripts/dev_run.py <DOI> --json`. 오픈 액세스 확인을 끄려면 `DOIGET_CONFIG_DIR`을 `open_access = false`인 임시 설정 폴더로 준다.
- 확인된 DOI: `10.1038/nature14539`는 서울·ERICA 모두 `OK`, `10.1038/s44221-023-00112-6`은 둘 다 `NOT_SUBSCRIBED`, `10.1007/s11263-015-0816-y`(Springer)는 `OK`, `10.1016/j.carbon.2026.122184`(Elsevier, 오픈 액세스 아님)와 `10.1016/j.cell.2018.02.010`(Elsevier)과 `10.1080/01621459.2020.1759990`(Taylor & Francis)은 Aside로 `OK`, `10.1371/journal.pcbi.1003285`는 `OPEN_ACCESS`로 저장까지 된다(`10.1371/journal.pone.0000308`은 공개 주소가 HTML을 줘 캠퍼스 경로로 받는다). 실제 확인 때는 `-o <리포 밖 임시 폴더>`를 준다.

## 저장소

- 원격은 GitHub 공개 저장소 `Gudals0320/gudals`(이 폴더는 그 `doi-get/`)이다. 올리는 모든 것이 공개된다. PyPI에는 올리지 않는다(사용자 결정). 이름·학번·이메일·IP 같은 개인 값과 실제 토큰을 예시 응답·문서·커밋 메시지에 넣지 않는다.

## 규칙

- 자격증명, 쿠키, 받은 PDF를 리포에 두지 않는다. 로그와 출력에 자격증명·쿠키 값을 남기지 않는다.
- 이 PC에서 실제 로그인이 필요한 실행은 `secret-run doi-get -- <명령>`으로 한다. `HYU_SSO_ID`·`HYU_SSO_PASSWORD`가 그 프로세스에만 들어간다. 도구가 읽는 이름은 `DOIGET_HYU_ID`·`DOIGET_HYU_PASSWORD`이므로 개발용 실행에서 옮겨 넣는다. 허용 설정은 사용자 승인 없이 바꾸지 않는다.
- 실제 로그인은 한 번 실행에 한 번만 한다. 실패하면 다시 시도하지 말고 멈춰 보고한다(계정이 잠길 수 있다).
- 캡차를 우회하지 않는다. 나오면 멈추고 `BLOCKED`로 보고한다.
- 실제 출판사·도서관으로 나가는 요청은 간격을 두고, 여러 DOI를 한꺼번에 받는 시험을 하지 않는다. 기관 전체가 차단될 수 있다.
- 테스트는 저장한 예시 응답(`tests/fixtures/`)으로 돌린다. 실제 네트워크를 쓰는 테스트는 따로 표시해 기본 실행에서 뺀다.
- 한양대에만 해당하는 값은 `src/doi_get/institutions/*.toml`에, 출판사에만 해당하는 규칙은 `src/doi_get/publishers/`에 둔다.
