# gudals

논문을 다루는 도구 모음. 각 도구는 따로 설치해 쓸 수 있는 명령줄 프로그램이고, 저장소 전체는 그 도구들을 Claude Code가 알아서 쓰게 하는 플러그인이다.

| 폴더 | 명령 | 하는 일 |
|---|---|---|
| [`doi-get/`](doi-get/) | `doi-get` | DOI 하나로 한양대 기관 인증(서울 → ERICA)이나 오픈 액세스를 거쳐 논문 PDF를 받는다 |
| [`parser/`](parser/) | `parse-cli`, `paperparse` | 논문 PDF·arXiv·Office 문서를 AI가 싸게 읽는 Markdown으로 바꾼다(arXiv HTML 우선, 없으면 로컬 MinerU) |

## Claude Code 플러그인으로

```
/plugin marketplace add Gudals0320/gudals
/plugin install gudals@gudals
```

플러그인은 스킬 두 개를 준다.

- `gudals:doi-get`: DOI를 받으면 `doi-get --json`으로 PDF를 받고 판정 코드에 맞게 다음 할 일을 정한다.
- `gudals:parse-cli`: 논문·문서를 읽어야 할 때 `parse-cli read`로 Markdown을 받는다(목차, 절, 쪽, 토큰 상한).

둘을 이으면 "이 DOI 논문 읽고 요약해 줘"가 `doi-get` → `parse-cli read`로 이어진다. 플러그인은 명령을 안내할 뿐 설치하지 않으므로 아래처럼 도구를 먼저 깐다.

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

- 두 도구는 원래 따로 개발한 저장소([Gudals0320/doi-get](https://github.com/Gudals0320/doi-get), [Gudals0320/parse-cli](https://github.com/Gudals0320/parse-cli))이고, 커밋 이력을 그대로 둔 채 이 저장소의 하위 폴더로 합쳤다(`git subtree`).
- 원래 저장소도 계속 쓸 수 있다. `scripts/sync-mirrors.sh`가 하위 폴더의 이력을 그 저장소로 밀어 올린다.
