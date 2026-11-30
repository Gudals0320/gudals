"""M7 fixes found by naive AI agents using parse-cli: notes vs warnings (verdicts that mean something), progress during
long MinerU runs, status of an input that is being converted, printed page numbers, LaTeXML leftovers."""
import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest

from conftest import block, make_zip
from paperparse.agentcli import main
from paperparse.agentcli import mdselect as M
from paperparse.core.document import Document, Page, split_notes

FIX = Path(__file__).parent / "fixtures" / "inputs"


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("PAPERPARSE_URL", f"http://127.0.0.1:{port}/")
    monkeypatch.setenv("PAPERPARSE_MINERU", str(tmp_path / "no-mineru.exe"))
    from paperparse import arxiv

    monkeypatch.setattr(arxiv.Client, "pdf", lambda self, aid: None)
    monkeypatch.setattr(arxiv.Client, "eprint", lambda self, aid: None)


def runj(capsys, *args):
    code = main([*args, "--json"])
    o = capsys.readouterr()
    return code, json.loads(o.out), o.err


def paged_zip(path: Path, labels: list[str | None], seed: str = "") -> Path:
    pg = []
    for i, lab in enumerate(labels):
        blocks = [block("paragraph_title", f"{i + 1}. Part {i}", level=2),
                  block("text", f"Body text {seed} of page {i + 1} " + " ".join(f"t{i}w{k}" for k in range(20)))]
        if lab is not None:
            blocks.append(block("page_number", lab))
        pg.append({"page_idx": i, "blocks": blocks})
    sc = {"metadata": {"producer": {"name": "mineru", "version": "9.9"}},
          "extensions": {"mineru": {"tier": "standard", "parse_mode": "txt"}}, "pages": pg}
    return make_zip(path, sc)


# A2: notes are not warnings ----------------------------------------------------------------

def test_split_notes_moves_routine_cleanup_but_keeps_lost_drawings():
    real, notes = split_notes(["걷어 낸 구문: setlength 14, usepackage 11", "풀지 못한 참조 2개: a, b",
                               "걷어 낸 구문: tikzpicture 1, usepackage 3", "Crossref 조회를 멈췄다: timeout"])
    assert real == ["풀지 못한 참조 2개: a, b", "걷어 낸 구문: tikzpicture 1, usepackage 3"]
    assert notes == ["걷어 낸 구문: setlength 14, usepackage 11", "Crossref 조회를 멈췄다: timeout"]


def test_latex_source_cleanup_is_a_note(tmp_path):
    from paperparse import pipeline

    src = tmp_path / "p"
    src.mkdir()
    (src / "main.tex").write_text(r"""\documentclass{article}
\usepackage{amsmath}\usepackage{graphicx}\setlength{\parindent}{0pt}
\begin{document}\title{Fine Paper}\maketitle
\section{Intro} A perfectly fine paragraph with $x^2$ and words enough to count.
\begin{equation} E = mc^2 \label{e1}\end{equation} See (\ref{e1}).
\end{document}""", encoding="utf-8")
    [r] = pipeline.run([str(src)], tmp_path / "out")
    assert r.status == "ok", r.error
    assert r.warnings == [] and any(n.startswith("걷어 낸 구문:") for n in r.notes)
    meta = json.loads((Path(r.outdir) / "meta.json").read_text(encoding="utf-8"))
    assert meta["warnings"] == [] and meta["notes"] == r.notes
    doc = json.loads((Path(r.outdir) / "document.json").read_text(encoding="utf-8"))
    assert doc["notes"] == r.notes
    assert "warnings:" not in (Path(r.outdir) / "paper.md").read_text(encoding="utf-8").split("---")[1]


def _doc_with_meta(capsys, tmp_path, **meta):
    tmp_path.mkdir(parents=True, exist_ok=True)
    z = paged_zip(tmp_path / "t.zip", [None, None], seed=tmp_path.name)  # distinct content per call
    _, d, _ = runj(capsys, "convert", str(z), "--no-fix")
    r = d["results"][0]
    mp = Path(r["doc"]["dir"]) / "meta.json"
    m = json.loads(mp.read_text(encoding="utf-8"))
    m.update(meta)
    mp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    return r["doc"]["id"]


