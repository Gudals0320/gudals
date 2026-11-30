# Unpaywall 예시 응답

손으로 만든 응답이다(실제 요청에는 연락 이메일이 필요해서 부르지 않았다). 꼴은 https://unpaywall.org/data-format 의 DOI 객체를 따른다. DOI와 주소는 지어낸 값(`10.5555/…`, `example.org`)이다.

- `oa_best_pdf.json`: `best_oa_location.url_for_pdf`가 있다.
- `oa_other_pdf.json`: 가장 좋은 위치에는 PDF 주소가 없고, 다른 위치(저장소)에 있다.
- `closed.json`: 공개 버전이 없다(`is_oa: false`).
- `not_found.json`: 404 본문.
