"""감시 폴더: 다 써질 때까지 기다리기, sha256 중복 막기, 결과 복사(mirror), 서버 API, CLI(paperparse watch)."""
import json
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from paperparse import watch as W
from paperparse.app.server import create_app
from paperparse.core.document import Block, Document, Meta
from test_jobs import wait_for
from test_server import small_pdf


def test_stability_and_iter(tmp_path):
    a = small_pdf(tmp_path / "a.pdf")
    (tmp_path / "~$lock.pdf").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    small_pdf(tmp_path / "sub" / "b.pdf")
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / W.MARKER).write_text("{}")
    small_pdf(tmp_path / "out" / "c.pdf")  # 결과 폴더 속 PDF는 보지 않는다
    assert W.iter_pdfs(tmp_path) == [a]
    assert [p.name for p in W.iter_pdfs(tmp_path, recursive=True)] == ["a.pdf", "b.pdf"]
    s = W.Stability(settle=1.0)
    assert s.ready([a], t=0) == [] and s.pending() == 1
    assert s.ready([a], t=0.5) == []  # 아직 settle 전
    assert s.ready([a], t=1.2) == [a]
    s.mark(a)
    assert s.ready([a], t=5) == [] and s.pending() == 0
    with open(a, "ab") as fh:  # 크기가 바뀌면 다시 기다린다
        fh.write(b"%more")
    assert s.ready([a], t=6) == [] and s.ready([a], t=7.5) == [a]


def test_normalize_folder(tmp_path):
    from paperparse.errors import InvalidOption, UnknownComponent

    f = W.normalize_folder({"path": str(tmp_path), "formats": "markdown,bibtex", "mirror": "beside"})
    assert f["formats"] == ["markdown", "bibtex"] and f["mirror"] == {"mode": "beside"} and f["enabled"]
    with pytest.raises(InvalidOption):
        W.normalize_folder({"path": "relative/dir"})
    with pytest.raises(InvalidOption):
        W.normalize_folder({"path": str(tmp_path / "missing")})
    with pytest.raises(UnknownComponent):
        W.normalize_folder({"path": str(tmp_path), "formats": ["nope"]})
    with pytest.raises(InvalidOption):
        W.normalize_folder({"path": str(tmp_path)}, existing=[{"id": "other", "path": str(tmp_path)}])
    m = W.normalize_folder({"path": str(tmp_path), "mirror": {"mode": "folder", "dir": str(tmp_path / "md")}})
    assert Path(m["mirror"]["dir"]).is_dir()


def doc_runner(calls):
    """가짜 runner: 입력 PDF마다 서재 문서(document.json, paper.md, source/original.pdf)를 만든다(GPU 없이)."""
    from paperparse.jobs.store import new_id

    def run(job, ctx):
        calls.append(job)
        docs = []
        for i in job["inputs"]:
            did = new_id("d")
            d = ctx.home / "docs" / did
            (d / "source").mkdir(parents=True)
            shutil.copy2(i["value"], d / "source" / "original.pdf")
            stem = Path(i["name"]).stem
            (d / "paper.md").write_text(f"# {stem}\n\nwatched words\n", encoding="utf-8")
            doc = Document(meta=Meta(title=f"Watched {stem}"))
            doc.add(Block("paragraph", "quokka appears in a watched paper", page=1))
            (d / "document.json").write_text(doc.to_json(), encoding="utf-8")
            ctx.data.setdefault("documents", []).append(
                {"id": did, "slug": stem, "title": doc.meta.title, "route": "mineru", "pages": 1, "out_dir": str(d),
                 "source": {"pdf": "source/original.pdf"}, "job_id": job["id"]})
            docs.append({"slug": stem, "status": "ok", "doc_id": did})
        return {"docs": docs}

    return run


