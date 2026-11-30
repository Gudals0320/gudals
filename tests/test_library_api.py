"""서재 API: 출력 형식(exporter_info), 전문 검색, 목록 거르기·정렬, 인용·그래프, 참고문헌 DOI 찾기(가짜 Crossref)."""
import json

from fastapi.testclient import TestClient

from conftest import make_zip
from paperparse.app.server import create_app
from paperparse.core.document import Block, Document, Meta, Reference
from paperparse.jobs.store import Store
from test_jobs import fake_runner, wait_for
from test_library import ITEM_RESNET, FakeFetch, citing, resnet


def seed(home, docs):
    """앱을 켜기 전에 서재에 문서를 넣어 둔다(색인 채우기 시험)."""
    s = Store(home / "paperparse.sqlite")
    recs = []
    for did, doc, extra in docs:
        d = home / "docs" / did
        d.mkdir(parents=True)
        (d / "document.json").write_text(doc.to_json(), encoding="utf-8")
        recs.append(s.put_document({"id": did, "slug": did, "title": doc.meta.title, "out_dir": str(d), **extra}))
    s.close()
    return recs


def test_formats_use_exporter_info(tmp_path):
    with TestClient(create_app(tmp_path / "h", runner=fake_runner())) as c:
        f = c.get("/api/formats").json()
        names = [x["name"] for x in f["formats"]]
        assert names[:2] == ["markdown", "document_json"]
        assert set(names) >= {"latex", "typst", "html", "docx", "json_chunks", "assets", "bibtex"}
        for x in f["formats"]:
            assert x["label"] and x["description"] and x["extensions"] and x["when"]
            assert set(x) >= {"tools", "available", "missing_tools", "options", "default"}
        bib = next(x for x in f["formats"] if x["name"] == "bibtex")
        assert "enrich" not in bib["options"]  # 라이브러리 전용(함수) 옵션은 API에 내지 않는다
        json.dumps(f)


def test_formats_report_missing_tools(tmp_path, monkeypatch):
    from paperparse.core import registry

    monkeypatch.setattr(registry, "tool_path", lambda t: None if t == "pandoc" else "/bin/" + t)
    with TestClient(create_app(tmp_path / "h", runner=fake_runner())) as c:
        f = {x["name"]: x for x in c.get("/api/formats").json()["formats"]}
        assert f["docx"]["available"] is False and f["docx"]["missing_tools"] == ["pandoc"]
        assert f["markdown"]["available"] is True


def test_backfill_search_sort_and_citations(tmp_path):
    home = tmp_path / "h"
    seed(home, [
        ("dA", resnet(), {"route": "arxiv-html", "tokens": {"paper": 900}, "created": "2026-11-01T00:00:00Z"}),
        ("dB", citing("Paper B", "[1] K. He, X. Zhang, S. Ren, and J. Sun. Deep residual learning for image "
                                 "recognition. In CVPR, 2016."),
         {"route": "mineru", "tokens": {"paper": 100}, "created": "2026-11-02T00:00:00Z"}),
    ])
    with TestClient(create_app(home, runner=fake_runner())) as c:
        assert c.app.state.index_sync["indexed"] == 2
        r = c.get("/api/search", params={"q": "residual mapping"}).json()
        assert r["total"] == 1 and r["hits"][0]["doc"] == "dA" and r["hits"][0]["page"] == 3
        assert r["hits"][0]["block"] and "<mark>" in r["hits"][0]["snippet_html"]
        assert c.get("/api/search", params={"q": "residual", "doc": "dB"}).json()["docs"] == {"dB": 2}
        assert c.get("/api/search", params={"q": "Simonyan", "type": "reference"}).json()["hits"][0]["ref"] == 0
        assert c.get("/api/search").json()["error"]["code"] == "no_query"
        assert c.get("/api/search", params={"q": "x", "type": "bogus"}).json()["error"]["code"] == "invalid_query"
        assert c.get("/api/search", params={"q": "x", "doc": "nope"}).status_code == 404
        docs = lambda **p: [d["id"] for d in c.get("/api/docs", params=p).json()["docs"]]  # noqa: E731
        assert docs() == ["dB", "dA"] and docs(sort="tokens") == ["dA", "dB"] and docs(sort="title") == ["dA", "dB"]
        assert docs(sort="title", order="desc") == ["dB", "dA"] and docs(route="mineru") == ["dB"]
        assert c.get("/api/docs", params={"sort": "x"}).json()["error"]["code"] == "invalid_option"
        cit = c.get("/api/docs/dA/citations").json()
        assert [x["doc"] for x in cit["cited_by"]] == ["dB"] and cit["cites"] == []
        assert c.get("/api/docs/dB/citations").json()["cites"][0]["title"] == "Deep Residual Learning for Image Recognition"
        g = c.get("/api/graph").json()
        assert len(g["nodes"]) == 2 and g["edges"] == [{"source": "dB", "target": "dA", "via": "title", "refs": 1}]
        assert c.get("/api/library").json()["index"]["docs"] == 2
        # 참고문헌 DOI 찾기는 네트워크 조회가 꺼져 있으면 409
        r = c.post("/api/docs/dB/references/resolve", json={})
        assert r.status_code == 409 and r.json()["error"]["code"] == "lookups_disabled"
        # 지우면 색인에서도 빠진다
        assert c.delete("/api/docs/dA").json()["ok"]
        assert c.get("/api/search", params={"q": "residual mapping"}).json()["total"] == 0
        assert c.get("/api/graph").json()["edges"] == []
    with TestClient(create_app(home, runner=fake_runner())) as c:  # 다시 켜면 지운 문서는 없고, 그대로인 문서는 다시 넣지 않는다
        assert c.app.state.index_sync == {"indexed": 0, "removed": 0, "total": 1}