def test_verdict_rules(capsys, tmp_path):
    did = _doc_with_meta(capsys, tmp_path, warnings=[], notes=["걷어 낸 구문: usepackage 11"],
                         page_scores={"1": [0.95, 0.99], "2": [0.72, 0.99]})
    _, s, _ = runj(capsys, "status", did)
    t = s["trust"]
    assert t["verdict"] == "ok" and t["reasons"] == [] and t["notes"] == ["걷어 낸 구문: usepackage 11"]
    assert t["soft_pages"][0]["page"] == 2 and t["weak_pages"] == [] and t["checked_against_pdf"]
    # an old result that kept the note among warnings: still ok
    did = _doc_with_meta(capsys, tmp_path / "b", warnings=["걷어 낸 구문: setlength 14"], page_scores={})
    _, s, _ = runj(capsys, "status", did)
    assert s["trust"]["verdict"] == "ok" and s["trust"]["notes"] == ["걷어 낸 구문: setlength 14"]
    # real problems: a warning, a weak page
    did = _doc_with_meta(capsys, tmp_path / "c", warnings=["p.2 table → 교체 실패, 표가 깨졌을 수 있음"],
                         page_scores={"2": [0.5, 0.9]})
    _, s, _ = runj(capsys, "status", did)
    assert s["trust"]["verdict"] == "check" and len(s["trust"]["reasons"]) == 2
    code = main(["status", did])
    out = capsys.readouterr().out
    assert code == 0 and "because: warning: p.2 table" in out and "weak page 2" in out


def test_migrate_notes_rewrites_old_library(tmp_path):
    from paperparse.jobs.runner import NOTES_MARK, migrate_notes
    from paperparse.jobs.store import Store

    h = tmp_path / "lib"
    d = h / "docs" / "d1"
    d.mkdir(parents=True)
    old = ["걷어 낸 구문: usepackage 2"]
    (d / "meta.json").write_text(json.dumps({"warnings": old}), encoding="utf-8")
    (d / "document.json").write_text(json.dumps({"schema_version": 1, "warnings": old}), encoding="utf-8")
    (d / "paper.md").write_text("---\ntitle: \"x\"\nwarnings: 1 (meta.json)\n---\n\nbody\n", encoding="utf-8")
    st = Store(h / "paperparse.sqlite")
    st.put_document({"id": "d1", "slug": "x", "out_dir": str(d), "counts": {"warnings": 1}})
    assert migrate_notes(st, h) == 1 and (h / NOTES_MARK).exists()
    assert json.loads((d / "meta.json").read_text(encoding="utf-8")) == {"warnings": [], "notes": old}
    assert json.loads((d / "document.json").read_text(encoding="utf-8"))["notes"] == old
    assert "warnings:" not in (d / "paper.md").read_text(encoding="utf-8")
    assert st.get_document("d1")["counts"] == {"warnings": 0, "notes": 1}
    assert migrate_notes(st, h) == 0  # once
    # files already moved (another library opened the same folder) but this record still counts the old warning
    (h / NOTES_MARK).unlink()
    st.put_document({"id": "d1", "slug": "x", "out_dir": str(d), "counts": {"warnings": 1}})
    assert migrate_notes(st, h) == 1 and st.get_document("d1")["counts"] == {"warnings": 0, "notes": 1}
    st.close()


# A3: progress ------------------------------------------------------------------------------

class _Lib:
    def __init__(self, store):
        self.store = store


