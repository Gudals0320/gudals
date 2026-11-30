"""서재 검색·인용·감시 폴더 API(server.create_app이 mount로 붙인다). 모두 JSON.

  GET  /api/search?q=&doc=&type=&limit=&offset=   블록 전문 검색(FTS5). hits: doc, title, block, page, type, heading, ref,
                                                  snippet, snippet_html(<mark>), score. type: heading,paragraph,equation,
                                                  table,caption,footnote,code,title,reference(쉼표로 여럿)
  GET  /api/docs/{id}/citations                   서재 안 인용: cites(이 문서가 인용한 서재 문서), cited_by
  POST /api/docs/{id}/references/resolve          참고문헌 DOI 찾기(Crossref, 네트워크 조회가 켜졌을 때만) {"redo": bool}
  GET  /api/graph                                 서재 인용 그래프 {"nodes": [...], "edges": [{source, target, via, refs}]}
  GET  /api/library                               색인 상태(문서·줄·참고문헌·인용 수)   POST /api/library/reindex  다시 색인
  GET  /api/watch                                 감시 폴더와 상태·최근 활동      POST /api/watch  폴더 더하기
  PUT  /api/watch/{id}  바꾸기   DELETE /api/watch/{id}  빼기   POST /api/watch/scan  지금 훑기
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request

from ..library import SearchError


def mount(app: FastAPI, *, store, queue, index, watch, lookups_enabled, ApiError) -> None:
    async def body_json(request: Request) -> dict:
        try:
            body = await request.json()
        except ValueError:
            raise ApiError(400, "bad_request", "JSON을 읽을 수 없다") from None
        if not isinstance(body, dict):
            raise ApiError(400, "bad_request", "JSON 사전이어야 한다")
        return body

    def doc_or_404(did: str) -> dict:
        doc = store.get_document(did)
        if doc is None:
            raise ApiError(404, "doc_not_found", f"문서가 없다: {did}", doc=did)
        return doc

    @app.get("/api/search")
    def search(q: str = "", doc: str | None = None, type: str | None = None, limit: int = 50, offset: int = 0):
        if not q.strip():
            raise ApiError(400, "no_query", "검색어(q)를 넣어 주세요")
        if doc:
            doc_or_404(doc)
        try:
            return index.search(q, doc=doc, types=type, limit=limit, offset=offset)
        except SearchError as e:
            raise ApiError(400, "invalid_query", str(e)) from None

    @app.get("/api/docs/{did}/citations")
    def citations(did: str):
        doc_or_404(did)
        return index.citations(did)

    @app.post("/api/docs/{did}/references/resolve")
    async def resolve_refs(did: str, request: Request):
        from starlette.concurrency import run_in_threadpool

        from ..library import crossref

        doc = doc_or_404(did)
        body = await body_json(request) if request.headers.get("content-type", "").startswith("application/json") else {}
        if not lookups_enabled():
            raise ApiError(409, "lookups_disabled", "네트워크 조회가 꺼져 있다(설정에서 켠다)")
        d = Path(doc["out_dir"])
        if not (d / "document.json").exists():
            raise ApiError(409, "no_document_json", "document.json이 없어 참고문헌을 고칠 수 없다")
        stats = await run_in_threadpool(crossref.resolve_document, d, None, redo=bool(body.get("redo")))
        rec = store.put_document(doc)  # updated를 바꿔 색인이 다시 읽게
        index.index_record(rec)
        return {"ok": True, "doc": did, "stats": stats, "citations": index.citations(did)}

    @app.get("/api/graph")
    def graph():
        return index.graph()

    @app.get("/api/library")
    def library_state():
        return {"index": index.stats(), "path": str(index.path)}

    @app.post("/api/library/reindex")
    def reindex():
        recs = store.list_documents()
        for r in recs:
            index.index_record(r, relink=False, force=True)
        index.sync(recs)
        return {"ok": True, "index": index.stats()}

    # 감시 폴더 ------------------------------------------------------------------
    @app.get("/api/watch")
    def watch_state():
        return watch.status()

    @app.post("/api/watch", status_code=201)
    async def watch_add(request: Request):
        f = watch.add(await body_json(request))
        return {"folder": f, **watch.status()}

    @app.put("/api/watch/{fid}")
    async def watch_update(fid: str, request: Request):
        f = watch.update(fid, await body_json(request))
        if f is None:
            raise ApiError(404, "watch_not_found", f"감시 폴더가 없다: {fid}", folder=fid)
        return {"folder": f, **watch.status()}

    @app.delete("/api/watch/{fid}")
    def watch_remove(fid: str):
        if not watch.remove(fid):
            raise ApiError(404, "watch_not_found", f"감시 폴더가 없다: {fid}", folder=fid)
        return {"ok": True, "deleted": fid, **watch.status()}

    @app.post("/api/watch/scan")
    def watch_scan():
        watch.hash_library()
        return {"ok": True, "result": watch.scan(), **watch.status()}
