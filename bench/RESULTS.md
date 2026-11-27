# PDF 파서 비교 (RTX 4060 8GB · Ryzen 9 9900X · Windows 11)

표본 8편 99쪽: arXiv 2편(VAE, ResNet), IOP·IEEE 저널 3편, 1949 스캔본(Shockley 1–12쪽), 1991 저널(Haverlag), 한국어 LaTeX 보고서 1편. 목록은 `samples.yaml`. 정답은 `D:/workspace/scholar/eval/golden`(손으로 옮긴 수식 20개, 절 제목, 표·그림 수)과 arXiv LaTeX 원본(VAE 수식 30개)을 썼다.

## 요약

| 후보 | 쪽당 시간 | GPU 최고 사용량 | 토큰/쪽 | 본문 회수 / 정밀 | 손 정답 수식 20개 | KaTeX 렌더 | 스캔본 회수 | 한국어 띄어쓰기 | 반복 환각 |
|---|---:|---:|---:|---|---|---|---:|---|---|
| pymupdf4llm 2.2 (CPU) | 0.33초 | — | 1092 | 0.983 / 0.942 | LaTeX 없음 | — | 0.046 (거의 빈 출력) | **사라짐** | 없음 |
| MinerU 4.2.3 flash | 1.65초* | 1.6GB | 950 | 0.922 / 0.977 | LaTeX 없음 | — | 0.855 | 정상 | 없음 |
| MinerU basic (소형 모델 파이프라인) | 2.09초* | 2.9GB | 1243 | 0.937 / 0.979 | 0.956 (18/20) | 1290/1291 | 0.848 | 정상 | 없음 |
| **MinerU standard** (+MinerU2.5-Pro 1.2B) | **1.93초** | 7.2GB | 1135 | 0.938 / 0.979 | **0.98 (19/20)** | 1309/1309 | 0.857 | 정상 | 없음 |
| MinerU standard `--ocr-mode ocr` | 2.52초 | 7.8GB | 1215 | 0.932 / 0.983 | 0.98 (19/20) | 1611/1611 | 0.857 | 정상 | **한국어 1편에서 "절," 3,953회** |
| PaddleOCR-VL-1.6 (Paddle 네이티브) | 31.8초 | 7.9GB | 1222 (속성 제거 후 1107) | 0.931 / 0.983 | 0.965 (19/20) | 1569/1570 | 0.761 | 정상 | 없음 |
| arXiv LaTeX → pandoc (2편) | 1초 미만/편 | — | 1136 | 참고문헌 빠짐 | 원본 그대로 | 410/435 | — | — | — |

- 시간은 모델 적재를 포함한다. MinerU standard와 OCR 모드는 8편을 한 프로세스에 넣은 실행(적재 1회)이다. `*`는 문서마다 따로 실행해 적재(약 20초)가 8번 들어간 값이라 실제보다 크다. PaddleOCR-VL의 적재는 20–105초였다.
- GPU 사용량은 nvidia-smi로 잰 카드 전체의 최고치다. 바탕화면 등이 0.5–1.7GB를 먼저 쓰고 있었다.
- 토큰은 tiktoken o200k_base로 셌다(Claude 토크나이저의 대용). 이미지 데이터는 `[img]` 한 토큰으로 바꿨다.
- 본문 회수·정밀은 PDF 글자층 낱말과의 겹침이다(한국어는 음절 2-gram, Shockley 제외). 그림 속 글자, 머리글, 수식이 글자층에만 있어 회수는 1보다 낮다. ±2% 차이는 잡음으로 본다.
- 스캔본 회수는 Shockley의 Acrobat OCR 글자층과 비교한 값이라 기준 자체에 오류가 있다. 상대 비교로만 본다.
- VAE의 LaTeX 원본 수식 30개 정확도: MinerU standard 0.754, PaddleOCR-VL 0.744, MinerU basic 0.672. 같은 채점으로 pandoc 출력이 0.879라 이 정도가 채점 방식의 상한이다.

## 눈으로 확인한 것

