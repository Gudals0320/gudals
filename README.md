# gudals

논문을 다루는 도구 모음. 각 도구는 따로 설치해 쓸 수 있는 명령줄 프로그램이고, 저장소 전체는 그 도구들을 Claude Code가 알아서 쓰게 하는 플러그인이다.

| 폴더 | 명령 | 하는 일 |
|---|---|---|
| [`doi-get/`](doi-get/) | `doi-get` | DOI 하나로 한양대 기관 인증(서울 → ERICA)이나 오픈 액세스를 거쳐 논문 PDF를 받는다 |
| [`parser/`](parser/) | `parse-cli`, `paperparse` | 논문 PDF·arXiv·Office 문서를 AI가 싸게 읽는 Markdown으로 바꾼다(arXiv HTML 우선, 없으면 로컬 MinerU) |

## Claude Code 플러그인으로

공식 플러그인 마켓플레이스에는 올리지 않았다. 이 저장소 자체를 마켓플레이스로 더해 설치한다.

```
/plugin marketplace add Gudals0320/gudals
/plugin install gudals@gudals
```

플러그인은 스킬 두 개를 준다.

- `gudals:doi-get`: 논문을 찾다가 초록·페이월에서 막히면 묻지 않고 DOI로 원문 PDF를 받아 와 원문으로 이어 간다.
- `gudals:parse-cli`: 오래 두고 다시 읽을 논문을 Markdown으로 보존한다. 요청하면 바로(폴더 일괄 변환 포함), 같은 PDF를 거듭 읽는 등 보존할 만해 보이면 먼저 제안한다. 한 번 훑을 PDF는 그냥 읽는다.

둘은 이어진다: 리서치 중 막힌 논문을 doi-get이 받아 오고, 그 논문을 계속 다루게 되면 parse-cli가 보존을 제안한다. 플러그인은 명령을 안내할 뿐 설치하지 않으므로 아래처럼 도구를 먼저 깐다.

## 따로 설치

```
# doi-get
uv tool install "git+https://github.com/Gudals0320/gudals#subdirectory=doi-get" --with-executables-from playwright
playwright install chromium

# parse-cli (arXiv 입력은 바로 된다. 그 밖의 PDF는 로컬 GPU의 MinerU가 필요하다: parser/README.md)
uv tool install "git+https://github.com/Gudals0320/gudals#subdirectory=parser"
```

각 도구의 자세한 사용법·설정·한계는 [doi-get/README.md](doi-get/README.md), [parser/README.md](parser/README.md)에 있다.

## 저장소

- 두 도구는 원래 따로 개발한 저장소였고, 커밋 이력을 그대로 둔 채 이 저장소의 하위 폴더로 합쳤다(`git subtree`). 이제 이 저장소에서만 관리한다.
