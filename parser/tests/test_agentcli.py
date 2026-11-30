"""parse-cli (paperparse.agentcli): every command, the JSON contract, exit codes, errors with hints, read selection and
truncation, caching, output safety, GPU/server timeouts, and server mode vs in-process equivalence. No GPU, no network."""
import json
import os
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest

from conftest import block, make_zip
from paperparse.agentcli import main
from paperparse.agentcli import mdselect as M
from paperparse.agentcli.contract import ERRORS
from paperparse.errors import ERROR_CODES

FIX = Path(__file__).parent / "fixtures" / "inputs"
ARXIV_HTML = Path(__file__).resolve().parents[1] / "out/e2e/.cache/arxiv/2611.22461v1.html"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """Never talk to a real app server on 8765; no MinerU; no arXiv PDF downloads."""
    monkeypatch.setenv("PAPERPARSE_URL", f"http://127.0.0.1:{_free_port()}/")
    monkeypatch.setenv("PAPERPARSE_MINERU", str(tmp_path / "no-mineru.exe"))
    from paperparse import arxiv

    monkeypatch.setattr(arxiv.Client, "pdf", lambda self, aid: None)
    monkeypatch.setattr(arxiv.Client, "eprint", lambda self, aid: None)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(capsys, *args):
    code = main(list(args))
    o = capsys.readouterr()
    return code, o.out, o.err


def runj(capsys, *args):
    code, out, err = run(capsys, *args, "--json")
    return code, json.loads(out), err


def home() -> Path:
    return Path(os.environ["PAPERPARSE_HOME"])


def big_zip(path: Path, pages: int = 6) -> Path:
    """Synthetic MinerU zip: several pages, sections, a little math."""
    pg = []
    for i in range(pages):
        blocks = [block("paragraph_title", f"{i + 1}. Section {chr(65 + i)}", level=2)]
        blocks += [block("text", f"Paragraph {j} on page {i + 1} about topic{i}: " +
                         " ".join(f"w{i}x{j}y{k}" for k in range(30))) for j in range(4)]
        blocks.append(block("equation", f"x_{i} = y^{i}"))
        pg.append({"page_idx": i, "blocks": blocks})
    pg[0]["blocks"].insert(0, block("doc_title", "A Long Synthetic Paper", level=1))
    sc = {"metadata": {"producer": {"name": "mineru", "version": "9.9"}},
          "extensions": {"mineru": {"tier": "standard", "parse_mode": "txt"}}, "pages": pg}
    return make_zip(path, sc)


# help, guide, contract -----------------------------------------------------------------

def test_no_args_and_help(capsys):
    code, out, _ = run(capsys)
    assert code == 0 and "parse-cli read paper.pdf" in out and "parse-cli guide" in out
    assert "Exit codes" in out and len(out.splitlines()) < 45  # short and scannable
    code, out2, _ = run(capsys, "help")
    assert code == 0 and out2 == out
    code, out, _ = run(capsys, "help", "read")
    assert code == 0 and "--max-tokens" in out and "--section" in out


def test_help_json_contract(capsys):
    code, c, _ = runj(capsys, "help")
    assert code == 0 and c["ok"] and c["name"] == "parse-cli" and c["version"]
    names = {x["name"] for x in c["commands"]}
    assert {"help", "guide", "read", "convert", "formats", "inputs", "doctor", "status", "jobs", "cancel", "search",
            "library", "get", "watch", "serve", "version"} <= names
    for cmd in c["commands"]:
        assert cmd["summary"] and cmd["usage"]
        if not cmd["passthrough"]:
            assert cmd["output"], cmd["name"]
            assert any(a["name"] == "json" for a in cmd["args"]), cmd["name"]
    read = next(x for x in c["commands"] if x["name"] == "read")
    flags = {f for a in read["args"] for f in a["flags"]}
    assert {"--pages", "--section", "--max-tokens", "--with-refs", "--toc", "--from-line", "--timeout"} <= flags
    assert [e["exit"] for e in c["exit_codes"]][:6] == [0, 1, 2, 3, 4, 5]
    codes = {e["code"]: e for e in c["error_codes"]}
    assert set(ERROR_CODES) <= set(codes)
    assert all(e["hint"] for e in codes.values())
    assert {f["format"] for f in c["formats"]} == {"md", "json", "tex", "typ", "html", "docx", "chunks", "assets", "bib"}


