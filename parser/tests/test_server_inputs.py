"""앱 API의 새 입력: GET /api/inputs, 올린 파일 종류 판별, 진짜 runner(MinerU는 가짜)로 office 문서 → 서재 → 다시 만들기."""
import io
import shutil
import tarfile
import zipfile
from pathlib import Path

import pytest

from paperparse import mineru
from test_inputs import FX, fake_mineru, latex_project, needs_pandoc, page_png
from test_jobs import fake_runner, wait_for
from test_server import client_for


@pytest.fixture
def home(tmp_path):
    return tmp_path / "home"


def test_inputs_endpoint(home):
    with client_for(home, fake_runner()) as c:
        r = c.get("/api/inputs").json()
        names = {i["name"] for i in r["importers"]}
        assert {"mineru_office", "image", "latex_source", "mineru_pdf", "arxiv_html"} <= names
        assert {".pdf", ".docx", ".pptx", ".xlsx", ".png", ".webp", ".tex", ".tar.gz"} <= set(r["accept"])
        assert r["kinds"]["office"] and "GET /api/inputs" in c.get("/api").json()["endpoints"]


def test_upload_kinds(home, tmp_path):
    png = page_png(tmp_path / "scan.png")
    proj = latex_project(tmp_path / "proj")
    lz = io.BytesIO()
    with zipfile.ZipFile(lz, "w") as zf:
        for p in proj.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(proj).as_posix())
    tgz = io.BytesIO()
    with tarfile.open(fileobj=tgz, mode="w:gz") as tf:
        tf.add(proj / "main.tex", "main.tex")
    with client_for(home, fake_runner()) as c:
        r = c.post("/api/jobs", files=[
            ("files", ("sample.docx", (FX / "sample.docx").read_bytes(), "application/octet-stream")),
            ("files", ("scan.png", png.read_bytes(), "image/png")),
            ("files", ("paper.zip", lz.getvalue(), "application/zip")),
            ("files", ("src.tar.gz", tgz.getvalue(), "application/gzip")),
            ("files", ("main.tex", (proj / "main.tex").read_bytes(), "text/x-tex")),
            ("files", ("run.mineru.zip", (FX / "sample.mineru.zip").read_bytes(), "application/zip"))])
        assert r.status_code == 201, r.json()
        kinds = {i["name"]: i["kind"] for i in r.json()["inputs"]}
        assert kinds == {"sample.docx": "office", "scan.png": "image", "paper.zip": "latex", "src.tar.gz": "latex",
                         "main.tex": "latex", "run.mineru": "mineru_zip"}
        for name, data in (("fake.png", b"hello"), ("fake.docx", b"PK\x03\x04junk"), ("notes.md", b"# x"),
                           ("empty.tar.gz", b"\x1f\x8b junk")):
            r = c.post("/api/jobs", files=[("files", (name, data, "application/octet-stream"))])
            assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_input", name


def test_json_inputs_kinds(home, tmp_path):
    png = page_png(tmp_path / "scan.png")
    with client_for(home, fake_runner()) as c:
        r = c.post("/api/jobs", json={"inputs": [str(FX / "slides.pptx"), {"value": str(png)},
                                                 {"kind": "image", "value": str(png)}]})
        assert r.status_code == 201
        assert [i["kind"] for i in r.json()["inputs"]] == ["office", "image", "image"]
        r = c.post("/api/jobs", json={"inputs": [{"kind": "office", "value": str(png)}]})
        assert r.status_code == 400 and r.json()["error"]["code"] == "unsupported_input"
        r = c.post("/api/jobs", json={"inputs": ["1512.03385"], "options": {"arxiv_latex": False, "source": "latex"}})
        assert r.status_code == 201 and r.json()["options"] == {"arxiv_latex": False, "source": "latex"}


def test_real_runner_office_to_library_and_rerun(home, monkeypatch):
    calls = []
    monkeypatch.setattr(mineru, "run", fake_mineru({"*": FX / "sample.mineru.zip"}, calls))
    with client_for(home) as c:
        r = c.post("/api/jobs", files=[("files", ("sample.docx", (FX / "sample.docx").read_bytes(), "application/octet-stream"))])
        job = r.json()
        wait_for(lambda: c.get(f"/api/jobs/{job['id']}").json()["status"] in ("done", "failed"), 60)
        j = c.get(f"/api/jobs/{job['id']}").json()
        assert j["status"] == "done", j
        assert calls[0]["tier"] == "flash"
        did = j["result"]["docs"][0]["doc_id"]
        info = c.get(f"/api/docs/{did}").json()
        assert info["doc"]["route"] == "mineru-office" and info["has_pdf"] is False
        src = info["doc"]["source"]
        assert src["original"] == "source/original.docx" and src["mineru_zip"] == "source/mineru.zip"
        assert src["input_kind"] == "office"
        paper = c.get(f"/api/docs/{did}/files/paper.md").text
        assert "Table 1: Accuracy of the methods." in paper and r"\frac{1}{3}" in paper
        # 다시 만들기: 남겨 둔 MinerU zip(office)으로 GPU 없이 → 여전히 office 경로
        rr = c.post(f"/api/docs/{did}/rerun")
        assert rr.status_code == 201
        wait_for(lambda: c.get(f"/api/jobs/{rr.json()['id']}").json()["status"] in ("done", "failed"), 60)
        assert c.get(f"/api/docs/{did}").json()["doc"]["route"] == "mineru-office"
        # 처음부터: 남겨 둔 원본 docx로
        rr = c.post(f"/api/docs/{did}/rerun", json={"from": "input"})
        assert rr.status_code == 201 and rr.json()["inputs"][0]["kind"] == "office"
        wait_for(lambda: c.get(f"/api/jobs/{rr.json()['id']}").json()["status"] in ("done", "failed"), 60)
        assert c.get(f"/api/jobs/{rr.json()['id']}").json()["status"] == "done"


@needs_pandoc
def test_real_runner_latex_zip(home, tmp_path):
    proj = latex_project(tmp_path / "proj")
    lz = io.BytesIO()
    with zipfile.ZipFile(lz, "w") as zf:
        for p in proj.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(proj).as_posix())
    with client_for(home) as c:
        job = c.post("/api/jobs", files=[("files", ("toy.zip", lz.getvalue(), "application/zip"))]).json()
        wait_for(lambda: c.get(f"/api/jobs/{job['id']}").json()["status"] in ("done", "failed"), 60)
        j = c.get(f"/api/jobs/{job['id']}").json()
        assert j["status"] == "done", j
        did = j["result"]["docs"][0]["doc_id"]
        info = c.get(f"/api/docs/{did}").json()
        assert info["doc"]["route"] == "latex" and info["doc"]["source"]["original"] == "source/original.zip"
        assert c.get(f"/api/docs/{did}/files/images/box.png").status_code == 200
