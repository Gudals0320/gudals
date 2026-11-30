"""앱 서버 API: FastAPI TestClient. 가짜 runner(대기열·SSE·취소)와 합성 MinerU zip(진짜 runner, GPU 없이)."""
import os
import io
import json
import threading
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

from conftest import make_zip
from paperparse.app.server import create_app, safe_name
from test_jobs import fake_runner, wait_for


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def client_for(home, runner=None):
    return TestClient(create_app(home, runner=runner))


def sse_events(text):
    out = []
    for chunk in text.split("\n\n"):
        kind, data = None, None
        for line in chunk.splitlines():
            if line.startswith("event: "):
                kind = line[7:]
            elif line.startswith("data: "):
                data = json.loads(line[6:])
        if kind:
            out.append((kind, data))
    return out


def small_pdf(path, pages=2):
    import pymupdf

    d = pymupdf.open()
    for i in range(pages):
        d.new_page().insert_text((72, 72), f"A Small Paper page {i + 1}")
    d.save(path)
    return path


def test_health_formats_index(home):
    with client_for(home, fake_runner()) as c:
        h = c.get("/api/health").json()
        assert h["ok"] and h["home"] == str(home.resolve()) and set(h) >= {"mineru", "pandoc", "gpu", "queue"}
        assert h["gpu"]["locked"] is False and h["queue"]["queued"] == 0
        f = c.get("/api/formats").json()
        names = {x["name"]: x for x in f["formats"]}
        assert {"markdown", "document_json"} <= set(names) and names["markdown"]["label"] == "Markdown"
        assert names["markdown"]["default"] and set(f["default"]) == {"markdown", "document_json"}
        eps = c.get("/api").json()["endpoints"]
        assert "POST /api/jobs" in eps and "GET /api/jobs/{jid}/events" in eps
        assert c.get("/").status_code == 200 and "text/html" in c.get("/").headers["content-type"]
        # 화면 파일과 오프라인용 라이브러리(빌드 없음, ES 모듈은 JavaScript 형식으로 내야 브라우저가 읽는다)
        for path in ("/static/app.js", "/static/vendor/pdfjs/pdf.min.mjs", "/static/vendor/pdfjs/pdf.worker.min.mjs",
                     "/static/vendor/katex/katex.mjs", "/static/vendor/marked/marked.esm.js"):
            r = c.get(path)
            assert r.status_code == 200 and "javascript" in r.headers["content-type"], path
        assert c.get("/static/vendor/katex/katex.min.css").headers["content-type"].startswith("text/css")


def test_create_job_validation(home, tmp_path):
    with client_for(home, fake_runner()) as c:
        r = c.post("/api/jobs", json={"inputs": []})
        assert r.status_code == 400 and r.json()["error"]["code"] == "no_input"
        r = c.post("/api/jobs", json={"inputs": ["hello"]})
        assert r.status_code == 404 and r.json()["error"]["code"] == "input_not_found"
        r = c.post("/api/jobs", json={"inputs": ["1512.03385"], "options": {"source": "web"}})
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_option"
        r = c.post("/api/jobs", json={"inputs": ["1512.03385"], "options": {"formats": ["nope"]}})
        assert r.json()["error"]["code"] == "unknown_component"
        r = c.post("/api/jobs", json={"inputs": ["1512.03385"], "options": {"mineru_exe": "evil.exe"}})
        assert r.json()["error"]["code"] == "invalid_option"
        # 올린 파일: PDF가 아니거나 깨졌으면 작업을 만들지 않고 까닭을 돌려준다
        r = c.post("/api/jobs", files={"files": ("notes.txt", b"hello", "text/plain")})
        assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_input"
        r = c.post("/api/jobs", files={"files": ("broken.pdf", b"%PDF-1.4 garbage", "application/pdf")})
        assert r.status_code == 400 and "깨진" in r.json()["error"]["message"]
        r = c.post("/api/jobs", files={"files": ("x.zip", b"PK nope", "application/zip")})
        assert r.json()["error"]["code"] == "unsupported_input"
        r = c.post("/api/jobs", data={"arxiv": "not-an-id"})
        assert r.json()["error"]["code"] == "unsupported_input"
        assert c.get("/api/jobs").json()["jobs"] == []
        assert list((home / "uploads").iterdir()) == []