def test_every_engine_error_code_has_a_hint():
    assert set(ERROR_CODES) <= set(ERRORS)


def test_guide(capsys):
    code, out, _ = run(capsys, "guide")
    for word in ("FORMATS", "SOURCES", "READING", "TRUST", "LIBRARY", "LIMITS", "ERRORS", "chunks", "--with-refs",
                 "<!-- p.N -->", "weak_pages", "arXiv id"):
        assert word in out, word
    code, out, _ = run(capsys, "guide", "trust")
    assert code == 0 and out.startswith("TRUST")
    code, g, _ = runj(capsys, "guide")
    assert set(g["topics"]) == {"formats", "sources", "reading", "trust", "library", "limits", "errors"}


@pytest.mark.parametrize("args", [
    ["version"], ["formats"], ["inputs"], ["doctor"], ["status"], ["jobs"], ["library", "list"], ["search", "x"],
    ["help"], ["guide"], ["read", "missing.pdf"], ["convert", "missing.pdf"], ["get", "dnope"], ["cancel", "jnope"],
    ["status", "jnope"],
])
def test_every_command_speaks_json(capsys, args):
    code, out, _ = run(capsys, *args, "--json")
    d = json.loads(out)
    assert isinstance(d["ok"], bool)
    if not d["ok"]:
        assert d["error"]["code"] and d["error"]["message"] and d["error"]["hint"]
        assert code in (2, 3)
    else:
        assert code in (0, 3)


def test_usage_errors(capsys):
    code, d, _ = runj(capsys, "read")
    assert code == 2 and d["error"]["code"] == "usage_error" and "help" in d["error"]["hint"]
    code, d, _ = runj(capsys, "convert", "x.pdf", "--to", "pdfx")
    assert code == 2 and d["error"]["code"] == "unknown_component" and "md, tex" in d["error"]["hint"]
    code, out, err = run(capsys, "frobnicate")
    assert code == 2 and "unknown_command" in err and "Commands:" in err


def test_bare_input_suggests_read(capsys, tmp_path):
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    code, d, _ = runj(capsys, str(pdf))
    assert code == 2 and d["error"]["code"] == "unknown_command" and "parse-cli read" in d["error"]["hint"]


def test_formats_and_inputs(capsys):
    code, d, _ = runj(capsys, "formats")
    rows = {r["format"]: r for r in d["formats"]}
    assert rows["tex"]["exporter"] == "latex" and "tex" in rows["tex"]["aliases"] and rows["md"]["always_made"]
    assert all(r["when"] for r in rows.values())
    code, d, _ = runj(capsys, "inputs")
    assert ".pdf" in d["extensions"] and "arxiv" in d["kinds"]


def test_doctor_reports_missing_mineru_with_hint(capsys):
    code, d, _ = runj(capsys, "doctor")
    checks = {c["name"]: c for c in d["checks"]}
    assert not checks["mineru"]["ok"] and "PAPERPARSE_MINERU" in checks["mineru"]["hint"]
    assert code == 3 and d["ok"] is False
    assert checks["library"]["ok"] and checks["server"]["value"].startswith("not running")
    assert {"pandoc", "typst", "xelatex", "gpu", "gpu_lock", "disk"} <= set(checks)


# convert, cache, formats, -o --------------------------------------------------------------

def test_convert_caches_and_force_replaces(capsys):
    z = str(FIX / "sample.mineru.zip")
    code, d, _ = runj(capsys, "convert", z, "--no-fix")
    assert code == 0 and d["ok"] and d["mode"] == "local"
    r = d["results"][0]
    assert r["ok"] and not r["cached"] and r["doc"]["route"] == "mineru-office"
    assert Path(r["files"]["md"]).name == "paper.md" and Path(r["files"]["json"]).exists()
    did = r["doc"]["id"]
    code, d2, _ = runj(capsys, "convert", z, "--no-fix")
    assert d2["results"][0]["cached"] and d2["results"][0]["doc"]["id"] == did
    code, d3, _ = runj(capsys, "convert", z, "--no-fix", "--force")
    assert d3["results"][0]["doc"]["id"] == did and not d3["results"][0]["cached"]
    code, j, _ = runj(capsys, "jobs")
    assert len(j["jobs"]) == 2 and all(x["status"] == "done" for x in j["jobs"])
    code, lib, _ = runj(capsys, "library", "list")
    assert lib["total"] == 1