- **ResNet 표 1**(괄호 안에 쌓인 셀): MinerU basic·standard(auto)는 셀을 PDF 글자층에서 가져와 `33××33,, 6644`처럼 깨졌다. 겉으로는 정상적인 표라서 알아채기 어렵다. `--ocr-mode ocr`로는 `\left[\begin{array}{c}3×3,64\\3×3,64\end{array}\right]×2`로 정확했다. PaddleOCR-VL은 값이 맞고 열 구조가 조금 어긋났다. pymupdf4llm은 `s|tride 2`처럼 셀이 쪼개졌다.
- **반복 환각**: OCR 모드의 한국어 보고서에서 식 (1) 뒤에 `절,`이 3,953번 이어졌다(쓸모없는 토큰 약 7.6천 개). 같은 문서를 auto 모드로 돌리면 없었다. 12낱말 묶음 반복 검사(`max_repeat`)로 잡혔다.
- **한국어 LaTeX PDF**(dvipdfmx): 글자층에 띄어쓰기가 없어 pymupdf4llm 출력이 `컵의무늬가보이는시점과`가 됐다. MinerU는 flash 단계부터 띄어쓰기를 살렸다.
- **스캔본**: pymupdf4llm은 Shockley 12쪽에서 444토큰만 냈다(OCR 글자층을 버림). MinerU와 PaddleOCR-VL은 본문과 수식을 읽었다.
- **토큰 낭비 요소**: PaddleOCR-VL은 표 셀마다 `style='text-align: center; word-wrap: break-word;'`를 붙여 전체 토큰의 9%(표가 많은 ResNet은 26%)를 쓴다. MinerU는 각주를 `<small><span class="docvortex-page-footnote" … style=…>`로 감싼다. 참고문헌은 MinerU 출력 토큰의 4–15%다.
- **arXiv 원본 → pandoc**: 빠르고 수식이 정확하지만, VAE는 tikz 그림에서 pandoc이 5분 넘게 멈췄고 ResNet은 `\newcolumntype`에서 실패했다. 해당 구문을 걷어 낸 뒤(`tex_clean.py`) 각각 1초 안에 끝났다. 참고문헌(.bbl)은 빠진다.

## Windows에서 설치하며 막힌 곳

- **MinerU 4.2.3**(`uv pip install "mineru[all]"`): PyPI의 torch는 CPU판이라 `torch==2.12.1`을 `download.pytorch.org/whl/cu130`에서 먼저 깔았다. lmdeploy 0.18 PyTorch 엔진에 `triton-windows<3.8`이 필요하다(3.9는 block pointer를 없애 실패). lmdeploy의 `pytorch/strategies/ar/sampling.py` 72행 `np.random.randint(0xffffffff)`가 Windows에서 int32 범위를 넘어 엔진이 죽는다. `dtype=np.int64`를 붙여 고쳤다(가상환경 안의 한 줄 수정). 모델은 `mineru-kit models download --tier standard`가 `~/.mineru/models`에 받는다.
- **PaddleOCR-VL-1.6**: `paddlepaddle-gpu` 3.4.0(cu129 색인)과 `paddleocr[doc-parser]` 3.7.0을 깔았다. 이때 sentencepiece 0.2.3이 protobuf와 맞지 않아 0.2.1로 내렸다. 공식 문서는 Windows에서 WSL이나 Docker를 권하지만, 네이티브로도 돌기는 한다. 다만 VLM을 한 영역씩 처리해 쪽당 30초 남짓 걸린다. 빠른 경로(vLLM 서버)는 이 PC에서 막혀 있다. WSL의 Ubuntu 배포판 디스크(ext4.vhdx)를 찾지 못하고, Docker 데몬은 꺼져 있다.

## 다시 돌리기

```bash
.envs/base/Scripts/python -X utf8 bench/prepare.py          # inputs.json, 쪽 자르기
.envs/base/Scripts/python -X utf8 bench/run_pymupdf.py
.envs/mineru/Scripts/mineru-kit parse <pdf...> -o results/_batch/x --tier standard
.envs/paddle/Scripts/python -X utf8 bench/run_paddle.py [id...]
.envs/base/Scripts/python -X utf8 bench/score.py && node bench/katex_check.mjs results/_meta/math.json <katex node_modules>
.envs/base/Scripts/python -X utf8 bench/report.py
```
`measure.py`로 감싸면 시간과 GPU 최고치가 `results/_meta/`에 남는다. 진단: `page_recall.py`(쪽별 회수), `diffwords.py`(빠진 낱말), `ref_share.py`(참고문헌 토큰 비율).