def test_multipart_upload_and_sse(home, tmp_path):
    pdf = small_pdf(tmp_path / "My Paper (1).pdf")
    with client_for(home, fake_runner()) as c:
        r = c.post("/api/jobs", files=[("files", (pdf.name, pdf.read_bytes(), "application/pdf"))],
                   data={"arxiv": "arXiv:1512.03385v1\nhttps://arxiv.org/abs/2611.22461", "formats": "markdown",
                         "fix": "false", "ocr_mode": "ocr"})
        assert r.status_code == 201, r.text
        job = r.json()
        kinds = [(i["kind"], i["name"]) for i in job["inputs"]]
        assert kinds == [("pdf", "My_Paper_1.pdf"), ("arxiv", "1512.03385v1"), ("arxiv", "2611.22461")]
        assert job["options"] == {"formats": ["markdown"], "ocr_mode": "ocr", "fix": False}
        with c.stream("GET", f"/api/jobs/{job['id']}/events") as s:
            text = "".join(s.iter_text())
        evs = sse_events(text)
        assert evs[0][0] == "job" and evs[-1][0] == "end" and evs[-1][1]["job"]["status"] == "done"
        prog = [d for k, d in evs if k == "progress"]
        assert prog and all("progress" in d and "percent" in d["progress"] for d in prog)
        # 끝난 작업에 다시 붙으면 바로 end
        with c.stream("GET", f"/api/jobs/{job['id']}/events", headers={"Last-Event-ID": "999"}) as s:
            evs2 = sse_events("".join(s.iter_text()))
        assert [k for k, _ in evs2] == ["job", "end"]


def test_cancel_rerun_delete_job(home):
    gate = threading.Event()
    with client_for(home, fake_runner(gate)) as c:
        a = c.post("/api/jobs", json={"inputs": ["1512.03385"]}).json()
        b = c.post("/api/jobs", json={"inputs": ["1312.6114"]}).json()
        wait_for(lambda: c.get(f"/api/jobs/{a['id']}").json()["status"] == "running")
        assert c.post(f"/api/jobs/{b['id']}/cancel").json()["status"] == "cancelled"
        assert c.post(f"/api/jobs/{b['id']}/cancel").status_code == 409
        assert c.post(f"/api/jobs/{a['id']}/rerun").json()["error"]["code"] == "job_active"
        assert c.delete(f"/api/jobs/{a['id']}").status_code == 409
        r = c.post(f"/api/jobs/{a['id']}/cancel").json()
        assert r["cancel_requested"]
        wait_for(lambda: c.get(f"/api/jobs/{a['id']}").json()["status"] == "cancelled")
        gate.set()
        re = c.post(f"/api/jobs/{a['id']}/rerun")
        assert re.status_code == 201 and re.json()["rerun_of"] == a["id"]
        wait_for(lambda: c.get(f"/api/jobs/{re.json()['id']}").json()["status"] == "done")
        assert c.delete(f"/api/jobs/{b['id']}").json()["ok"]
        assert c.get(f"/api/jobs/{b['id']}").status_code == 404
        lst = c.get("/api/jobs?status=done").json()
        assert [j["id"] for j in lst["jobs"]] == [re.json()["id"]] and lst["counts"]["cancelled"] == 1


def test_restart_interrupted_via_api(home):
    from paperparse.jobs.store import Store

    s = Store(home / "paperparse.sqlite")
    j = s.create_job([{"kind": "arxiv", "value": "1512.03385"}], {})
    s.claim_next()
    s.close()
    with client_for(home, fake_runner()) as c:
        got = c.get(f"/api/jobs/{j['id']}").json()
        assert got["status"] == "failed" and got["error"]["code"] == "interrupted"
        assert c.post(f"/api/jobs/{j['id']}/rerun").status_code == 201


def test_guard_host_and_origin(home):
    with client_for(home, fake_runner()) as c:
        assert c.get("/api/health", headers={"host": "evil.example"}).json()["error"]["code"] == "forbidden_host"
        r = c.post("/api/jobs", json={"inputs": ["1512.03385"]}, headers={"origin": "http://evil.example"})
        assert r.status_code == 403 and r.json()["error"]["code"] == "cross_origin"
        r = c.post("/api/jobs", json={"inputs": ["1512.03385"]}, headers={"origin": "http://testserver"})
        assert r.status_code == 201
        assert c.post("/api/shutdown").json()["ok"] and c.app.state.shutdown_requested