def test_zip_with_pdf_then_the_pdf_is_cached(capsys, tmp_path):
    """A document made from a MinerU zip + its PDF is found again by the PDF (no MinerU run, no new job)."""
    import pymupdf

    pdf = tmp_path / "sample.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "A Small Synthetic Document. Introduction. Results.")
    doc.save(pdf)
    doc.close()
    _, d, _ = runj(capsys, "convert", str(FIX / "sample.mineru.zip"), "--pdf", str(pdf), "--no-fix")
    did = d["results"][0]["doc"]["id"]
    code, r, _ = runj(capsys, "read", str(pdf))  # MinerU is missing here: a cache miss would fail with exit 3
    assert code == 0 and r["cached"] and r["doc"]["id"] == did
    _, j, _ = runj(capsys, "jobs")
    assert len(j["jobs"]) == 1


def test_documents_made_by_the_app_are_found(capsys, tmp_path):
    """A document the app put in the library (no parse-cli keys yet) is found by its original file."""
    from paperparse.jobs.store import Store

    _, d, _ = runj(capsys, "convert", str(FIX / "sample.mineru.zip"), "--no-fix")
    did = d["results"][0]["doc"]["id"]
    s = Store(home() / "paperparse.sqlite")
    s.db.execute("DELETE FROM doc_keys")  # as if the app made it
    s.close()
    code, r, _ = runj(capsys, "read", str(FIX / "sample.mineru.zip"))
    assert code == 0 and r["cached"] and r["doc"]["id"] == did


def test_convert_adds_formats_from_document_json(capsys):
    z = str(FIX / "sample.mineru.zip")
    _, d, _ = runj(capsys, "convert", z, "--no-fix")
    did = d["results"][0]["doc"]["id"]
    code, d, err = runj(capsys, "convert", did, "--to", "tex,chunks,bib")
    r = d["results"][0]
    assert code == 0 and r["cached"] and {"tex", "chunks", "bib"} <= set(r["files"])
    assert Path(r["files"]["tex"]).read_text(encoding="utf-8").startswith("%") or "\\documentclass" in \
        Path(r["files"]["tex"]).read_text(encoding="utf-8")
    assert "no GPU" in err
    _, j, _ = runj(capsys, "jobs")
    assert len(j["jobs"]) == 1  # no new job for added formats
    code, out, _ = run(capsys, "get", did, "--file", "tex", "--path")
    assert out.strip() == r["files"]["tex"]


def test_output_dir_never_overwrites_user_files(capsys, tmp_path):
    z = str(FIX / "sample.mineru.zip")
    out = tmp_path / "out"
    (out / "sample").mkdir(parents=True)
    (out / "sample" / "mine.txt").write_text("user file")
    code, d, _ = runj(capsys, "convert", z, "--no-fix", "-o", str(out))
    copy = Path(d["results"][0]["copy"])
    assert copy.name == "sample.paperparse" and (copy / "paper.md").exists() and (copy / ".paperparse").exists()
    assert (out / "sample" / "mine.txt").read_text() == "user file" and not (out / "sample" / "paper.md").exists()
    assert not (copy / "source").exists()
    _, d, _ = runj(capsys, "convert", z, "-o", str(out))  # again: reuses its own marked folder
    assert Path(d["results"][0]["copy"]) == copy
    assert sorted(p.name for p in out.iterdir()) == ["sample", "sample.paperparse"]


def test_mineru_missing_fails_early_with_exit_3(capsys, tmp_path):
    import pymupdf

    pdf = tmp_path / "plain.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "A plain PDF without any arXiv stamp.")
    doc.save(pdf)
    doc.close()
    code, d, _ = runj(capsys, "read", str(pdf))
    assert code == 3 and d["error"]["code"] == "mineru_missing" and "PAPERPARSE_MINERU" in d["error"]["hint"]
    _, j, _ = runj(capsys, "jobs")
    assert j["jobs"] == []  # nothing was started


