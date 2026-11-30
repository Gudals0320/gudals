"""parse-cli help and guide texts (English: the readers are AI agents)."""
from __future__ import annotations

HELP = """\
parse-cli - turn papers/documents into Markdown (and other formats) for AI agents.
Inputs: PDF, arXiv id/URL, DOCX/PPTX/XLSX, images, LaTeX source. Results are cached in a shared
library, so asking again is instant.

Most common (copy-paste):
  parse-cli read paper.pdf                     convert if needed, print Markdown on stdout
  parse-cli read 1512.03385 --toc              arXiv id; outline: headings, pages, tokens
  parse-cli read paper.pdf --section Method    one section   (or --pages 3-5)
  parse-cli read paper.pdf --max-tokens 8000   bounded; last line says how to continue
  parse-cli convert paper.pdf --to tex,bib -o out/
                                               files: md tex typ html docx chunks bib assets json all
  parse-cli status paper.pdf                   trust check: warnings, fixes, weak pages

Where outputs go: read -> stdout (progress on stderr). convert -> <library>/docs/<doc_id>/
  (paths printed), or copies in -o DIR/<slug>/. 'parse-cli doctor' shows the library path.
Time: cached ~1 s | arXiv id ~5 s (no GPU) | PDF via MinerU (local GPU, one job at a time)
  ~1-3 s/page incl. model start; parse-cli prints the expected time first and a progress line
  on stderr every 15 s (stage, pages done, queue/GPU wait). 'status <input>' from another shell
  shows a running conversion. Prefer the arXiv id for arXiv papers: exact LaTeX math, no GPU.
  'convert' also looks up reference DOIs on Crossref if the app setting is on (~1.5 s per
  reference; --no-crossref skips it). 'read' skips it by default.

More: guide [topic] | formats | inputs | doctor | status [job|doc] | jobs | search QUERY |
  library list | get DOC [--file NAME] | cancel JOB | watch | serve | version
  Every command takes --json (stable JSON on stdout). Without --json the output is plain text,
  also when piped. 'parse-cli help <command>' for its options.
Exit codes: 0 ok | 1 some documents failed | 2 usage/input error | 3 missing tool (run doctor)
  | 4 timed out waiting for GPU/server | 5 internal error. With --json, errors are
  {"ok": false, "error": {"code", "message", "hint"}}; the hint is the next step to take.

Next: parse-cli guide     which format/route to pick, reading cheaply, checking trust
      parse-cli help --json   full machine-readable contract
"""