def test_heartbeat_lines(tmp_path):
    from paperparse.agentcli.backend import Heartbeat
    from paperparse.jobs.store import Store

    st = Store(tmp_path / "s.sqlite")
    hb = Heartbeat(lambda s: None, _Lib(st), 15, rate=2.0, overhead=0.0)
    hb.feed({"stage": "mineru", "level": "debug", "data": {"elapsed": 30.0, "pages_done": 10, "pages_total": 20,
                                                           "step": {"name": "VLM Predict", "n": 3, "total": 13}}})
    line = hb.line()
    assert "MinerU on GPU 30 s" in line and "pages 10/20 done" in line and "~10 s left" in line
    assert "VLM Predict 3/13" in line
    hb.feed({"stage": "gpu_wait", "data": {"holder": {"pid": 42, "what": "mineru x", "since": time.time() - 5}}})
    assert "waiting for the GPU: pid 42 (mineru x)" in hb.line()
    run = st.create_job([{"kind": "pdf", "value": "a.pdf"}], {})
    st.claim(run["id"])
    st.create_job([{"kind": "pdf", "value": "b.pdf"}], {})
    mine = st.create_job([{"kind": "pdf", "value": "c.pdf"}], {})
    hb.job, hb.ev = mine["id"], None
    assert "queued, 2 job(s) ahead (now running " + run["id"] in hb.line()
    st.close()


def test_heartbeat_prints_when_quiet_for_an_interval(tmp_path):
    from paperparse.agentcli.backend import Heartbeat
    from paperparse.jobs.store import Store

    st = Store(tmp_path / "s.sqlite")
    lines = []
    with Heartbeat(lines.append, _Lib(st), 0.6) as hb:
        hb.feed({"stage": "mineru", "data": {"elapsed": 1.0, "pages_done": 0, "pages_total": 4}})
        time.sleep(1.6)
    assert lines and all(x.startswith("progress: ") for x in lines) and len(lines) <= 3
    st.close()


def test_mineru_rate_ignores_rebuilds_and_crossref(tmp_path):
    from paperparse.agentcli.library import Library

    lib = Library(tmp_path / "h")
    for i, meta in enumerate([{"seconds": 0.1, "timings": {"covers": 0.0}},  # rebuilt from a zip
                              {"seconds": 90, "timings": {"mineru": 20.0, "repair": 0.0, "crossref": 60}},
                              {"seconds": 30, "timings": {"mineru": 20.0}},
                              {"seconds": 0.2}]):  # old record, rebuilt
        d = tmp_path / f"d{i}"
        d.mkdir()
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        lib.store.put_document({"id": f"d{i}", "slug": f"s{i}", "out_dir": str(d), "route": "mineru", "pages": 10})
    assert lib.mineru_rate() == (2.0, 2)
    lib.close()


def test_printed_range_with_article_numbers():
    from paperparse.exporters.markdown import printed_range

    doc = Document(pages=[Page(1), Page(2, label="093302-1"), Page(3, label="093302-2")])
    assert printed_range(doc) == "093302-1 to 093302-2"


def test_convert_announces_mineru_time(capsys, tmp_path, monkeypatch):
    import pymupdf

    from paperparse.agentcli import backend

    pdf = tmp_path / "plain.pdf"
    d = pymupdf.open()
    for _ in range(3):
        d.new_page().insert_text((72, 72), "Plain text.")
    d.save(pdf)
    d.close()
    fake = tmp_path / "mineru-kit.exe"
    fake.write_text("x")
    monkeypatch.setenv("PAPERPARSE_MINERU", str(fake))
    monkeypatch.setattr(backend.Work, "run_job", lambda self, *a, **k: {"id": "j0", "status": "failed",
                                                                        "error": {"code": "mineru_failed", "message": "x"}})
    main(["convert", str(pdf)])
    err = capsys.readouterr().err
    assert "3 page(s) -> MinerU on the local GPU, expect ~29 s (typical: ~20 s model load + 3 s/page" in err


def test_tracker_shows_mineru_pages():
    from paperparse.jobs.queue import Tracker

    t = Tracker()
    t.feed({"stage": "plan", "data": {"jobs": [{"slug": "a"}]}})
    t.feed({"stage": "mineru", "level": "debug", "data": {"elapsed": 12.0, "pages_done": 5, "pages_total": 10}})
    s = t.snapshot()
    assert s["stage"] == "mineru" and not s["indeterminate"] and 40 <= s["percent"] <= 50
    assert "쪽 5/10" in s["message"]


# A4: status of an input being converted -------------------------------------------------------