def test_format_needing_missing_tool_is_exit_3(capsys, monkeypatch):
    from paperparse.core import registry

    monkeypatch.setattr(registry, "tool_path", lambda t: None)
    code, d, _ = runj(capsys, "convert", str(FIX / "sample.mineru.zip"), "--to", "docx")
    assert code == 3 and d["error"]["code"] == "tool_missing" and "pandoc" in d["error"]["message"]


def test_failed_document_is_exit_1_with_hint(capsys, tmp_path):
    bad = make_zip(tmp_path / "bad.zip", {"pages": "not a list"})
    code, d, _ = runj(capsys, "convert", str(bad), "--no-fix")
    assert code == 1 and d["ok"] is False
    e = d["results"][0]["error"]
    assert e["code"] and e["message"] and e["hint"]


# read ----------------------------------------------------------------------------------

def test_read_prints_markdown_and_selects(capsys, tmp_path):
    z = str(big_zip(tmp_path / "long.zip"))
    code, out, err = run(capsys, "read", z, "--no-fix")
    assert code == 0 and out.startswith("---\ntitle: \"A Long Synthetic Paper\"")
    assert "<!-- p.1 -->" in out and "<!-- p.6 -->" in out and "converted" in err
    code, out2, err = run(capsys, "read", z)
    assert out2 == out and "cached" in err
    _, out, _ = run(capsys, "read", z, "--pages", "2-3")
    assert "<!-- p.2 -->" in out and "<!-- p.3 -->" in out and "<!-- p.4 -->" not in out and "page 1 " not in out
    _, out, _ = run(capsys, "read", z, "--pages", "5-")
    assert "<!-- p.5 -->" in out and "<!-- p.6 -->" in out and "<!-- p.4 -->" not in out
    _, out, _ = run(capsys, "read", z, "--section", "section c")
    assert "## 3. Section C" in out and "page 3" in out and "page 4" not in out and "<!-- p.3 -->" in out
    _, d, _ = runj(capsys, "read", z, "--toc")
    titles = [h["title"] for h in d["toc"]]
    assert titles[0] == "A Long Synthetic Paper" and "4. Section D" in titles
    assert all(h["tokens"] > 0 and h["page"] for h in d["toc"])
    code, d, _ = runj(capsys, "read", z, "--section", "Conclusion")
    assert code == 2 and d["error"]["code"] == "section_not_found" and "Section A" in d["error"]["hint"]
    code, d, _ = runj(capsys, "read", z, "--pages", "9")
    assert code == 2 and d["error"]["code"] == "pages_out_of_range" and "1-6" in d["error"]["hint"]
    code, d, _ = runj(capsys, "read", z, "--pages", "2", "--section", "x")
    assert code == 2 and d["error"]["code"] == "usage_error"


def test_read_truncation_is_explicit_and_continuable(capsys, tmp_path):
    z = str(big_zip(tmp_path / "long.zip"))
    _, full, _ = run(capsys, "read", z, "--no-fix")
    front, body = M.split_front(full)
    _, d, _ = runj(capsys, "read", z, "--max-tokens", "150")
    assert d["truncated"] and d["next"] and "--from-line" in d["next"] and d["selection"]["tokens"] <= 150
    code, out, _ = run(capsys, "read", z, "--max-tokens", "150")
    last = out.rstrip("\n").splitlines()[-1]
    assert last.startswith("<!-- parse-cli: truncated") and "Continue: parse-cli read " in last
    # follow the continuation commands to the end: the pieces add up to the whole body
    pieces, nxt, n = [d["text"]], d["next"], 0
    while nxt:
        args = nxt.split()[1:]
        _, dd, _ = runj(capsys, *args)
        assert dd["ok"], (args, dd)
        pieces.append(dd["text"])
        nxt, n = dd["next"], n + 1
        assert n < 100
    assert "".join(pieces).strip() == body.strip()
    # explicit: no marker when everything fits
    _, d, _ = runj(capsys, "read", z, "--max-tokens", "100000")
    assert not d["truncated"] and d["next"] is None


def test_read_with_refs_and_doc_id(capsys, sc_small, tmp_path):
    z = str(make_zip(tmp_path / "small.zip", sc_small, {"images/fig1.jpg": b"\xff\xd8\xff"}))
    _, d, _ = runj(capsys, "read", z, "--no-fix")
    assert "B. Author" not in d["text"]
    did = d["doc"]["id"]
    _, d2, _ = runj(capsys, "read", did, "--with-refs")
    assert "# References" in d2["text"] and "B. Author" in d2["text"] and d2["cached"]