GUIDE = {
    "formats": """\
FORMATS - which output for which goal (convert --to; md and json are always made)
  read, summarize, answer questions ... md      paper.md + references.md (default, cheapest for LLMs)
  edit or recompile the paper ......... tex     paper.tex + figures/ (XeLaTeX; Korean via kotex)
  Typst users ......................... typ     paper.typ
  view offline in a browser ........... html    paper.html with bundled KaTeX
  Word users, reviewers ............... docx    paper.docx (pandoc; Word equations)
  RAG, embeddings, indexing ........... chunks  chunks.jsonl: section/paragraph chunks with heading
                                                path, page, bbox, token count
  citations, reference managers ....... bib     references.bib + references.json
  figure and table data ............... assets  figures.json, tables/*.csv
  program access to structure ......... json    document.json: blocks (type, page, bbox, captions,
                                                table cells), references, warnings
  Adding a format to a converted document is cheap: it is rendered from document.json (no GPU).
  'parse-cli formats' shows which formats have their tools installed.
""",
    "sources": """\
SOURCES - which route (--source; the default auto is right almost always)
  auto   arXiv HTML -> arXiv LaTeX source -> MinerU on the PDF. A PDF is checked for an arXiv
         id (file name or the arXiv stamp on page 1); arXiv results are checked against the
         PDF text layer and rejected if they disagree.
  arxiv  arXiv HTML (LaTeXML) only: original LaTeX math and equation numbers; no page numbers.
  latex  arXiv e-print LaTeX via pandoc only: labels, figures, .bbl references.
  pdf    always MinerU on the PDF: page anchors <!-- p.N --> and coordinates. Local GPU.
  Rules of thumb:
  - arXiv paper? Pass the arXiv id or URL: parse-cli read 1512.03385 (fast, exact math, no GPU).
  - Need page numbers of the PDF for citing? Use the PDF with --source pdf.
  - Publisher PDFs (IEEE, Elsevier, IOP, ...) and scans go to MinerU automatically.
  - Many PDFs: pass them in one 'convert' call; MinerU loads its model once for the batch.
  - MinerU runs one job at a time (GPU lock shared with the app); others wait in line.
    --timeout S stops waiting with exit 4; the work is not lost when the app runs it.
  - --no-fix skips re-running bad pages (faster; problems are still reported as warnings).
  - Crossref DOI lookups (for references.bib) cost ~1.5 s per reference on first conversion.
    'read' skips them; 'convert' follows the app setting; --crossref / --no-crossref decide.
  - If the app is running ('parse-cli status' says server), jobs go to its queue and show in
    its window; otherwise they run inside parse-cli. Same library, same results.
""",
    "reading": """\
READING - spend few tokens
  1. parse-cli read X --toc                 headings with page and token size (small)
  2. parse-cli read X --section "Method"    or --pages 3-4: only what you need
  3. parse-cli read X --max-tokens 6000     everything in parts; when cut, the last line is
     <!-- parse-cli: truncated ... Continue: parse-cli read <doc> --from-line N --max-tokens 6000 -->
  - The front matter (title, source, pages, references, warnings) is printed first.
  - References are not in paper.md (one pointer line). Add --with-refs when you need them.
  - <!-- p.N --> marks where page N starts (PDF/MinerU routes). N is the PDF page index
    (1-based, counting publisher cover pages), the number a PDF viewer shows, and what
    --pages takes. When the page has a printed page number (journal pagination) the anchor
    is <!-- p.N printed=M -->: cite M as the paper's page ("p. M"); use N to open the PDF.
    The front matter line printed_pages: A-B gives the printed range. Pages without a
    printed number have plain <!-- p.N -->. arXiv HTML/LaTeX routes have no page anchors.
  - Math is LaTeX: $...$ inline, $$...$$ display with \\tag{n}. Tables: pipe tables, or HTML
    when cells are merged. Figures: image links (images/... in the doc folder).
  - Sizes: a 10-page paper is ~8-18k tokens of body; references ~1-2k.
  - X can be the file path, the arXiv id, or the doc id (d...) printed by earlier commands.
  - Files instead of stdout: parse-cli get <doc> --file paper.md --path
""",
    "trust": """\
TRUST - check a result before relying on it
  parse-cli status <doc|input>   route, verdict (+ reasons), warnings, notes, fixes, pages
  Verdict rules (the same for every route):
  - verdict check  <=> at least one warning, or a weak page. 'reasons' lists exactly why.
  - verdict ok     <=> no warning and no weak page. Use the text as is; do not re-download
    or re-convert to double-check an ok result.
  - warnings (count toward check): something may be missing or wrong in the text: a figure
    file not found, EPS figure or TikZ/PGF drawing not drawn, unresolved \ref targets, bibliography conversion
    failed, a table that could not be repaired, a scanned page left as is, a local LaTeX
    source that failed the PDF comparison gate.
  - notes (never count): routine and informational: LaTeX preamble/layout commands removed
    (usepackage, setlength, ...), no PDF to compare a LaTeX source with, the arXiv PDF copy
    for the page view could not be fetched, Crossref lookups stopped (affects only DOIs).
  - fixes (never count): problems found and already repaired (garbled table cells re-read
    in OCR mode, repeated hallucinated text collapsed). Glance at those pages only if
    exactness matters.
  - weak_pages (count): MinerU pages whose text agrees with the PDF text layer below 0.6
    (recall or precision; the engine's own re-check threshold): full-page plots, scans,
    a page the repair could not fix. Open the original page (original_pdf) before quoting.
  - soft_pages (never count): agreement 0.6-0.8, usually because the text layer also holds
    figure axis labels or spelled-out math that the Markdown keeps as images/LaTeX.
  - checked_against_pdf: false when there was no PDF to compare with (local LaTeX source);
    the arXiv HTML/LaTeX routes are compared with the arXiv PDF and rejected (falling back to
    the next route) when they disagree, so an arXiv result that exists has passed that gate.
  - Details: meta.json (page_scores, arxiv_vs_pdf, latex_vs_pdf, arxiv_rejected, ...).
  - Not detected: equation misreads by MinerU (about 1 in 20 hard equations). For exact math
    prefer the arXiv route; else check key equations against the PDF page.
  - Scanned PDFs: the text layer is itself OCR, so agreement is not ground truth.
""",
    "library": """\
LIBRARY - where results live
  - <library>/docs/<doc_id>/ is shared with the web app ('parse-cli doctor' shows the path):
    paper.md, references.md, images/, document.json, meta.json, the formats you asked for,
    source/original.<ext> and source/mineru.zip (lets formats be re-rendered without GPU).
  - The same input again returns the same doc (matched by file content sha256 or arXiv id).
    --force converts again and replaces it.
  - -o DIR copies results to DIR/<slug>/. parse-cli only writes into folders it created
    (marked with a .paperparse file); it never touches other files.
  - parse-cli library list | search "query" (full text over all docs, with pages) |
    get <doc> [--file NAME] | jobs | status <job> | cancel <job>
""",
    "limits": """\
LIMITS
  - arXiv ids are found only in the input, the file name, or the page-1 arXiv stamp. A publisher
    PDF of an arXiv paper goes to MinerU unless you pass the arXiv id.
  - arXiv HTML route: no page numbers; figures link to arxiv.org.
  - MinerU needs the local GPU, one job at a time; long PDFs take minutes.
  - Equation misreads are not detected. No AI/LLM post-processing is done.
  - Old binary .doc/.ppt/.xls are not accepted: save as DOCX/PPTX/XLSX first.
""",
}
GUIDE_ORDER = ("formats", "sources", "reading", "trust", "library", "limits", "errors")


def errors_topic() -> str:
    from .contract import EXIT_CODES, error_codes

    lines = ["ERRORS - exit codes and what to do"]
    for e in EXIT_CODES:
        lines.append(f"  {e['exit']}  {e['name']:12} {e['meaning']}")
    lines.append("  130 interrupted by Ctrl+C")
    lines.append("  Common error codes (every error also carries its own hint):")
    common = ("input_not_found", "unsupported_input", "doc_not_found", "section_not_found", "no_page_anchors",
              "mineru_missing", "pandoc_missing", "tool_missing", "mineru_failed", "arxiv_unavailable",
              "gpu_busy", "timeout")
    for c in error_codes():
        if c["code"] in common:
            lines.append(f"  {c['code']:22} exit {c['exit']}  {c['hint']}")
    lines.append("  Full list: parse-cli help --json (error_codes).")
    return "\n".join(lines) + "\n"


def guide(topic: str | None = None) -> str:
    if topic:
        return errors_topic() if topic == "errors" else GUIDE[topic]
    head = ("PARSE-CLI GUIDE  (topics: " + ", ".join(GUIDE_ORDER) + "; 'parse-cli guide <topic>' for one)\n\n")
    return head + "\n".join(errors_topic() if t == "errors" else GUIDE[t] for t in GUIDE_ORDER)