def test_settings(home):
    with client_for(home, fake_runner()) as c:
        assert c.get("/api/settings").json() == {"settings": {}}
        assert c.put("/api/settings", json={"formats": ["markdown"]}).json()["settings"] == {"formats": ["markdown"]}


def test_real_runner_with_synthetic_zip(home, tmp_path, sc_small):
    """진짜 runner로: 합성 MinerU zip + PDF 업로드 → 서재 문서 → 파일·zip·PDF·다시 만들기·지우기."""
    z = make_zip(tmp_path / "small.zip", sc_small, {"images/fig1.jpg": b"JPEG"})
    pdf = small_pdf(tmp_path / "small.pdf")
    with client_for(home) as c:
        r = c.post("/api/jobs", files=[("files", ("small.zip", z.read_bytes(), "application/zip")),
                                       ("files", ("small.pdf", pdf.read_bytes(), "application/pdf"))],
                   data={"fix": "false"})
        assert r.status_code == 201, r.text
        job = r.json()
        assert [i["kind"] for i in job["inputs"]] == ["mineru_zip"] and job["inputs"][0]["pdf"].endswith("small.pdf")
        wait_for(lambda: c.get(f"/api/jobs/{job['id']}").json()["status"] in ("done", "failed"), 60)
        job = c.get(f"/api/jobs/{job['id']}").json()
        assert job["status"] == "done", job
        did = job["result"]["docs"][0]["doc_id"]
        docs = c.get("/api/docs").json()["docs"]
        assert [d["id"] for d in docs] == [did] and docs[0]["title"] == "A Small Paper" and docs[0]["pages"] == 2
        assert docs[0]["source"]["mineru_zip"] == "source/mineru.zip" and docs[0]["outputs"]["paper"] == "paper.md"
        info = c.get(f"/api/docs/{did}").json()
        assert info["document"]["meta"]["title"] == "A Small Paper" and info["has_pdf"]
        assert info["meta"]["route"] == "mineru"
        assert {"paper.md", "document.json", "images/fig1.jpg", "source/original.pdf"} <= {f["path"] for f in info["files"]}
        asset = info["document"]["assets"][0]
        assert asset["path"].endswith("mineru.zip") and did in asset["path"]
        md = c.get(f"/api/docs/{did}/files/paper.md")
        assert md.status_code == 200 and "text/markdown" in md.headers["content-type"] and "A Small Paper" in md.text
        assert c.get(f"/api/docs/{did}/files/../../paperparse.sqlite").status_code == 404
        assert c.get(f"/api/docs/{did}/files/nope.md").json()["error"]["code"] == "file_not_found"
        pdfr = c.get(f"/api/docs/{did}/pdf")
        assert pdfr.status_code == 200 and pdfr.content.startswith(b"%PDF")
        zr = c.get(f"/api/docs/{did}/zip")
        names = zipfile.ZipFile(io.BytesIO(zr.content)).namelist()
        assert "small/paper.md" in names and not any("/source/" in n for n in names)
        # 다시 만들기: 남겨 둔 MinerU zip으로, 같은 문서를 바꾼다
        rr = c.post(f"/api/docs/{did}/rerun", json={"options": {"formats": ["markdown"]}})
        assert rr.status_code == 201 and rr.json()["replace_doc"] == did
        wait_for(lambda: c.get(f"/api/jobs/{rr.json()['id']}").json()["status"] in ("done", "failed"), 60)
        assert c.get(f"/api/jobs/{rr.json()['id']}").json()["status"] == "done"
        info2 = c.get(f"/api/docs/{did}").json()
        assert info2["document"] is None and info2["has_pdf"] and len(c.get("/api/docs").json()["docs"]) == 1
        assert info2["doc"]["created"] == docs[0]["created"]
        # 원래 입력 이름이 남는다(source/original.pdf가 아니라)
        assert info2["doc"]["source_input"] == docs[0]["source_input"]
        md2 = c.get(f"/api/docs/{did}/files/paper.md").text
        assert "source: original.pdf" not in md2 and os.path.basename(docs[0]["source_input"]) in md2
        assert c.delete(f"/api/docs/{did}").json()["ok"]
        assert c.get(f"/api/docs/{did}").status_code == 404 and not (home / "docs" / did).exists()


def test_safe_name():
    assert safe_name("../../a b.PDF") == "a_b.pdf"
    assert safe_name("논문 1.pdf") == "논문_1.pdf"
    assert safe_name("...") == "file"