# status, search, get ---------------------------------------------------------------------

def test_status_doc_trust_and_job(capsys, tmp_path):
    z = str(big_zip(tmp_path / "long.zip"))
    _, d, _ = runj(capsys, "convert", z, "--no-fix")
    r = d["results"][0]
    did, jid = r["doc"]["id"], r["job"]
    _, s, _ = runj(capsys, "status", did)
    assert s["trust"]["verdict"] == "ok" and s["trust"]["weak_pages"] == []
    meta = Path(r["doc"]["dir"]) / "meta.json"
    m = json.loads(meta.read_text(encoding="utf-8"))
    m.update(page_scores={"1": [0.95, 0.97], "2": [0.41, 0.9]}, warnings=["2쪽 글자층 대조 미달"])
    meta.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    _, s, _ = runj(capsys, "status", z)  # by input path, too
    assert s["trust"]["verdict"] == "check" and s["trust"]["weak_pages"][0]["page"] == 2
    code, out, _ = run(capsys, "status", did)
    assert "weak page 2" in out and "verdict: check" in out
    _, s, _ = runj(capsys, "status", jid)
    assert s["job"]["status"] == "done" and s["job"]["docs"][0]["doc_id"] == did
    _, s, _ = runj(capsys, "status")
    assert s["documents"] == 1 and s["mode"] == "local" and s["gpu_lock"]["locked"] is False


def test_search_library_get(capsys, tmp_path):
    z = str(big_zip(tmp_path / "long.zip"))
    _, d, _ = runj(capsys, "convert", z, "--no-fix")
    did = d["results"][0]["doc"]["id"]
    code, s, _ = runj(capsys, "search", "topic3")
    assert code == 0 and s["total"] >= 1 and s["hits"][0]["doc"] == did and s["hits"][0]["page"] == 4
    assert s["hits"][0]["read"] == f"parse-cli read {did} --pages 4"
    code, s, _ = runj(capsys, "search", "   ")
    assert code == 2 and s["error"]["code"] == "no_query"
    _, lib, _ = runj(capsys, "library", "list", "--query", "long synthetic")
    assert lib["docs"][0]["id"] == did
    _, g, _ = runj(capsys, "get", did)
    paths = {f["path"] for f in g["files"]}
    assert {"paper.md", "document.json", "meta.json", "source/mineru.zip"} <= paths
    _, g, _ = runj(capsys, "get", "long", "--file", "meta.json")  # by slug
    assert json.loads(g["content"])["route"] == "mineru"
    code, g, _ = runj(capsys, "get", did, "--file", "../../paperparse.sqlite")
    assert code == 2 and g["error"]["code"] == "file_not_found"
    code, g, _ = runj(capsys, "get", did, "--file", "docx")
    assert code == 2 and g["error"]["code"] == "format_not_ready" and "--to docx" in g["error"]["hint"]


# mdselect --------------------------------------------------------------------------------

def test_mdselect_units():
    text = "---\ntitle: x\n---\n\n<!-- p.1 -->\n\n# T\n\n## 1 Intro\n\na\n\n~~~\n# not a heading\n~~~\n\n<!-- p.2 -->\n\n## 2 Method\n\nb\n\n### 2.1 Detail\n\nc\n"
    front, body = M.split_front(text)
    assert front == "---\ntitle: x\n---\n" and body.startswith("<!-- p.1 -->")
    toc = M.outline(body)
    assert [(h["level"], h["title"], h["page"]) for h in toc] == [(1, "T", 1), (2, "1 Intro", 1), (2, "2 Method", 2),
                                                                     (3, "2.1 Detail", 2)]
    part, hit = M.select_section(body, "method")  # numbering-free match
    assert hit["title"] == "2 Method" and "### 2.1 Detail" in part and "a\n" not in part
    part, hit = M.select_section(body, "2.1 detail")
    assert part.startswith("<!-- p.2 -->") or "### 2.1 Detail" in part
    assert M.parse_pages("3") == (3, 3) and M.parse_pages("3-") == (3, None) and M.parse_pages("2-4") == (2, 4)
    with pytest.raises(Exception):
        M.parse_pages("4-2")
    with pytest.raises(Exception) as e:
        M.select_pages("no anchors here\n", "1")
    assert e.value.code == "no_page_anchors"
    sl = M.slice_tokens("a\nb\nc\n", max_tokens=None, from_line=2)
    assert sl["text"] == "b\nc\n" and not sl["truncated"]