def test_status_of_input_being_converted(capsys, tmp_path, monkeypatch):
    from paperparse.jobs.store import Store

    h = Path(os.environ["PAPERPARSE_HOME"])
    pdf = tmp_path / "busy.pdf"
    pdf.write_bytes(b"%PDF-1.4 busy")
    copy = tmp_path / "upload" / "copy.pdf"  # the app converts its own upload copy: matched by content
    copy.parent.mkdir()
    copy.write_bytes(pdf.read_bytes())
    st = Store(h / "paperparse.sqlite")
    j = st.create_job([{"kind": "pdf", "value": str(copy), "name": "copy.pdf"}], {})
    st.claim(j["id"])
    st.set_progress(j["id"], {"stage": "mineru", "label": "MinerU(GPU)", "percent": 30})
    code, s, _ = runj(capsys, "status", str(pdf))
    assert code == 0 and s["converting"] is True and s["job"]["id"] == j["id"]
    assert s["job"]["status"] == "running" and s["job"]["progress"]["stage_en"] == "MinerU on GPU"
    assert f"parse-cli status {j['id']} --wait" in s["hint"]
    q = st.create_job([{"kind": "arxiv", "value": "2401.01234v2"}], {})
    code, s, _ = runj(capsys, "status", "2401.01234")
    assert code == 0 and s["job"]["id"] == q["id"] and s["job"]["queue_position"] == 2
    code, s, _ = runj(capsys, "status", "2401.09999")
    assert code == 2 and s["error"]["code"] == "doc_not_found"
    threading.Timer(0.8, lambda: st.finish_job(j["id"], "failed", error={"code": "mineru_failed", "message": "x"})).start()
    code, s, _ = runj(capsys, "status", str(pdf), "--wait", "--timeout", "10")
    assert code == 1 and s["error"]["code"] == "conversion_failed"
    st.close()


# A5: printed page numbers ----------------------------------------------------------------------

def test_page_label_parsing():
    from paperparse.importers.mineru_pdf import page_label

    assert [page_label(x) for x in ("12", "- 12 -", "Page 7", "3 of 20", "xii", "S3", "055032-3", "Vol. 21", "")] == \
        ["12", "12", "7", "3", "xii", "S3", "055032-3", None, None]


def test_page_label_from_headers_and_footers():
    from paperparse.importers.mineru_pdf import from_structured

    sc = {"pages": [
        {"page_idx": 0, "blocks": [block("header", "PHYSICS OF PLASMAS 22, 123503 (2015)"), block("text", "a"),
                                   block("footer", "22, 123503-1")]},
        {"page_idx": 1, "blocks": [block("header", "123503-2 Lee, Kim, and Chung"), block("text", "b")]},
        {"page_idx": 2, "blocks": [block("header", "123503-3"), block("header", "Lee, Kim, and Chung"), block("text", "c"),
                                   block("page_number", "77")]},
        {"page_idx": 3, "blocks": [block("header", "IEEE TRANSACTIONS ON ELECTRON DEVICES, VOL. 70, NO. 2"),
                                   block("text", "d")]}]}
    doc = from_structured(sc)
    assert [p.label for p in doc.pages] == ["123503-1", "123503-2", "77", None]  # a page_number block wins


def test_assign_page_labels_offset_outliers_and_gaps():
    from paperparse.importers.mineru_pdf import assign_page_labels

    doc = Document(pages=[Page(n) for n in range(1, 9)])
    # cover page 1, first article page 2 unnumbered, 3..7 numbered 436..440, page 5 a stray "1949"
    assign_page_labels(doc, {3: "436", 4: "437", 5: "1949", 6: "439", 7: "440"})
    labels = {p.number: p.label for p in doc.pages}
    assert labels == {1: None, 2: None, 3: "436", 4: "437", 5: "438", 6: "439", 7: "440", 8: None}
    assert doc.page(5).extra.get("label_inferred") is True


