"""parse-cli: the AI-agent-facing command line of paperparse.

Commands: help, guide, read, convert, formats, inputs, doctor, status, jobs, cancel, search, library, get, watch,
serve, version. Every command takes --json. Exit codes and error codes: contract.py. 'parse-cli help --json' is the
full contract, built from the same argparse parsers the commands use.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

from .. import __version__
from . import texts
from .contract import EXIT_CODES, FAILED, INTERNAL, OK, CliError, error_codes, error_dict

CONTRACT_VERSION = 1
PROG = "parse-cli"


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # usage errors become CliError (exit 2, JSON when --json)
        raise CliError("usage_error", f"{self.prog}: {message}",
                       hint=f"Run '{self.prog} --help' for its options, or 'parse-cli help' for all commands.")


def _common(p: argparse.ArgumentParser, *, backend: bool = False, progress: bool = False) -> None:
    p.add_argument("--json", action="store_true", help="print one JSON object on stdout (errors too)")
    p.add_argument("--home", metavar="DIR", help="library folder (default: PAPERPARSE_HOME or <repo>/library)")
    if backend:
        g = p.add_mutually_exclusive_group()
        g.add_argument("--local", action="store_true", help="run in this process even if the app server is running")
        g.add_argument("--server", metavar="URL", help="use this app server (default: PAPERPARSE_URL or "
                                                       "http://127.0.0.1:8765/ when it serves the same library)")
    if progress:
        p.add_argument("-q", "--quiet", action="store_true", help="no progress lines on stderr")


def _conv_opts(p: argparse.ArgumentParser, *, crossref_default: str) -> None:
    p.add_argument("--source", choices=["auto", "arxiv", "latex", "pdf"], default="auto",
                   help="route: auto = arXiv HTML -> arXiv LaTeX -> MinerU (default); see 'parse-cli guide sources'")
    p.add_argument("--no-fix", action="store_true", help="do not re-run bad pages with MinerU (faster; warnings only)")
    p.add_argument("--force", action="store_true", help="convert again even if the library has it (replaces that doc)")
    p.add_argument("--timeout", type=float, metavar="SECONDS",
                   help="stop waiting after this long (server mode: for the job; in-process: for the GPU). Exit 4")
    p.add_argument("--pdf", metavar="PDF", help="original PDF for a MinerU zip input (text-layer checks, page view)")
    cr = p.add_mutually_exclusive_group()
    cr.add_argument("--crossref", dest="crossref", action="store_true", default=None,
                    help="look up reference DOIs on Crossref for references.bib (network, ~1.5 s per reference)")
    cr.add_argument("--no-crossref", dest="crossref", action="store_false",
                    help=f"no Crossref lookups (default: {crossref_default})")


def build_parser() -> argparse.ArgumentParser:
    ap = _Parser(prog=PROG, add_help=False, description="Turn papers into Markdown and other formats for AI agents.")
    ap.add_argument("-h", "--help", action="store_true", help="short help")
    ap.add_argument("--version", action="store_true", help="print the version")
    sub = ap.add_subparsers(dest="command", parser_class=_Parser, metavar="COMMAND")

    p = sub.add_parser("help", help="short help; 'help <command>' for one command; 'help --json' = full contract")
    p.add_argument("topic", nargs="?", metavar="COMMAND", help="a command name")
    p.add_argument("--json", action="store_true", help="the full machine-readable contract")

    p = sub.add_parser("guide", help="decision rules: formats, sources, reading cheaply, trust, library, limits, errors")
    p.add_argument("topic", nargs="?", choices=list(texts.GUIDE_ORDER), help="one topic (default: all)")
    p.add_argument("--json", action="store_true", help="topics as JSON")

    p = sub.add_parser("read", help="convert if needed and print the Markdown on stdout",
                       description="Convert the input if the library does not have it yet, then print paper.md. "
                                   "Progress goes to stderr. Truncation is always explicit (a final marker line).")
    p.add_argument("input", help="PDF / DOCX / PPTX / XLSX / image / LaTeX path, arXiv id or URL, or doc id")
    sel = p.add_argument_group("selection")
    sel.add_argument("--toc", action="store_true", help="print the outline (headings, pages, tokens) instead of text")
    sel.add_argument("--pages", metavar="A-B", help="only these pages: 3, 3-5 or 3- (needs <!-- p.N --> markers)")
    sel.add_argument("--section", metavar="NAME", help="only this section (heading match, case-insensitive)")
    sel.add_argument("--max-tokens", type=int, metavar="N", help="stop after about N tokens (marker says how to go on)")
    sel.add_argument("--from-line", type=int, default=1, metavar="N", help="start at line N of the selection")
    sel.add_argument("--with-refs", action="store_true", help="append references.md")
    _conv_opts(p, crossref_default="off for read: reading needs no DOIs")
    _common(p, backend=True, progress=True)

    p = sub.add_parser("convert", help="convert inputs into the library and print the result paths",
                       description="Convert inputs (reusing what the library has) and print result paths.")
    p.add_argument("inputs", nargs="+", help="inputs: files, folders of PDFs, arXiv ids/URLs, doc ids")
    p.add_argument("--to", default="md", metavar="FORMATS",
                   help="comma list: md, tex, typ, html, docx, chunks, bib, assets, json, all (default md; "
                        "md and json are always made)")
    p.add_argument("-o", "--out", metavar="DIR", help="also copy each result to DIR/<slug>/")
    _conv_opts(p, crossref_default="the app setting network_lookups, on unless PAPERPARSE_OFFLINE=1")
    _common(p, backend=True, progress=True)

    p = sub.add_parser("formats", help="output formats, aliases, when to use each, tool availability")
    _common(p)
    p = sub.add_parser("inputs", help="accepted inputs (kinds, extensions) and tool availability")
    _common(p)
    p = sub.add_parser("doctor", help="check tools (pandoc, typst, xelatex, MinerU, GPU), GPU lock, server, library, disk")
    _common(p, backend=True)

    p = sub.add_parser("status", help="overview; or a job (j...) progress; or a doc's trust summary")
    p.add_argument("target", nargs="?", help="job id, doc id, or an input (path / arXiv id)")
    p.add_argument("--wait", action="store_true", help="for a job: wait until it ends")
    p.add_argument("--timeout", type=float, metavar="SECONDS", help="with --wait: stop waiting after this long (exit 4)")
    _common(p, backend=True)

    p = sub.add_parser("jobs", help="recent jobs (the app's and parse-cli's)")
    p.add_argument("--status", help="filter: queued,running,done,failed,cancelled")
    p.add_argument("--limit", type=int, default=20)
    _common(p, backend=True)

    p = sub.add_parser("cancel", help="cancel a queued or running job (running jobs: server mode)")
    p.add_argument("job", help="job id (j...)")
    _common(p, backend=True)

    p = sub.add_parser("search", help="full-text search over the whole library (with pages)")
    p.add_argument("query", help='words, "exact phrase", OR, prefix*')
    p.add_argument("--doc", help="only this doc id")
    p.add_argument("--type", help="block types: paragraph,heading,equation,table,figure,caption,reference")
    p.add_argument("--limit", type=int, default=10)
    _common(p, backend=True)

    p = sub.add_parser("library", help="'library list': the documents in the library")
    p.add_argument("action", nargs="?", choices=["list"], default="list")
    p.add_argument("--query", "-k", help="filter by title/slug substring")
    p.add_argument("--limit", type=int, default=50)
    _common(p, backend=True)

    p = sub.add_parser("get", help="list a doc's files, print one (--file), or its path (--path)")
    p.add_argument("doc", help="doc id, arXiv id, file path, or slug")
    p.add_argument("--file", metavar="NAME", help="file in the doc folder (paper.md, meta.json, ...) or a format "
                                                  "alias (md, tex, bib, chunks, ...)")
    p.add_argument("--path", action="store_true", help="print the absolute path instead of the content")
    _common(p, backend=True)

    p = sub.add_parser("watch", add_help=False, help="watch folders and convert new PDFs (same as 'paperparse watch')")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p = sub.add_parser("serve", add_help=False, help="run the local web app/API server (same as 'paperparse serve')")
    p.add_argument("rest", nargs=argparse.REMAINDER)
    p = sub.add_parser("version", help="print the version")
    p.add_argument("--json", action="store_true")
    return ap


# output -----------------------------------------------------------------------------------

def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    sys.stdout.flush()


def out(s: str = "") -> None:
    sys.stdout.write(s + ("" if s.endswith("\n") else "\n"))


def err(s: str) -> None:
    print(s, file=sys.stderr, flush=True)


def _fmt_tokens(t: dict | None) -> str:
    t = t or {}
    return f"{t.get('paper', 0)}" + (f"+{t['references']} refs" if t.get("references") else "")


# backend choice ---------------------------------------------------------------------------

def _home() -> Path:
    from ..home import home

    return home()


def _port_open(url: str, timeout: float = 0.3) -> bool:
    import socket
    from urllib.parse import urlsplit

    u = urlsplit(url)
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=timeout):
            return True
    except OSError:
        return False


def make_work(a, *, need: bool = True):
    from .backend import ServerClient, Work, health, server_url
    from .library import Library, same_path

    home = _home()
    quiet = getattr(a, "quiet", False)
    if getattr(a, "local", False):
        return Work(Library(home), quiet=quiet), None
    url = server_url(getattr(a, "server", None))
    h = health(url, timeout=3.0) if _port_open(url) else None
    if getattr(a, "server", None) and h is None:
        raise CliError("server_unavailable", f"No paperparse server at {url}")
    if h and (getattr(a, "server", None) or same_path(h.get("home", ""), home)):
        return Work(Library(Path(h["home"])), ServerClient(url), quiet=quiet), h
    return Work(Library(home), quiet=quiet), h


# commands ---------------------------------------------------------------------------------

def cmd_help(a, ap) -> int:
    if a.json:
        emit(contract(ap))
        return OK
    if a.topic:
        sp = _subparsers(ap).get(a.topic)
        if sp is None:
            raise CliError("unknown_command", f"No command {a.topic!r}",
                           hint="Commands: " + ", ".join(_subparsers(ap)))
        out(sp.format_help())
        return OK
    out(texts.HELP)
    return OK


def cmd_guide(a, ap) -> int:
    if a.json:
        emit({"ok": True, "topics": {t: texts.guide(t) for t in texts.GUIDE_ORDER}})
    else:
        out(texts.guide(a.topic))
    return OK


def _ensure(a, work, inputs, formats):
    from .backend import ensure

    return ensure(work, inputs, formats=formats, source=a.source, fix=not a.no_fix, force=a.force,
                  timeout=a.timeout, crossref=a.crossref, pdf=a.pdf)


def _item_error(it) -> CliError:
    from .contract import exit_for

    e = error_dict(it.error) or {}
    code = e.get("code") or "error"
    return CliError(code, f"{it.raw}: {e.get('message', '')}", hint=e.get("hint"),
                    exit=3 if exit_for(code) == 3 else FAILED, **(e.get("detail") or {}))


def cmd_read(a, ap) -> int:
    from . import mdselect as M
    from .library import parse_formats, summary

    if a.pages and a.section:
        raise CliError("usage_error", "Use --pages or --section, not both", hint="Pick one; --toc shows both pages and sections.")
    if a.crossref is None:
        a.crossref = False  # reading needs no reference DOIs; they cost ~1.5 s per reference on first conversion
    work, _ = make_work(a)
    items = _ensure(a, work, [a.input], parse_formats("md"))
    if len(items) != 1:
        raise CliError("usage_error", f"read takes one document; {a.input} gives {len(items)}",
                       hint="Use 'parse-cli convert <folder>' for many, then 'parse-cli read <doc id>'.")
    it = items[0]
    if not it.ok:
        raise _item_error(it)
    rec = it.rec
    d = Path(rec["out_dir"])
    text = (d / "paper.md").read_text(encoding="utf-8")
    front, body = M.split_front(text)
    info = summary(rec)
    if not a.quiet:
        err(f"parse-cli: {rec['id']} | {rec.get('route')} | {_fmt_tokens(rec.get('tokens'))} tokens | "
            f"{'cached' if it.cached else 'converted'} | {d / 'paper.md'}")
    if a.toc:
        toc = M.outline(body)
        if a.json:
            emit({"ok": True, "doc": info, "cached": it.cached, "toc": toc, "front_matter": front})
        else:
            out(front.rstrip("\n"))
            out(f"Outline of {rec['id']} (page | tokens | heading). Read one: parse-cli read {rec['id']} --section \"<heading>\"")
            for h in toc:
                pg = f"p.{h['page']}" if h["page"] is not None else "-"
                if h.get("printed"):
                    pg += f"({h['printed']})"
                out(f"{'  ' * (h['level'] - 1)}{pg:>5} {h['tokens']:>6}  {'#' * h['level']} {h['title']}")
        return OK
    sel, hit = "", None
    if a.pages:
        body = M.select_pages(body, a.pages)
        sel = f" --pages {a.pages}"
    elif a.section:
        body, hit = M.select_section(body, a.section)
        sel = f" --section \"{a.section}\""
    if a.with_refs:
        refs = d / "references.md"
        if refs.exists():
            body = body.rstrip("\n") + "\n\n" + refs.read_text(encoding="utf-8")
        sel += " --with-refs"
    sl = M.slice_tokens(body, max_tokens=a.max_tokens, from_line=a.from_line)
    nxt = None
    if sl["truncated"]:
        nxt = f"parse-cli read {rec['id']}{sel} --from-line {sl['last_line'] + 1}" + \
              (f" --max-tokens {a.max_tokens}" if a.max_tokens else "")
    head = front if a.from_line == 1 else ""
    if a.json:
        emit({"ok": True, "doc": info, "cached": it.cached, "front_matter": front, "text": sl["text"],
              "selection": {"pages": a.pages, "section": hit["title"] if hit else None, "with_refs": a.with_refs,
                            "first_line": sl["first_line"], "last_line": sl["last_line"],
                            "total_lines": sl["total_lines"], "tokens": sl["tokens"]},
              "truncated": sl["truncated"], "next": nxt, "file": str(d / "paper.md")})
        return OK
    sys.stdout.write(head + sl["text"])
    if nxt:
        out(f"<!-- parse-cli: truncated at ~{sl['tokens']} tokens; showed lines {sl['first_line']}-{sl['last_line']} "
            f"of {sl['total_lines']}. Continue: {nxt} -->")
    sys.stdout.flush()
    return OK


def cmd_convert(a, ap) -> int:
    from .library import parse_formats, SHORT

    formats = parse_formats(a.to)
    work, _ = make_work(a)
    items = _ensure(a, work, a.inputs, formats)
    copies = {}
    if a.out:
        for it in items:
            if it.ok:
                copies[it.raw] = str(work.lib.copy_out(it.rec, Path(a.out)))
    ok = all(it.ok for it in items)
    results = []
    for it in items:
        r = it.to_dict(formats)
        if it.raw in copies:
            r["copy"] = copies[it.raw]
        results.append(r)
    code = OK if ok else _fail_exit(items)
    if a.json:
        emit({"ok": ok, "mode": work.mode, "library": str(work.lib.home), "formats": [SHORT.get(f, f) for f in formats],
              "results": results})
        return code
    for r in results:
        if r["ok"]:
            d = r["doc"]
            out(f"ok  {d['id']}  {'(cached) ' if r['cached'] else ''}{d['route']}  pages {d['pages'] or '-'}  "
                f"tokens {_fmt_tokens(d['tokens'])}  warnings {d['warnings']}  fixes {d['fixes']}")
            out(f"    title: {d['title']}")
            for k, v in r["files"].items():
                out(f"    {k + ':':11} {v}")
            out(f"    {'dir:':11} {d['dir']}")
            if r.get("copy"):
                out(f"    {'copy:':11} {r['copy']}")
        else:
            e = r["error"]
            out(f"FAILED  {r['input']}  [{e.get('code')}] {e.get('message')}")
            out(f"    hint: {e.get('hint')}")
    if not ok:
        err(f"parse-cli: {sum(not r['ok'] for r in results)} of {len(results)} failed")
    return code


def _fail_exit(items) -> int:
    from .contract import exit_for

    codes = {exit_for((error_dict(it.error) or {}).get("code") or "error") for it in items if not it.ok}
    return 3 if codes == {3} else FAILED


def cmd_formats(a, ap) -> int:
    from ..core.registry import exporter_info
    from .library import ALIASES, BASE, ORDER, SHORT

    rank = {n: i for i, n in enumerate(ORDER)}
    info = sorted(exporter_info(), key=lambda e: rank.get(e["name"], 99))
    rows = []
    for e in info:
        rows.append({"format": SHORT.get(e["name"], e["name"]), "exporter": e["name"],
                     "aliases": sorted(k for k, v in ALIASES.items() if v == e["name"]),
                     "files": e["extensions"], "when": e["when"], "available": e["available"],
                     "missing_tools": e["missing_tools"], "optional_tools": e["optional_tools"],
                     "always_made": e["name"] in BASE})
    if a.json:
        emit({"ok": True, "formats": rows, "default": "md", "always_made": [SHORT[b] for b in BASE]})
        return OK
    out("Formats for 'convert --to' (comma list or all; md and json are always made):")
    for r in rows:
        mark = "ok" if r["available"] else "MISSING " + ",".join(r["missing_tools"])
        out(f"  {r['format']:7} {' '.join(r['files']):10} [{mark}] {r['when']}")
    out("Which to pick: parse-cli guide formats")
    return OK


def cmd_inputs(a, ap) -> int:
    from ..core.registry import importer_info, input_extensions

    info = importer_info()
    kinds = {"pdf": "PDF file (or a folder of PDFs)", "arxiv": "arXiv id or URL (e.g. 1512.03385, arXiv:2401.01234v2)",
             "office": "DOCX, PPTX, XLSX (MinerU flash, no GPU model)", "image": "PNG, JPG, TIFF, WebP, BMP, GIF",
             "latex": ".tex file, LaTeX folder, zip or tar.gz (nothing is executed)",
             "mineru_zip": "MinerU result zip (rebuild without GPU; add --pdf for the original)",
             "doc": "a library doc id (d...) from earlier output"}
    if a.json:
        emit({"ok": True, "kinds": kinds, "extensions": input_extensions(), "importers": info})
        return OK
    out("Inputs (pass any mix; a folder converts each PDF in it):")
    for k, v in kinds.items():
        out(f"  {k:11} {v}")
    out("  extensions: " + " ".join(input_extensions()))
    for e in info:
        if not e["available"]:
            out(f"  note: {e['name']} needs {', '.join(e['missing_tools'])} (missing)")
    return OK


def _check(name, ok, value, hint, required=True):
    return {"name": name, "ok": bool(ok), "required": required, "value": value, "hint": None if ok else hint}


def cmd_doctor(a, ap) -> int:
    import shutil
    import subprocess

    from .. import gpu, mineru
    from ..core.registry import tool_path

    work, h = make_work(a)
    home = work.lib.home
    checks = [_check("python", True, sys.version.split()[0], ""), _check("paperparse", True, __version__, "")]
    for tool, req, hint in (("pandoc", True, "winget install JohnMacFarlane.Pandoc (needed for arXiv HTML, LaTeX, docx, typ)"),
                            ("typst", False, "winget install Typst.Typst (only to compile paper.typ)"),
                            ("xelatex", False, "install MiKTeX (only to compile paper.tex)")):
        p = tool_path(tool)
        checks.append(_check(tool, p, p, hint, req))
    exe = mineru.default_exe()
    found = exe.exists() or bool(shutil.which(str(exe)))
    checks.append(_check("mineru", found, str(exe), "set PAPERPARSE_MINERU to mineru-kit.exe or install MinerU into "
                                                    ".envs/mineru (README). Needed for non-arXiv PDFs, images, Office"))
    smi = shutil.which("nvidia-smi")
    gpu_v, gpu_ok = None, False
    if smi:
        try:
            r = subprocess.run([smi, "--query-gpu=name,driver_version,memory.used,memory.total", "--format=csv,noheader"],
                               capture_output=True, text=True, timeout=10)
            gpu_v, gpu_ok = r.stdout.strip() or r.stderr.strip(), r.returncode == 0
        except (OSError, subprocess.SubprocessError) as e:
            gpu_v = str(e)
    checks.append(_check("gpu", gpu_ok, gpu_v, "NVIDIA driver/GPU not found: MinerU will be slow or fail; prefer "
                                               "arXiv ids", required=False))
    st = gpu.state(home)
    checks.append(_check("gpu_lock", True, ("locked by pid %s (%s)" % ((st.get("holder") or {}).get("pid"),
                                                                      (st.get("holder") or {}).get("what", "")))
                         if st["locked"] else "free", ""))
    if work.client:
        srv = f"running at {work.client.url} (pid {h.get('pid')}), jobs go to its queue"
    elif h:
        srv = f"running at http://127.0.0.1:8765/ but serves another library ({h.get('home')}); parse-cli runs in-process"
    else:
        srv = "not running; parse-cli runs jobs in-process (start the app: parse-cli serve)"
    checks.append(_check("server", True, srv, "", required=False))
    try:
        home.mkdir(parents=True, exist_ok=True)
        probe = home / ".write-test"
        probe.write_text("x")
        probe.unlink()
        writable = True
    except OSError:
        writable = False
    checks.append(_check("library", writable, f"{home} ({len(work.lib.docs())} documents)",
                         "make the folder writable or set PAPERPARSE_HOME / --home"))
    du = shutil.disk_usage(home)
    free_gb = du.free / 2**30
    checks.append(_check("disk", free_gb > 2, f"{free_gb:.1f} GB free", "free some disk space (MinerU and outputs "
                                                                         "need ~100 MB per paper)", required=False))
    ok = all(c["ok"] for c in checks if c["required"])
    if a.json:
        res = {"ok": ok, "mode": work.mode, "library": str(home), "checks": checks}
        if not ok:
            bad = [c for c in checks if c["required"] and not c["ok"]]
            res["error"] = {"code": "tool_missing", "message": "Missing: " + ", ".join(c["name"] for c in bad),
                            "hint": " | ".join(f"{c['name']}: {c['hint']}" for c in bad)}
        emit(res)
    else:
        for c in checks:
            mark = "ok  " if c["ok"] else ("FAIL" if c["required"] else "warn")
            out(f"{mark} {c['name']:10} {c['value']}")
            if c["hint"]:
                out(f"     hint: {c['hint']}")
        out("all required checks passed" if ok else "some required checks failed (exit 3)")
    return OK if ok else 3


def _job_line(j: dict) -> str:
    names = ", ".join(i.get("name") or i.get("value", "") for i in j.get("inputs") or [])
    p = j.get("progress") or {}
    extra = f" {p.get('label', '')} {p.get('percent', '')}%" if j["status"] == "running" else ""
    e = f"  [{j['error']['code']}] {j['error'].get('message', '')}" if j.get("error") else ""
    return f"{j['id']}  {j['status']:9} {j.get('created', '')[:19]}  {names[:70]}{extra}{e}"


def _job_view(j: dict, store=None) -> dict:
    from .backend import STAGE_EN

    p = j.get("progress") or {}
    v = {"id": j["id"], "status": j["status"], "created": j.get("created"), "started": j.get("started"),
         "finished": j.get("finished"), "inputs": j.get("inputs"), "options": j.get("options"),
         "progress": {**{k: p.get(k) for k in ("stage", "label", "message", "percent")},
                      "stage_en": STAGE_EN.get(p.get("stage"), p.get("stage")), "mineru": p.get("mineru")},
         "docs": ((j.get("result") or {}).get("docs")) or [], "error": error_dict(j.get("error"))}
    if store is not None and j["status"] == "queued":
        active = store.list_jobs(status="queued,running", limit=500)  # newest first
        mine = next((i for i, x in enumerate(active) if x["id"] == j["id"]), len(active))
        v["queue_position"] = 1 + sum(1 for i, x in enumerate(active) if x["status"] == "running" or
                                      (i > mine and x["status"] == "queued"))
    return v


def _wait_job(work, jid: str, timeout: float | None) -> dict:
    deadline = time.monotonic() + timeout if timeout else None
    if work.client:
        return work.follow(jid, deadline)
    while (job := work.lib.store.get_job(jid))["status"] not in ("done", "failed", "cancelled"):
        if deadline and time.monotonic() > deadline:
            raise CliError("timeout", f"Job {jid} is still {job['status']}", job=jid,
                           hint=f"It keeps running. Check again: parse-cli status {jid}")
        time.sleep(0.5)
    return job


def cmd_status(a, ap) -> int:
    from .. import gpu
    from .library import summary

    work, h = make_work(a)
    lib = work.lib
    t = a.target
    if not t:
        counts = lib.store.counts()
        running = lib.store.list_jobs(status="running", limit=5)
        st = gpu.state(lib.home)
        view = {"ok": True, "mode": work.mode, "server": work.client.url if work.client else None,
                "library": str(lib.home), "documents": len(lib.docs()), "jobs": counts,
                "running": [_job_view(j) for j in running], "gpu_lock": st}
        if a.json:
            emit(view)
            return OK
        out(f"mode:    {'server ' + work.client.url + ' (jobs go to the app queue)' if work.client else 'in-process (app not running)'}")
        out(f"library: {lib.home}  ({view['documents']} documents)")
        out("jobs:    " + ", ".join(f"{k} {v}" for k, v in counts.items()))
        for j in running:
            out("  " + _job_line(j))
        out("gpu:     " + (f"locked by pid {(st.get('holder') or {}).get('pid')} ({(st.get('holder') or {}).get('what', '')})"
                           if st["locked"] else "free"))
        return OK
    job = lib.store.get_job(t)
    if job:
        if a.wait and job["status"] not in ("done", "failed", "cancelled"):
            job = _wait_job(work, t, a.timeout)
        v = _job_view(job, lib.store)
        if a.json:
            emit({"ok": True, "job": v})
        else:
            out(_job_line(job))
            for d in v["docs"]:
                e = f"  [{d['error'].get('code')}] {d['error'].get('message')}" if d.get("error") else ""
                out(f"  {d.get('status'):7} {d.get('doc_id') or '-':12} {d.get('slug')}{e}")
                if d.get("doc_id"):
                    out(f"          read: parse-cli read {d['doc_id']}")
            if v["error"]:
                out(f"  hint: {v['error']['hint']}")
        return OK
    from .backend import active_job_for

    active = active_job_for(lib, t) if not lib.doc(t) else None
    try:
        rec = lib.resolve(t)
    except CliError as e:
        if e.code != "doc_not_found" or active is None:
            raise
        if not a.wait:  # being converted right now: report the job, not an error
            v = _job_view(active, lib.store)
            hint = (f"Wait for it: parse-cli status {active['id']} --wait (or parse-cli status \"{t}\" --wait). "
                    f"Repeating the read/convert command also waits for this job and then returns the result.")
            if a.json:
                emit({"ok": True, "converting": True, "input": t, "job": v, "hint": hint})
                return OK
            out(f"{t}: being converted now (not in the library yet)")
            out("  " + _job_line(active))
            if v.get("queue_position"):
                out(f"  queue position {v['queue_position']}")
            out(f"  hint: {hint}")
            return OK
        job = _wait_job(work, active["id"], a.timeout)
        if job["status"] != "done":
            raise CliError("conversion_failed", f"Job {job['id']} ended {job['status']}: "
                           f"{(job.get('error') or {}).get('message', '')}",
                           hint=f"See parse-cli status {job['id']}", job=job["id"]) from None
        rec = lib.resolve(t)
        active = None
    m = lib.meta(rec)
    tr = lib.trust(rec, m)
    v = {"ok": True, "doc": summary(rec), "trust": tr, "files": [f["path"] for f in lib.files(rec)]}
    if active is not None:
        v["converting"] = _job_view(active, lib.store)
    if a.json:
        emit(v)
        return OK
    d = v["doc"]
    out(f"{d['id']}  {d['title']}")
    out(f"  route {d['route']}  pages {d['pages'] or '-'}  tokens {_fmt_tokens(d['tokens'])}  input {d['input']}")
    out(f"  verdict: {tr['verdict']}" + ("  (nothing to check)" if tr["verdict"] == "ok" else
                                         "  because: " + "; ".join(tr["reasons"][:6])))
    for k in ("warnings", "fixes", "issues"):
        for x in tr[k][:20]:
            out(f"  {k[:-1]}: {x}")
    for w in tr["weak_pages"]:
        out(f"  weak page {w['page']}: recall {w['recall']} precision {w['precision']} -> check the original page")
    if tr["soft_pages"]:
        out("  soft pages (fine; text layer has extra figure/math text): " +
            ", ".join(str(w["page"]) for w in tr["soft_pages"]))
    for x in tr["notes"][:20]:
        out(f"  note (informational, not a problem): {x}")
    if not tr["checked_against_pdf"] and d["route"] in ("latex", "arxiv-html"):
        out("  not compared with a PDF text layer (no PDF)")
    if v.get("converting"):
        out(f"  being converted again: {_job_line(active)}")
    for k in ("arxiv_rejected", "latex_rejected"):
        if tr.get(k):
            out(f"  {k}: {'; '.join(map(str, tr[k]))}")
    if tr["original_pdf"]:
        out(f"  original: {tr['original_pdf']}")
    out(f"  details: {Path(rec['out_dir']) / 'meta.json'}")
    return OK


def cmd_jobs(a, ap) -> int:
    work, _ = make_work(a)
    jobs = work.lib.store.list_jobs(status=a.status, limit=a.limit)
    if a.json:
        emit({"ok": True, "mode": work.mode, "jobs": [_job_view(j) for j in jobs], "counts": work.lib.store.counts()})
        return OK
    if not jobs:
        out("no jobs")
    for j in jobs:
        out(_job_line(j))
    return OK


def cmd_cancel(a, ap) -> int:
    work, _ = make_work(a)
    job = work.lib.store.get_job(a.job)
    if job is None:
        raise CliError("job_not_found", f"No job {a.job}")
    if job["status"] in ("done", "failed", "cancelled"):
        raise CliError("job_finished", f"Job {a.job} already ended ({job['status']})")
    if work.client:
        job = work.client.call("POST", f"api/jobs/{a.job}/cancel")
    elif job["status"] == "queued" and work.lib.store.cancel_queued(a.job):
        job = work.lib.store.get_job(a.job)
    else:
        raise CliError("not_supported", f"Job {a.job} runs in another parse-cli process; stop that process (Ctrl+C)",
                       hint="Press Ctrl+C in the terminal that runs it, or run jobs through the app ('parse-cli serve').")
    if a.json:
        emit({"ok": True, "job": _job_view(job), "cancel_requested": job["status"] != "cancelled"})
    else:
        out(f"{a.job}: {'cancelled' if job['status'] == 'cancelled' else 'cancel requested (stops at the next step)'}")
    return OK


def _search(work, a) -> dict:
    from ..library import LibraryIndex
    from ..library.index import SearchError
    from urllib.parse import urlencode

    if not a.query.strip():
        raise CliError("no_query", "Empty query")
    if work.client:
        q = {"q": a.query, "limit": a.limit}
        if a.doc:
            q["doc"] = a.doc
        if a.type:
            q["type"] = a.type
        return work.client.call("GET", "api/search?" + urlencode(q))
    idx = LibraryIndex(work.lib.home / "library.sqlite")
    try:
        _sync_index(idx, work.lib)
        if a.doc and work.lib.doc(a.doc) is None:
            raise CliError("doc_not_found", f"No document {a.doc}")
        try:
            return idx.search(a.query, doc=a.doc, types=a.type, limit=a.limit)
        except SearchError as e:
            raise CliError("invalid_query", str(e)) from None
    finally:
        idx.close()


def _sync_index(idx, lib) -> None:
    """Index documents the index has not seen (in-process mode; the app keeps its own index current)."""
    from ..library.index import _signature

    recs = lib.store.list_documents(limit=100000)
    have = {r["id"]: r["signature"] for r in idx._q("SELECT id, signature FROM docs")}
    if set(have) != {r["id"] for r in recs} or any(have.get(r["id"]) != _signature(r) for r in recs):
        idx.sync(recs)


def cmd_search(a, ap) -> int:
    work, _ = make_work(a)
    res = _search(work, a)
    hits = [{k: h.get(k) for k in ("doc", "title", "page", "type", "heading", "block", "snippet", "score")}
            for h in res.get("hits", [])]
    for h in hits:
        h["read"] = f"parse-cli read {h['doc']}" + (f" --pages {h['page']}" if h.get("page") else
                                                    (f" --section \"{h['heading']}\"" if h.get("heading") else ""))
    if a.json:
        emit({"ok": True, "query": a.query, "total": res.get("total", 0), "hits": hits, "docs": res.get("docs", {})})
        return OK
    out(f"{res.get('total', 0)} hits for {a.query!r}" + (f" (showing {len(hits)})" if len(hits) < res.get("total", 0) else ""))
    for h in hits:
        where = f"p.{h['page']}" if h.get("page") else "-"
        out(f"{h['doc']}  {where:>5}  {(h.get('title') or '')[:60]}" + (f"  > {h['heading'][:50]}" if h.get("heading") else ""))
        out(f"    {h.get('snippet', '')[:220]}")
        out(f"    {h['read']}")
    return OK


def cmd_library(a, ap) -> int:
    from .library import summary

    work, _ = make_work(a)
    docs = work.lib.docs()
    if a.query:
        q = a.query.lower()
        docs = [d for d in docs if q in (d.get("title") or "").lower() or q in d["slug"].lower()]
    total = len(docs)
    docs = docs[: a.limit]
    rows = [summary(d) for d in docs]
    if a.json:
        emit({"ok": True, "library": str(work.lib.home), "total": total, "docs": rows})
        return OK
    out(f"{total} documents in {work.lib.home}" + (f" (showing {len(rows)})" if len(rows) < total else ""))
    for d in rows:
        out(f"{d['id']}  {(d['route'] or '-'):11} {str(d['pages'] or '-'):>4}p {d['tokens'].get('paper', 0):>7} tok  "
            f"{(d['created'] or '')[:10]}  {(d['title'] or d['slug'])[:70]}")
    return OK


TEXT_SUFFIXES = {".md", ".json", ".jsonl", ".tex", ".typ", ".bib", ".csv", ".html", ".txt", ".log"}


def cmd_get(a, ap) -> int:
    from .library import ALIASES, main_output

    work, _ = make_work(a)
    rec = work.lib.resolve(a.doc)
    d = Path(rec["out_dir"]).resolve()
    if not a.file:
        files = work.lib.files(rec, source=True)
        if a.json:
            emit({"ok": True, "doc": rec["id"], "dir": str(d), "files": files})
        else:
            out(f"{rec['id']}  {d}")
            for f in files:
                out(f"  {f['size']:>10}  {f['path']}")
        return OK
    name = a.file
    if name.lower() in ALIASES and not (d / name).exists():
        rel = (rec.get("outputs") or {}).get(main_output(ALIASES[name.lower()]))
        if not rel:
            raise CliError("format_not_ready", f"{rec['id']} has no {name} output yet",
                           hint=f"Make it: parse-cli convert {rec['id']} --to {name}")
        name = rel
    p = (d / name).resolve()
    if not p.is_relative_to(d) or not p.is_file():
        raise CliError("file_not_found", f"No file {a.file} in {rec['id']}",
                       hint=f"List the files: parse-cli get {rec['id']}")
    binary = p.suffix.lower() not in TEXT_SUFFIXES
    if a.json:
        o = {"ok": True, "doc": rec["id"], "path": str(p), "size": p.stat().st_size}
        if not a.path and not binary:
            o["content"] = p.read_text(encoding="utf-8", errors="replace")
        emit(o)
    elif a.path or binary:
        if binary and not a.path:
            err("parse-cli: binary file; printing its path")
        out(str(p))
    else:
        sys.stdout.write(p.read_text(encoding="utf-8", errors="replace"))
    return OK


def cmd_version(a, ap) -> int:
    if getattr(a, "json", False):
        emit({"ok": True, "name": PROG, "version": __version__, "contract_version": CONTRACT_VERSION})
    else:
        out(f"parse-cli {__version__} (paperparse, contract {CONTRACT_VERSION})")
    return OK


HANDLERS = {"help": cmd_help, "guide": cmd_guide, "read": cmd_read, "convert": cmd_convert, "formats": cmd_formats,
            "inputs": cmd_inputs, "doctor": cmd_doctor, "status": cmd_status, "jobs": cmd_jobs, "cancel": cmd_cancel,
            "search": cmd_search, "library": cmd_library, "get": cmd_get, "version": cmd_version}


# contract ---------------------------------------------------------------------------------

DOC = {"id": "str (d...)", "title": "str", "slug": "str", "route": "arxiv-html|latex|mineru|mineru-office",
       "pages": "int|null", "tokens": {"paper": "int", "references": "int"}, "dir": "absolute path",
       "input": "str", "arxiv_id": "str|null", "warnings": "int", "notes": "int", "fixes": "int", "created": "ISO time",
       "updated": "ISO time"}
ERROR = {"code": "str (see error_codes)", "message": "str", "hint": "str: the next step", "detail": "object?"}
OUTPUTS = {
    "read": {"ok": "true", "doc": DOC, "cached": "bool", "front_matter": "str", "text": "str (Markdown)",
             "selection": {"pages": "str|null", "section": "str|null", "with_refs": "bool", "first_line": "int",
                           "last_line": "int", "total_lines": "int", "tokens": "int"},
             "truncated": "bool", "next": "str|null (command that prints the rest)", "file": "path of paper.md",
             "toc (with --toc, instead of text)": [{"line": "int", "level": "int", "title": "str", "page": "int|null",
                                                     "tokens": "int"}]},
    "convert": {"ok": "bool (all inputs ok)", "mode": "server|local", "library": "path", "formats": ["str"],
                "results": [{"input": "str", "ok": "bool", "cached": "bool", "job": "str|null", "doc": DOC,
                             "files": {"<format>": "absolute path", "references": "path", "meta": "path"},
                             "copy": "path (with -o)", "error": ERROR}]},
    "formats": {"ok": "true", "formats": [{"format": "short name", "exporter": "str", "aliases": ["str"],
                                            "files": ["ext"], "when": "str", "available": "bool",
                                            "missing_tools": ["str"]}]},
    "inputs": {"ok": "true", "kinds": {"<kind>": "str"}, "extensions": ["str"], "importers": ["object"]},
    "doctor": {"ok": "bool (required checks)", "mode": "server|local", "library": "path",
               "checks": [{"name": "str", "ok": "bool", "required": "bool", "value": "str", "hint": "str|null"}]},
    "status": {"overview": {"ok": "true", "mode": "str", "server": "url|null", "library": "path", "documents": "int",
                            "jobs": {"<status>": "int"}, "running": ["job"], "gpu_lock": {"locked": "bool"}},
               "job": {"ok": "true", "job": {"id": "str", "status": "queued|running|done|failed|cancelled",
                                             "progress": "object", "docs": [{"doc_id": "str", "status": "str"}],
                                             "error": ERROR}},
               "doc": {"ok": "true", "doc": DOC, "trust": {"verdict": "ok|check (rules: parse-cli guide trust)",
                                                           "reasons": ["str: why check"], "warnings": ["str"],
                                                           "notes": ["str: informational, not problems"],
                                                           "fixes": ["str"], "issues": ["str"],
                                                           "weak_pages": [{"page": "int", "recall": "float",
                                                                           "precision": "float"}],
                                                           "soft_pages": ["same as weak_pages; no effect on verdict"],
                                                           "checked_against_pdf": "bool",
                                                           "original_pdf": "path|null"},
                       "files": ["relative path"], "converting": "job (only while it is converted again)"},
               "input being converted": {"ok": "true", "converting": "true", "input": "str", "job": "job",
                                         "hint": "str"}},
    "jobs": {"ok": "true", "jobs": ["job (as in status)"], "counts": {"<status>": "int"}},
    "cancel": {"ok": "true", "job": "job", "cancel_requested": "bool"},
    "search": {"ok": "true", "query": "str", "total": "int",
               "hits": [{"doc": "str", "title": "str", "page": "int|null", "type": "str", "heading": "str",
                         "snippet": "str", "score": "float", "read": "command"}]},
    "library": {"ok": "true", "library": "path", "total": "int", "docs": [DOC]},
    "get": {"ok": "true", "doc": "str", "path": "path", "size": "int", "content": "str (text files)",
            "files (without --file)": [{"path": "str", "size": "int", "abs": "path"}]},
    "help": {"ok": "true", "...": "this contract"},
    "guide": {"ok": "true", "topics": {"<topic>": "str"}},
    "version": {"ok": "true", "version": "str", "contract_version": "int"},
}
EXAMPLES = {
    "read": ["parse-cli read paper.pdf", "parse-cli read 1512.03385 --toc", "parse-cli read paper.pdf --section Method",
             "parse-cli read paper.pdf --pages 3-4", "parse-cli read d1a2b3c4d5 --max-tokens 6000 --from-line 1"],
    "convert": ["parse-cli convert paper.pdf", "parse-cli convert paper.pdf --to tex,bib -o out/",
                "parse-cli convert papers/ 2401.01234 --to chunks --json"],
    "status": ["parse-cli status", "parse-cli status paper.pdf", "parse-cli status j0123456789 --wait --timeout 600"],
    "search": ['parse-cli search "negative ion density"', "parse-cli search transformer --doc d1a2b3c4d5 --json"],
    "get": ["parse-cli get d1a2b3c4d5", "parse-cli get d1a2b3c4d5 --file tex --path"],
}


def _subparsers(ap) -> dict:
    for act in ap._actions:
        if isinstance(act, argparse._SubParsersAction):
            return dict(act.choices)
    return {}


def _args_of(p: argparse.ArgumentParser) -> list[dict]:
    res = []
    for act in p._actions:
        if isinstance(act, argparse._HelpAction) or act.dest == "help":
            continue
        a = {"name": act.dest, "flags": list(act.option_strings), "positional": not act.option_strings,
             "help": act.help, "required": bool(act.required) if act.option_strings else act.nargs not in ("?", "*")}
        if isinstance(act, (argparse._StoreTrueAction, argparse._StoreFalseAction)):
            a["type"] = "flag"
        elif act.type is not None:
            a["type"] = getattr(act.type, "__name__", str(act.type))
        else:
            a["type"] = "str"
        if act.nargs in ("+", "*"):
            a["multiple"] = True
        if act.choices:
            a["choices"] = list(act.choices)
        if act.default not in (None, False, argparse.SUPPRESS):
            a["default"] = act.default
        res.append(a)
    return res


def contract(ap) -> dict:
    from ..core.registry import exporter_info
    from .library import ALIASES, BASE, SHORT

    cmds = []
    for name, sp in _subparsers(ap).items():
        help_ = next((c.help for c in next(a for a in ap._actions if isinstance(a, argparse._SubParsersAction))
                     ._choices_actions if c.dest == name), "")
        cmds.append({"name": name, "summary": help_, "usage": sp.format_usage().strip().removeprefix("usage: "),
                     "args": [] if name in ("watch", "serve") else _args_of(sp),
                     "passthrough": name in ("watch", "serve"), "output": OUTPUTS.get(name),
                     "examples": EXAMPLES.get(name, [])})
    return {
        "ok": True, "name": PROG, "version": __version__, "contract_version": CONTRACT_VERSION,
        "summary": "Convert papers/documents (PDF, arXiv, DOCX/PPTX/XLSX, images, LaTeX) to Markdown and other "
                   "formats for AI agents; results are cached in a shared library.",
        "conventions": {
            "json": "Every command takes --json and then prints exactly one JSON object on stdout. Without --json the "
                    "output is plain text, also when stdout is not a TTY. Progress lines always go to stderr.",
            "errors": {"ok": False, "error": ERROR},
            "default_command": "parse-cli with no arguments prints the short help (exit 0).",
            "idempotent": "The same input (file sha256 / arXiv id) returns the cached document unless --force.",
            "safety": "parse-cli writes only into the library and into -o DIR/<slug>/ folders it created "
                      "(marked by a .paperparse file).",
            "modes": "If the app server answers at PAPERPARSE_URL (default http://127.0.0.1:8765/) and serves the same "
                     "library, jobs go to its queue; otherwise they run in-process under the same GPU lock.",
        },
        "library": str(_home()),
        "env": {"PAPERPARSE_HOME": "library folder", "PAPERPARSE_URL": "app server URL",
                "PAPERPARSE_MINERU": "mineru-kit executable", "PAPERPARSE_OFFLINE": "1 = no Crossref lookups by default",
                "PARSE_CLI_PROGRESS_SECONDS": "seconds between progress lines on stderr during long jobs "
                                              "(default 15, also when stderr is not a TTY; 0 = off)"},
        "commands": cmds,
        "formats": [{"format": SHORT.get(e["name"], e["name"]), "exporter": e["name"],
                     "aliases": sorted(k for k, v in ALIASES.items() if v == e["name"]), "files": e["extensions"],
                     "when": e["when"], "available": e["available"], "always_made": e["name"] in BASE}
                    for e in exporter_info()],
        "exit_codes": EXIT_CODES + [{"exit": 130, "name": "interrupted", "meaning": "Ctrl+C"}],
        "error_codes": error_codes(),
        "guide_topics": list(texts.GUIDE_ORDER),
    }


# main -------------------------------------------------------------------------------------

def _did_you_mean(word: str, cmds) -> str:
    from pathlib import Path as P

    from ..arxiv import parse_id

    if P(word).exists() or parse_id(word):
        return f"To print it as Markdown: parse-cli read \"{word}\"   (to make files: parse-cli convert \"{word}\")"
    import difflib

    near = difflib.get_close_matches(word, cmds, n=1)
    return (f"Did you mean 'parse-cli {near[0]}'? " if near else "") + "Commands: " + ", ".join(cmds)


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    argv = sys.argv[1:] if argv is None else list(argv)
    want_json = "--json" in argv
    ap = build_parser()
    cmds = list(_subparsers(ap))
    try:
        if not argv or argv[0] in ("-h", "--help"):
            out(texts.HELP)
            return OK
        if argv[0] == "--version":
            return cmd_version(argparse.Namespace(json=want_json), ap)
        if argv[0] == "watch":
            from ..watch import main as watch

            return watch(argv[1:])
        if argv[0] == "serve":
            from ..app.server import main as serve

            return serve([x for x in argv[1:] if x != "--json"])
        if not argv[0].startswith("-") and argv[0] not in cmds:
            raise CliError("unknown_command", f"Unknown command {argv[0]!r}", hint=_did_you_mean(argv[0], cmds))
        try:
            a = ap.parse_args(argv)
        except SystemExit as e:  # -h on a subcommand printed its help
            return int(e.code or 0)
        if getattr(a, "home", None):
            os.environ["PAPERPARSE_HOME"] = str(Path(a.home).expanduser().resolve())
        if a.command is None:
            out(texts.HELP)
            return OK
        return HANDLERS[a.command](a, ap)
    except CliError as e:
        return _report(e, want_json)
    except KeyboardInterrupt:
        return _report(CliError("cancelled", "Interrupted (Ctrl+C)", exit=130), want_json)
    except Exception as e:  # noqa: BLE001
        from ..errors import PaperparseError

        if isinstance(e, PaperparseError):
            return _report(CliError.from_error(e), want_json)
        return _report(CliError("internal_error", f"{type(e).__name__}: {e}", exit=INTERNAL,
                                traceback=traceback.format_exc(limit=12)), want_json)


def _report(e: CliError, want_json: bool) -> int:
    if want_json:
        emit({"ok": False, "error": e.to_dict()})
    else:
        err(f"parse-cli: error [{e.code}]: {e.message}")
        err(f"  hint: {e.hint}")
        if e.code == "internal_error" and e.detail.get("traceback"):
            err(e.detail["traceback"])
    return e.exit
