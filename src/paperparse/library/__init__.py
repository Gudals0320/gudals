"""서재: 문서 블록 전문 검색(SQLite FTS5), 참고문헌 식별(DOI·arXiv·제목), 서재 안 인용 관계.

- index.LibraryIndex(<home>/library.sqlite): index_record/remove/sync(문서 기록) · search(q, doc=, types=) · citations(doc) · graph()
- refs: 참고문헌 하나 → 식별 열쇠(doi, arxiv, norm_title, year, first_author), 제목 정규화
- crossref: Crossref 조회(캐시 <home>/cache/crossref, 요청 간격), 맞춤 검증, bibtex ENRICHERS용 enricher(), resolve_document()
색인 DB는 문서 폴더(document.json)에서 언제든 다시 만들 수 있다.
"""
from .index import LibraryIndex, SearchError  # noqa: F401