def test_printed_anchors_in_markdown_and_read(capsys, tmp_path):
    z = paged_zip(tmp_path / "j.zip", [None, "346", "347", "348"])
    _, d, _ = runj(capsys, "convert", str(z), "--no-fix")
    md = Path(d["results"][0]["files"]["md"]).read_text(encoding="utf-8")
    assert "<!-- p.1 -->" in md and "<!-- p.2 printed=346 -->" in md and "<!-- p.4 printed=348 -->" in md
    assert "printed_pages: 346-348" in md
    did = d["results"][0]["doc"]["id"]
    _, r, _ = runj(capsys, "read", did, "--pages", "3")
    assert "<!-- p.3 printed=347 -->" in r["text"] and "page 4" not in r["text"]
    _, r, _ = runj(capsys, "read", did, "--toc")
    assert [h.get("printed") for h in r["toc"]] == [None, "346", "347", "348"]
    _, r, _ = runj(capsys, "read", did, "--section", "Part 2")
    assert r["text"].startswith("<!-- p.3 printed=347 -->")
    doc = json.loads((Path(d["results"][0]["doc"]["dir"]) / "document.json").read_text(encoding="utf-8"))
    assert [p.get("label") for p in doc["pages"]] == [None, "346", "347", "348"]


def test_mdselect_reads_both_anchor_forms():
    body = "<!-- p.1 -->\n\n## A\n\nx\n\n<!-- p.2 printed=10 -->\n\n## B\n\ny\n"
    assert M.pages_of(body.split("\n")) == [1, 2]
    assert M.select_pages(body, "2").startswith("<!-- p.2 printed=10 -->")


def test_web_view_shows_printed_page():
    js = (Path(__file__).parents[1] / "src/paperparse/app/web/docview.js").read_text(encoding="utf-8")
    assert "인쇄 ' + lab" in js and "d.notes" in js
    assert "spanPages.length > 1" in js  # '1쪽 → 1쪽에 걸침' (two columns of one page) is not shown


# QA: AIP Publishing cover pages -------------------------------------------------------------

def test_aip_cover_page_dropped_and_title_fixed():
    from paperparse.importers.mineru_pdf import from_structured
    from paperparse.processors.covers import drop_covers

    sc = {"pages": [
        {"page_idx": 0, "blocks": [block("doc_title", "RESEARCH ARTICLE | DECEMBER 07 2015"),
                                   block("doc_title", "The sheath effect on the floating harmonic method"),
                                   block("text", "Check for updates"), block("text", "https://doi.org/10.1063/1.4936347"),
                                   block("paragraph_title", "Articles You May Be Interested In"),
                                   block("text", "Compensation of the sheath effects in cylindrical floating probes")]},
        {"page_idx": 1, "blocks": [block("doc_title", "[The sheath effect on the floating harmonic method]"
                                                      "(http://dx.doi.org/10.1063/1.4936347)"),
                                   block("text", "Body text."), block("page_number", "123503-1")]}]}
    doc = drop_covers(from_structured(sc))
    assert doc.pages[0].kind == "cover" and all(b.page == 2 for b in doc.blocks)
    assert doc.meta.title == "The sheath effect on the floating harmonic method"


def test_titles_are_plain_text():
    from paperparse.importers.mineru_pdf import from_structured
    from paperparse.util import plain_title

    assert plain_title("**교란을 최소화하는 진단 방안**") == "교란을 최소화하는 진단 방안"
    assert plain_title("[A *b* title](http://x) with H<sub>2</sub>") == "A *b* title with H2"
    doc = from_structured({"pages": [{"page_idx": 0, "blocks": [block("doc_title", "**Bold Slide Title**")]}]})
    assert doc.meta.title == "Bold Slide Title"


def test_non_cover_first_page_kept():
    from paperparse.processors.covers import is_cover_text

    assert not is_cover_text("Introduction. Articles you may be interested in reading are cited below.")
    assert is_cover_text("View Online Export Citation ... Articles You May Be Interested In ...")


# QA: finished documents reach the library before the rest of the job ---------------------------

ARXIV_HTML = Path("D:/workspace/parser/out/e2e/.cache/arxiv/2611.22461v1.html")