def test_resolve_references_endpoint(tmp_path, monkeypatch):
    from paperparse.library import crossref

    fetch = FakeFetch({"residual": [ITEM_RESNET]})
    monkeypatch.setattr(crossref, "_http_get", fetch)
    monkeypatch.setattr(crossref, "MIN_INTERVAL", 0)
    home = tmp_path / "h"
    target = Document(meta=Meta(title="Deep Residual Learning for Image Recognition"))
    target.add(Block("paragraph", "DOI: 10.1109/CVPR.2016.90", page=1))
    citer = Document(meta=Meta(title="Citer"))
    citer.references = [Reference("[1] K. He and X. Zhang. Deep residual nets (the CVPR paper). In CVPR, 2016.")]
    seed(home, [("dT", target, {}), ("dC", citer, {})])
    # 제목이 짧게 줄어 제목으로는 못 잇는다 → Crossref로 DOI를 찾으면 DOI로 잇는다
    fetch.items_for = {"residual nets": [dict(ITEM_RESNET, title=["Deep residual nets (the CVPR paper)"])]}
    with TestClient(create_app(home, runner=fake_runner())) as c:
        assert c.get("/api/docs/dC/citations").json()["cites"] == []
        assert c.put("/api/settings", json={"network_lookups": True}).status_code == 200
        assert c.get("/api/health").json()["network_lookups"] is True
        r = c.post("/api/docs/dC/references/resolve", json={}).json()
        assert r["stats"]["resolved"] == 1 and r["citations"]["cites"][0]["doc"] == "dT"
        assert r["citations"]["cites"][0]["via"] == "doi"
        # 켠 설정은 새 작업의 선택으로 들어간다
        job = c.post("/api/jobs", json={"inputs": ["1512.03385"]}).json()
        assert job["options"]["network_lookups"] is True
        job = c.post("/api/jobs", json={"inputs": ["1512.03385"], "options": {"network_lookups": False}}).json()
        assert job["options"]["network_lookups"] is False


def test_real_runner_indexes_and_reruns(tmp_path, sc_small):
    from test_server import small_pdf

    home = tmp_path / "h"
    z = make_zip(tmp_path / "small.zip", sc_small, {"images/fig1.jpg": b"JPEG"})
    pdf = small_pdf(tmp_path / "small.pdf")
    with TestClient(create_app(home)) as c:
        r = c.post("/api/jobs", files=[("files", ("small.zip", z.read_bytes(), "application/zip")),
                                       ("files", ("small.pdf", pdf.read_bytes(), "application/pdf"))],
                   data={"fix": "false", "formats": "markdown,document_json,bibtex"})
        jid = r.json()["id"]
        wait_for(lambda: c.get(f"/api/jobs/{jid}").json()["status"] == "done", timeout=30)
        did = c.get(f"/api/jobs/{jid}").json()["result"]["docs"][0]["doc_id"]
        hit = c.get("/api/search", params={"q": "ends here"}).json()["hits"][0]
        assert hit["doc"] == did and hit["page"] == 1 and hit["type"] == "paragraph"
        assert c.get("/api/search", params={"q": "figure", "type": "caption"}).json()["hits"][0]["page"] == 2
        files = {f["path"] for f in c.get(f"/api/docs/{did}").json()["files"]}
        assert {"references.bib", "references.json", "paper.md"} <= files
        j2 = c.post(f"/api/docs/{did}/rerun", json={}).json()
        wait_for(lambda: c.get(f"/api/jobs/{j2['id']}").json()["status"] == "done", timeout=30)
        assert c.get("/api/search", params={"q": "ends here"}).json()["total"] == 1  # 다시 만들어도 한 번만
