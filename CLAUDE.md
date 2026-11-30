# gudals

논문 도구 모노레포이자 Claude Code 플러그인(`gudals`).

## 구조

- `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`: 플러그인과 마켓플레이스(같은 저장소, `source: "./"`).
- `skills/<이름>/SKILL.md`: 플러그인 스킬. 도구의 명령·출력·종료 코드가 바뀌면 같이 고친다.
- `doi-get/`, `parser/`: 따로 설치되는 Python 패키지. 각자 `pyproject.toml`, 가상환경, 시험, 문서를 가진다. 그 폴더 안의 규칙(`doi-get/CLAUDE.md`, `doi-get/docs/`, `parser/docs/`)을 따른다.
- 하위 프로젝트 사이에 코드 의존을 만들지 않는다. 둘을 잇는 일은 스킬(명령 수준)에서 한다.

## 역할

- 루트 세션이 gudals head다: 플러그인 층(스킬, 매니페스트, 루트 문서), 두 프로젝트를 잇는 일을 맡는다.
- 한 프로젝트 안의 긴 개발은 그 폴더를 작업 폴더로 하는 head(`atrium child <프로젝트>-head --cwd <폴더>`)나 워크트리 워커에게 맡긴다. 워커는 맡은 하위 폴더 밖을 고치지 않는다.

## 개발

- doi-get: `cd doi-get && uv sync && uv run pytest && uv run ruff check .`
- parser: `cd parser && .envs/base/Scripts/python.exe -m pytest -q` (가상환경 만들기는 `parser/README.md`의 "설치")
- 플러그인: `claude plugin validate .`
- 커밋 메시지는 한국어 한 줄. 한 커밋이 두 하위 프로젝트를 함께 바꾸지 않게 나눈다.
- 가상환경(`.venv`, `.envs`)은 옮기면 깨진다(uv 실행 파일이 절대 경로를 품는다). 폴더를 옮겼으면 다시 설치한다.

## 저장소

- 원격은 GitHub 공개 저장소 `Gudals0320/gudals` 하나다(doi-get, parse-cli의 옛 저장소는 없앤다). 올리는 모든 것이 공개된다. 이름·학번·이메일·IP 같은 개인 값과 실제 토큰을 커밋·문서·예시에 넣지 않는다.
- 공식 플러그인 마켓플레이스·디렉터리에는 올리지 않는다(사용자 결정). `marketplace.json`은 이 저장소에서 직접 설치하기 위한 것이다.
- `origin`에 밀기는 사용자가 시킬 때만 한다.