@pytest.mark.skipif(not ARXIV_HTML.exists(), reason="cached arXiv HTML")
def test_arxiv_doc_published_while_mineru_still_runs(tmp_path, monkeypatch):
    import shutil

    import pymupdf

    from paperparse import mineru
    from paperparse.errors import MinerUFailed
    from paperparse.jobs.queue import JobQueue
    from paperparse.jobs.store import Store

    h = tmp_path / "home"
    (h / "cache" / "arxiv").mkdir(parents=True)
    shutil.copy2(ARXIV_HTML, h / "cache" / "arxiv" / ARXIV_HTML.name)
    pdf = tmp_path / "plain.pdf"
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), "Plain text.")
    d.save(pdf)
    d.close()
    gate, started = threading.Event(), threading.Event()

    def slow_mineru(*a, **k):
        started.set()
        gate.wait(30)
        raise MinerUFailed("test: no MinerU")

    monkeypatch.setattr(mineru, "run", slow_mineru)
    st = Store(h / "paperparse.sqlite")
    q = JobQueue(st, h)
    seen = []
    q.listeners.append(lambda kind, data: seen.append(kind) if kind == "document" else None)
    job = st.create_job([{"kind": "arxiv", "value": ARXIV_HTML.stem}, {"kind": "pdf", "value": str(pdf)}],
                        {"source": "auto", "fix": False})
    t = threading.Thread(target=q._run, args=(st.claim(job["id"]),), daemon=True)
    t.start()
    try:
        assert started.wait(30)
        docs = st.list_documents()
        assert len(docs) == 1 and docs[0]["route"] == "arxiv-html" and Path(docs[0]["out_dir"], "paper.md").exists()
        assert seen == ["document"]  # indexed once, already
    finally:
        gate.set()
        t.join(30)
    final = st.get_job(job["id"])
    assert final["status"] == "done" and final["error"]["code"] == "partial"
    assert len(st.list_documents()) == 1 and seen == ["document"]  # not stored or indexed twice
    st.close()


def test_cli_takes_its_doc_as_soon_as_the_app_publishes_it(tmp_path):
    from paperparse.agentcli.backend import Work
    from paperparse.agentcli.library import Library

    h = tmp_path / "home"
    lib = Library(h)
    job = lib.store.create_job([{"kind": "arxiv", "value": "2401.00001"}, {"kind": "pdf", "value": "x.pdf"}], {})
    lib.store.claim(job["id"])
    d = h / "docs" / "d1"
    d.mkdir(parents=True)

    def publish():
        lib.store.put_document({"id": "d1", "slug": "a", "out_dir": str(d), "source": {"arxiv_id": "2401.00001"}})

    threading.Timer(1.0, publish).start()
    t0 = time.monotonic()
    rec, final = Work(lib, quiet=True).wait_for_doc(job["id"], "arxiv:2401.00001", time.monotonic() + 20)
    assert rec["id"] == "d1" and final is None and time.monotonic() - t0 < 10
    assert lib.store.get_job(job["id"])["status"] == "running"  # the rest of the job goes on
    lib.close()


# QA: citations between publisher PDFs -----------------------------------------------------------

def test_reference_doi_from_link_and_doc_doi_without_markdown():
    from paperparse.core.document import Block, Reference
    from paperparse.importers.mineru_pdf import ref_text
    from paperparse.library import refs as R

    r = Reference(ref_text("3<sub>M</sub>. H. Lee, S. H. Jang, and C. W. Chung, [J. Appl. Phys.]"
                           "(http://dx.doi.org/10.1063/1.2204352) 101(3), 033305 (2007)."))
    assert r.text.startswith("[3] M. H. Lee") and R.reference_keys(r)["doi"] == "10.1063/1.2204352"
    assert ref_text("25<sub>M</sub>.-H. Lee, X") == "[25] M.-H. Lee, X"
    doc = Document(blocks=[Block("paragraph", "Cite as: Rev. Sci. Instrum. 92, 053511 (2021); doi: 10.1063/5.0044115**",
                                 page=1)])
    assert R.document_keys(doc)["doi"] == "10.1063/5.0044115"
    assert R.norm_doi("https://doi.org/10.1063/1.2204352**") == "10.1063/1.2204352"