# GPU lock timeout (in-process) -----------------------------------------------------------

def test_gpu_busy_times_out_with_exit_4(capsys, tmp_path, monkeypatch):
    import pymupdf

    from paperparse import gpu

    fake = tmp_path / "mineru-kit.exe"
    fake.write_text("never run")
    monkeypatch.setenv("PAPERPARSE_MINERU", str(fake))
    pdf = tmp_path / "plain.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Plain text.")
    doc.save(pdf)
    doc.close()
    held, release = threading.Event(), threading.Event()

    def holder():
        with gpu.lock("test holder"):
            held.set()
            release.wait(30)

    t = threading.Thread(target=holder, daemon=True)
    t.start()
    assert held.wait(5)
    try:
        t0 = time.monotonic()
        code, d, _ = runj(capsys, "read", str(pdf), "--timeout", "1.5")
        assert time.monotonic() - t0 < 20
        assert code == 4 and d["error"]["code"] == "gpu_busy" and d["error"]["detail"]["job"]
        _, j, _ = runj(capsys, "status", d["error"]["detail"]["job"])
        assert j["job"]["status"] == "cancelled"
    finally:
        release.set()
        t.join(5)


# concurrency -------------------------------------------------------------------------------

def test_same_input_twice_at_once_converts_once(tmp_path):
    from paperparse.agentcli.backend import Work, ensure
    from paperparse.agentcli.library import Library, parse_formats

    z = str(big_zip(tmp_path / "long.zip"))
    res, errs = [], []

    def go():
        try:
            lib = Library(home())
            res.append(ensure(Work(lib, quiet=True), [z], formats=parse_formats("md"), fix=False)[0])
        except Exception as e:  # noqa: BLE001
            import traceback

            errs.append(traceback.format_exc())

    ts = [threading.Thread(target=go) for _ in range(2)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(60)
    assert not errs and len(res) == 2 and res[0].rec["id"] == res[1].rec["id"]
    assert sorted(r.cached for r in res) == [False, True]
    assert len(Library(home()).store.list_jobs()) == 1


# server mode vs in-process ----------------------------------------------------------------

class LiveServer:
    def __init__(self, home_: Path, **kw):
        import uvicorn

        from paperparse.app.server import create_app

        self.port = _free_port()
        self.app = create_app(home_, **kw)
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        for _ in range(200):
            if self.server.started:
                return self
            time.sleep(0.05)
        raise RuntimeError("server did not start")

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(10)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"


def _seed_arxiv(h: Path) -> str | None:
    if not ARXIV_HTML.exists():
        return None
    d = h / "cache" / "arxiv"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ARXIV_HTML, d / ARXIV_HTML.name)
    return ARXIV_HTML.stem


def _convert_all(capsys, inputs, *extra):
    code, d, err = runj(capsys, "convert", *inputs, "--no-fix", "--to", "md,tex,chunks", *extra)
    assert code == 0, d
    out = []
    for r in d["results"]:
        files = {k: Path(v).read_text(encoding="utf-8") for k, v in r["files"].items() if k in ("md", "tex", "references")}
        out.append({"route": r["doc"]["route"], "pages": r["doc"]["pages"], "tokens": r["doc"]["tokens"],
                    "title": r["doc"]["title"], "files": files})
    return d, out, err


