# 함께 넣은 외부 코드

로컬 웹앱(`src/paperparse/app/web/vendor/`)은 인터넷 없이 돌도록 아래 라이브러리를 저장소에 그대로 넣었다(빌드 단계 없음). 각 폴더에 원래 라이선스 파일을 함께 둔다.

| 라이브러리 | 판 | 넣은 파일 | 라이선스 | 출처 |
|---|---|---|---|---|
| pdf.js (pdfjs-dist) | 4.10.38 | `vendor/pdfjs/pdf.min.mjs`, `pdf.worker.min.mjs` | Apache-2.0 (`vendor/pdfjs/LICENSE`) | https://github.com/mozilla/pdf.js |
| pdf.js CMap | 4.10.38 | `vendor/pdfjs/cmaps/` | BSD-3-Clause, Adobe (`vendor/pdfjs/cmaps/LICENSE`) | pdfjs-dist |
| pdf.js 표준 글꼴 | 4.10.38 | `vendor/pdfjs/standard_fonts/` | Foxit 글꼴: BSD (`LICENSE_FOXIT`), Liberation 글꼴: SIL OFL 1.1 (`LICENSE_LIBERATION`) | pdfjs-dist |
| KaTeX | 0.19.1 | `vendor/katex/katex.mjs`, `katex.min.css`, `fonts/*.woff2`, `fonts/*.woff` | MIT (`vendor/katex/LICENSE`) | https://github.com/KaTeX/KaTeX |
| marked | 18.3.0 | `vendor/marked/marked.esm.js` | MIT, 원 Markdown 부분은 BSD (`vendor/marked/LICENSE`) | https://github.com/markedjs/marked |

판을 올릴 때: `npm pack pdfjs-dist@<판> katex marked`로 받아 위 파일만 바꾸고 이 표를 고친다.