def test_watch_service_via_api(tmp_path):
    home, inbox = tmp_path / "home", tmp_path / "inbox"
    inbox.mkdir()
    calls = []
    app = create_app(home, runner=doc_runner(calls), watch_interval=0.05, watch_settle=0.1)
    with TestClient(app) as c:
        assert c.post("/api/watch", json={"path": "not/abs"}).json()["error"]["code"] == "invalid_option"
        r = c.post("/api/watch", json={"path": str(inbox), "mirror": "beside", "formats": ["markdown"]})
        assert r.status_code == 201, r.text
        fid = r.json()["folder"]["id"]
        assert c.post("/api/watch", json={"path": str(inbox)}).status_code == 400  # 같은 폴더 두 번
        assert c.get("/api/settings").json()["settings"]["watch_folders"][0]["id"] == fid
        small_pdf(inbox / "paper one.pdf")
        wait_for(lambda: c.get("/api/watch").json()["folders"][0]["counts"].get("done") == 1, timeout=15)
        st = c.get("/api/watch").json()
        assert st["running"] and [a["kind"] for a in st["activity"]][:3] == ["done", "queued", "added"]
        job = calls[0]
        assert job["options"]["watch"]["path"] == str(inbox / "paper one.pdf") and job["options"]["formats"] == ["markdown"]
        assert "network_lookups" in job["options"] and job["options"]["network_lookups"] is False  # 시험은 끔
        mirror = inbox / "paper one"
        assert (mirror / "paper.md").exists() and (mirror / W.MARKER).exists() and not (mirror / "source").exists()
        # 색인도 됐다(감시로 들어온 문서도 검색에 나온다)
        assert c.get("/api/search", params={"q": "quokka"}).json()["total"] == 1
        # 같은 PDF를 다른 이름으로 넣어도 다시 바꾸지 않는다
        shutil.copy2(inbox / "paper one.pdf", inbox / "copy.pdf")
        wait_for(lambda: any(a["kind"] == "duplicate" for a in c.get("/api/watch").json()["activity"]), timeout=10)
        time.sleep(0.3)
        assert len(calls) == 1
        assert (inbox / "copy" / "paper.md").exists()  # 이미 서재에 있는 문서의 결과를 옆에 복사
        # 끄면 새 파일을 보지 않는다
        assert c.put(f"/api/watch/{fid}", json={"enabled": False}).json()["folder"]["enabled"] is False
        small_pdf(inbox / "later.pdf", pages=3)
        time.sleep(0.5)
        assert len(calls) == 1
        assert c.post("/api/watch/scan").json()["ok"]
        assert c.put(f"/api/watch/{fid}", json={"enabled": True}).status_code == 200
        wait_for(lambda: len(calls) == 2, timeout=10)
        assert c.delete(f"/api/watch/{fid}").json()["ok"] and c.get("/api/watch").json()["folders"] == []
        assert c.delete(f"/api/watch/{fid}").status_code == 404
        # 서재 문서를 지우면 같은 PDF를 다시 받아들인다
    with TestClient(create_app(home, runner=doc_runner(calls), watch_interval=0.05, watch_settle=0.1)) as c:
        docs = c.get("/api/docs").json()["docs"]
        assert len(docs) == 2
        for d in docs:
            assert c.delete(f"/api/docs/{d['id']}").json()["ok"]
        c.post("/api/watch", json={"path": str(inbox)})
        wait_for(lambda: len(calls) >= 4, timeout=15)  # paper one(=copy, 같은 sha), later: 서재에 없으니 다시
        time.sleep(0.4)
        assert len(calls) == 4


def test_mirror_does_not_clobber_user_folder(tmp_path):
    out = tmp_path / "doc"
    out.mkdir()
    (out / "paper.md").write_text("x")
    (out / "source").mkdir()
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "mine.txt").write_text("keep")  # 사용자의 폴더(표지 없음)
    d = W.mirror_outputs(out, pdf, {"mode": "beside"})
    assert d.name == "a.paperparse" and (tmp_path / "a" / "mine.txt").exists() and (d / "paper.md").exists()
    assert W.mirror_outputs(out, pdf, {"mode": "beside"}) == d  # 표지가 있으면 덮어쓴다


def test_cli_watch_once(tmp_path, monkeypatch):
    from paperparse import pipeline

    inbox, out = tmp_path / "inbox", tmp_path / "out"
    inbox.mkdir()
    small_pdf(inbox / "a.pdf")
    runs = []

    def fake_run(inputs, stage, options, progress=None):
        runs.append(list(inputs))
        res = []
        for i in inputs:
            slug = Path(i).stem
            d = Path(stage) / slug
            d.mkdir(parents=True)
            (d / "paper.md").write_text("# a", encoding="utf-8")
            res.append(pipeline.DocResult(i, slug, status="ok", route="mineru", outdir=str(d), tokens={"paper": 2}))
        return res

    monkeypatch.setattr(pipeline, "run", fake_run)
    from paperparse.cli import main

    assert main(["watch", str(inbox), "--once", "-o", str(out), "--json"]) == 0
    assert (out / "a" / "paper.md").exists() and runs == [[str(inbox / "a.pdf")]]
    assert main(["watch", str(inbox), "--once", "-o", str(out)]) == 0
    assert len(runs) == 1  # 같은 PDF는 같은 곳으로 두 번 바꾸지 않는다
    assert main(["watch", str(inbox), "--once"]) == 0  # 출력 위치가 다르면(옆에) 따로
    assert (inbox / "a" / "paper.md").exists() and len(runs) == 2
    assert main(["watch", str(tmp_path / "nope"), "--once"]) == 2