def test_server_mode_equals_in_process(capsys, tmp_path, monkeypatch):
    z = str(big_zip(tmp_path / "long.zip"))
    inputs = [z, str(FIX / "sample.mineru.zip")]
    h_local, h_srv = tmp_path / "local", tmp_path / "srv"
    for h in (h_local, h_srv):
        aid = _seed_arxiv(h)
    if aid:
        inputs.append(aid)
    monkeypatch.setenv("PAPERPARSE_HOME", str(h_local))
    d_local, local, _ = _convert_all(capsys, inputs)
    assert d_local["mode"] == "local"
    monkeypatch.setenv("PAPERPARSE_HOME", str(h_srv))
    with LiveServer(h_srv, watch_interval=3600) as srv:
        monkeypatch.setenv("PAPERPARSE_URL", srv.url)
        d_srv, server, err = _convert_all(capsys, inputs)
        assert d_srv["mode"] == "server" and "server mode" in err
        assert server == local
        # the app sees the document (same library) and a second call is served from the cache
        import urllib.request

        docs = json.loads(urllib.request.urlopen(srv.url + "api/docs").read())["docs"]
        assert {x["id"] for x in docs} == {r["doc"]["id"] for r in d_srv["results"]}
        _, again, _ = runj(capsys, "convert", *inputs, "--to", "md")
        assert all(r["cached"] for r in again["results"])
        _, rd, _ = runj(capsys, "read", inputs[0])
        assert rd["cached"] and rd["text"]
        before = next(r["doc"]["id"] for r in d_srv["results"] if r["input"] == inputs[1])
        _, f, _ = runj(capsys, "convert", inputs[1], "--no-fix", "--force")  # server job with replace_doc
        assert f["results"][0]["doc"]["id"] == before and not f["results"][0]["cached"]
        _, st, _ = runj(capsys, "status")
        assert st["mode"] == "server" and st["server"] == srv.url
        _, s, _ = runj(capsys, "search", "topic2")
        assert s["total"] >= 1
        if aid:
            code, e, _ = runj(capsys, "read", aid, "--pages", "1")
            assert code == 2 and e["error"]["code"] == "no_page_anchors" and "--section" in e["error"]["hint"]


def test_server_mode_timeout_keeps_job(capsys, tmp_path, monkeypatch):
    gate = threading.Event()

    def slow_runner(job, ctx):
        ctx.report("mineru", "pretend MinerU is busy")
        gate.wait(30)
        return {"status": "failed", "error": {"code": "cancelled", "message": "test"}, "docs": []}

    h = tmp_path / "srv"
    monkeypatch.setenv("PAPERPARSE_HOME", str(h))
    with LiveServer(h, runner=slow_runner, watch_interval=3600) as srv:
        monkeypatch.setenv("PAPERPARSE_URL", srv.url)
        t0 = time.monotonic()
        code, d, err = runj(capsys, "convert", str(FIX / "sample.mineru.zip"), "--timeout", "1")
        assert code == 4 and d["error"]["code"] == "timeout" and time.monotonic() - t0 < 15
        jid = d["error"]["detail"]["job"]
        assert f"parse-cli status {jid}" in d["error"]["hint"]
        _, s, _ = runj(capsys, "status", jid)
        assert s["job"]["status"] == "running"
        _, c, _ = runj(capsys, "cancel", jid)
        assert c["ok"]
        gate.set()


# install script --------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("powershell") is None, reason="needs Windows PowerShell")
def test_install_script_into_temp_dir(tmp_path):
    import subprocess
    import sys

    script = Path(__file__).parents[1] / "scripts" / "install_cli.ps1"
    ps = ["powershell", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    bindir = tmp_path / "bin"
    env = {k: v for k, v in os.environ.items() if k != "PSModulePath"}
    kw = {"capture_output": True, "text": True, "env": env, "errors": "replace"}  # PowerShell errors use the console code page
    r = subprocess.run(ps + ["-BinDir", str(bindir), "-Python", sys.executable], **kw)
    assert r.returncode == 0, r.stdout + r.stderr
    shim = bindir / "parse-cli.cmd"
    assert shim.exists() and "paperparse.agentcli" in shim.read_text()
    v = subprocess.run(["cmd", "/c", str(shim), "version", "--json"], **kw)
    assert v.returncode == 0 and json.loads(v.stdout)["name"] == "parse-cli"
    foreign = tmp_path / "other"
    foreign.mkdir()
    (foreign / "parse-cli.cmd").write_text("@echo something else")
    r = subprocess.run(ps + ["-BinDir", str(foreign), "-Python", sys.executable], **kw)
    assert r.returncode != 0 and (foreign / "parse-cli.cmd").read_text() == "@echo something else"
    r = subprocess.run(ps + ["-BinDir", str(bindir), "-Uninstall"], **kw)
    assert r.returncode == 0 and not shim.exists()
