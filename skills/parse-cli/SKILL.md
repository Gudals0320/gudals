---
name: parse-cli
description: 논문·문서 PDF를 Markdown으로 바꿔 서재에 보존하고 싸게 다시 읽게 한다. (1) 사용자가 md로 저장·변환·일괄 변환을 요청하면 바로 실행한다(PDF 폴더 일괄 처리 포함). (2) 이미 한 번 읽은 PDF를 Read로 다시 열려 할 때, 또는 사용자가 그 논문으로 발표·랩미팅·리뷰·서베이·논문 작성·인용·구현을 준비하거나 특정 장·절·표를 거듭 찾아 읽을 때는, 답을 하면서 Markdown 보존을 한 줄로 제안한다. 한 번 훑고 끝날 PDF(서지 확인, 한 가지 질문)에는 쓰지 않는다. Use to convert/archive PDFs as Markdown on request or in batch, and to suggest archiving when a PDF is being re-read or prepared for a talk, review, citation or writing.
---

# parse-cli: 오래 둘 논문을 Markdown으로

PDF를 Markdown으로 바꾸면 서재에 남아 다음부터는 절·쪽 단위로 싸게 읽을 수 있다. 대신 arXiv가 아닌 PDF는 로컬 GPU로 쪽당 1~3초가 든다. 그래서 **오래 두고 다시 읽을 자료에만** 쓴다.

## 언제 무엇을 하나

| 상황 | 할 일 |
|---|---|
| 사용자가 "md로 저장", "Markdown으로 변환", "이 폴더 PDF 다 바꿔"처럼 요청 | 묻지 않고 실행한다(아래 "실행") |
| 한 번 보고 끝날 PDF(질문 하나, 훑어보기, 서지 확인) | 평소처럼 Read로 읽는다. 변환을 제안하지 않는다 |
| 아래 "보존 신호"가 하나라도 있음 | 변환을 **한 번 제안**한다. 실행은 사용자가 받아들인 뒤 |
| 이미 변환한 문서(`parse-cli library list -k <제목>`에 있음) | PDF 대신 `parse-cli read <doc>`로 읽는다. 다시 변환하지 않는다 |

### 보존 신호
- 이 대화에서 같은 PDF를 두 번째로 연다. 또는 같은 논문의 다른 절·쪽을 오가며 읽는다.
- 사용자가 그 논문을 계속 쓸 것을 내비친다: 리뷰·서베이·발표 준비, 인용, "나중에 또 볼", 구현의 근거, 연구 주제의 핵심 논문.
- 길거나(30쪽 넘음) 수식·표가 핵심이라 Read로는 품질이나 토큰이 아깝다.
- 프로젝트 폴더에 PDF가 여러 편 쌓여 있고 그것을 바탕으로 일한다 → 폴더째 일괄 변환을 제안한다.
- doi-get 스킬로 받은 논문을 사용자가 깊이 다루려 한다.

### 제안하는 법
지금 질문에는 평소처럼(Read로) 답하고, 답 끝에 한 줄로 제안한다. 비용과 얻는 것을 함께 말한다. 예: "이 논문을 Markdown으로 저장해 둘까요? arXiv 논문이라 몇 초면 되고, 이후엔 절 단위로 바로 다시 읽을 수 있어요." (GPU 경로면 "약 N분", N = 쪽 수 × 2초 ÷ 60) 한 대화에서 같은 자료로 두 번 묻지 않고, 거절하면 Read로 계속한다.

## 실행

먼저 `parse-cli version`. 실패하면 설치 안내([reference.md](reference.md) "설치")를 전하고 Read로 계속한다.

**한 편**
```
parse-cli convert <PDF|arXiv ID> -o <저장 폴더>
```
- 저장 폴더: 사용자가 정한 곳 > 원본 PDF 옆 `md/`. 결과는 `<저장 폴더>/<slug>/paper.md`(+ references.md, images/)에 복사되고 서재에도 남는다. 끝나면 paper.md 경로를 알린다.
- arXiv 논문이면 PDF 대신 arXiv ID를 넣는다(정확한 수식, GPU 없음, 몇 초).
- 다른 형식이 필요하면 `--to tex,bib,docx` 등을 더한다.

**일괄(PDF 여러 편, 폴더)**
1. 대상을 세고 쪽 수 합으로 시간을 어림해 먼저 알린다(쪽당 1~3초, arXiv로 잡히는 것은 몇 초). 수십 편 이상이거나 1시간을 넘으면 범위를 확인받는다.
2. **한 번의 `convert`에 모두 넘긴다**(폴더 경로나 파일 여러 개). MinerU 모델을 한 번만 띄운다. 따로따로 부르지 않는다.
   ```
   parse-cli convert <폴더 또는 파일들> -o <저장 폴더> --json -q
   ```
3. 오래 걸리므로 백그라운드로 돌리고, 그동안 다른 일을 한다. GPU는 한 번에 한 작업이다.
4. 끝나면 결과를 표로 보고한다: 성공 수, 실패한 파일과 `error.hint`, 판정이 `check`인 문서(`parse-cli status <doc>`의 reasons). 종료 코드 1은 일부만 실패했다는 뜻이고 나머지는 쓸 수 있다.

## 변환한 뒤 읽기
- `parse-cli read <doc> --toc`로 목차를 보고 `--section "Method"`·`--pages 3-4`로 필요한 부분만 읽는다.
- 여러 문서에 걸친 질문은 `parse-cli search "질의"`.
- 수치·수식을 인용하기 전에 `parse-cli status <doc>`의 판정을 본다. `ok`면 그대로 믿고, `check`면 그 쪽만 원본을 확인한다.

명령·종료 코드·오류는 [reference.md](reference.md).