def test_crossref_accepts_titleless_physics_reference_by_numbers(tmp_path):
    from paperparse.core.document import Reference
    from paperparse.exporters.bibtex import parse
    from paperparse.library import crossref

    item = {"DOI": "10.1063/1.2204352", "title": ["Floating probe for electron temperature and ion density measurement"],
            "author": [{"family": "Lee", "given": "Min-Hyong"}, {"family": "Jang"}], "volume": "101",
            "article-number": "033305", "issued": {"date-parts": [[2007, 2]]}}
    other = dict(item, DOI="10.1063/9.9", volume="102")
    c = crossref.Client(tmp_path, fetch=lambda url: {"message": {"items": [other, item]}}, interval=0)
    f = parse(Reference("[10] M.H. Lee, S.H. Jang, C.W. Chung, J. Appl. Phys. 101 (2007) 033305."))
    got = crossref.resolve(f, c)
    assert got and got["doi"] == "10.1063/1.2204352" and got["score"] == 0.9
    f2 = parse(Reference("[11] K. Kim, S. Park, J. Appl. Phys. 101 (2007) 033305."))  # other first author
    assert crossref.resolve(f2, c) is None
    f3 = parse(Reference("[12] M.H. Lee, S.H. Jang, C.W. Chung, J. Appl. Phys. 101 (2008) 033305."))  # other year
    assert crossref.resolve(f3, c) is None


# A6: LaTeXML leftovers -------------------------------------------------------------------------

def test_latexml_drops_error_spans_and_lone_macros():
    from bs4 import BeautifulSoup

    from paperparse.latexml import drop_leftovers

    html = ('<article class="ltx_document"><div class="ltx_para" id="p1"><span class="ltx_ERROR undefined">'
            '\\workshoptitle</span> <p class="ltx_p">PALM workshop</p></div>'
            '<div class="ltx_para"><p class="ltx_p">\\icmlsetsymbol</p></div>'
            '<p class="ltx_p">Real text with \\emph-like words stays.</p>'
            '<pre>\\verbatim</pre></article>')
    art = BeautifulSoup(html, "lxml").select_one("article")
    assert drop_leftovers(art) == 2
    text = art.get_text(" ")
    assert "workshoptitle" not in text and "icmlsetsymbol" not in text
    assert "PALM workshop" in text and "Real text with" in text and "\\verbatim" in text
    assert len(art.select("div.ltx_para")) == 1


def test_latexml_author_thanks_become_footnotes():
    from paperparse import latexml

    html = ('<html><body><article class="ltx_document"><h1 class="ltx_title ltx_title_document">T</h1>'
            '<div class="ltx_authors"><span class="ltx_creator ltx_role_author"><span class="ltx_personname">A. One'
            '</span><span class="ltx_note ltx_role_thanks"><sup class="ltx_note_mark">†</sup><span class="ltx_note_outer">'
            '<span class="ltx_note_content"><sup class="ltx_note_mark">†</sup><span class="ltx_note_type">thanks: </span>'
            'Equal contribution.</span></span></span></span> <span class="ltx_creator ltx_role_author">'
            '<span class="ltx_personname">B. Two<span class="ltx_note ltx_role_footnotemark"><sup class="ltx_note_mark">1'
            '</sup><span class="ltx_note_outer"><span class="ltx_note_content"><sup class="ltx_note_mark">1</sup>'
            '<span class="ltx_note_type">footnotemark: </span><span class="ltx_tag ltx_tag_note">1</span></span></span>'
            '</span></span></span></div><div class="ltx_para"><p class="ltx_p">Body.</p></div></article></body></html>')
    md = latexml.convert(html, "0000.00000").markdown
    assert "thanks:" not in md and "footnotemark" not in md and "^1^" not in md
    assert "[^†]: Equal contribution." in md and "A. One[^†]" in md


@pytest.mark.skipif(not Path("D:/workspace/parser/out/e2e/.cache/arxiv/2611.22461v1.html").exists(),
                    reason="cached arXiv HTML")
def test_arxiv_html_has_no_workshoptitle():
    from paperparse import latexml

    html = Path("D:/workspace/parser/out/e2e/.cache/arxiv/2611.22461v1.html").read_text(encoding="utf-8")
    md = latexml.convert(html, "2611.22461v1").markdown
    assert "workshoptitle" not in md and md.lstrip().startswith("PALM:")
