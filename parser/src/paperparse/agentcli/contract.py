"""parse-cli contract: exit codes, error codes and their hints, CliError.

Every error parse-cli reports has a stable machine code, a message and a hint (a concrete next step).
JSON form: {"ok": false, "error": {"code", "message", "hint", "detail"?}}.
"""
from __future__ import annotations

from typing import Any

OK, FAILED, USAGE, ENVIRONMENT, TIMEOUT, INTERNAL = 0, 1, 2, 3, 4, 5

EXIT_CODES = [
    {"exit": OK, "name": "ok", "meaning": "Everything asked for succeeded."},
    {"exit": FAILED, "name": "some_failed",
     "meaning": "At least one document failed to convert (see results[].error); the others are fine."},
    {"exit": USAGE, "name": "usage",
     "meaning": "Bad command, option or input: missing path, unsupported file, unknown doc/job id, no such section."},
    {"exit": ENVIRONMENT, "name": "environment",
     "meaning": "A required tool is missing or broken (MinerU, pandoc, ...). Run 'parse-cli doctor'."},
    {"exit": TIMEOUT, "name": "timeout",
     "meaning": "Timed out waiting for the GPU or the server. The work may still finish; repeat the command later."},
    {"exit": INTERNAL, "name": "internal", "meaning": "Unexpected internal error (a bug). The message has details."},
]

# code -> (exit code, hint). Engine codes come from paperparse.errors; the rest are parse-cli's own.
ERRORS: dict[str, tuple[int, str]] = {
    # engine (paperparse.errors)
    "input_not_found": (USAGE, "Check the path; use an absolute path and quote it if it has spaces. "
                               "'parse-cli inputs' lists what is accepted."),
    "unsupported_input": (USAGE, "Run 'parse-cli inputs' for accepted inputs (PDF, DOCX/PPTX/XLSX, images, LaTeX, "
                                 "arXiv id or URL, MinerU zip)."),
    "invalid_option": (USAGE, "Run 'parse-cli help <command>' for valid options."),
    "unknown_component": (USAGE, "Run 'parse-cli formats' for format names (md, tex, typ, html, docx, chunks, bib, "
                                 "assets, json, all)."),
    "mineru_failed": (FAILED, "Run 'parse-cli doctor'. If the paper is on arXiv, pass its arXiv id instead "
                              "(no GPU needed). The MinerU log path is in error.detail.log."),
    "mineru_output_invalid": (FAILED, "The MinerU result zip is broken. Re-run with --force to convert the original "
                                      "again."),
    "arxiv_unavailable": (FAILED, "Check the arXiv id and the network. For a local PDF use '--source pdf' (MinerU)."),
    "arxiv_conversion_failed": (FAILED, "Retry with '--source pdf' (MinerU on the PDF) or '--source latex'."),
    "latex_conversion_failed": (FAILED, "Retry with '--source pdf' (MinerU on the PDF). For local LaTeX, check that "
                                        "the main .tex compiles."),
    "pandoc_missing": (ENVIRONMENT, "Install pandoc (winget install JohnMacFarlane.Pandoc), open a new shell, then "
                                    "run 'parse-cli doctor'."),
    "schema_unsupported": (FAILED, "The stored document.json is from another version. Re-run with --force."),
    "internal_error": (INTERNAL, "Unexpected error. Retry once; if it repeats, report the message and "
                                 "error.detail.traceback."),
    "error": (INTERNAL, "Unexpected error. Retry once; if it repeats, report the message."),
    # parse-cli / jobs
    "usage_error": (USAGE, "Run 'parse-cli help' (or 'parse-cli help --json' for the full contract)."),
    "unknown_command": (USAGE, "Run 'parse-cli help' for the command list."),
    "doc_not_found": (USAGE, "Run 'parse-cli library list' for doc ids, or 'parse-cli convert <input>' to add it."),
    "job_not_found": (USAGE, "Run 'parse-cli jobs' for recent job ids."),
    "file_not_found": (USAGE, "Run 'parse-cli get <doc>' to list the files of that document."),
    "format_not_ready": (USAGE, "Convert with that format first: 'parse-cli convert <doc> --to <format>'."),
    "no_page_anchors": (USAGE, "This document has no page markers (arXiv HTML has no pages). Use --section NAME or "
                               "--toc instead of --pages."),
    "pages_out_of_range": (USAGE, "Use a page range inside the document; 'parse-cli read <doc> --toc' shows pages."),
    "section_not_found": (USAGE, "Run 'parse-cli read <doc> --toc' to see the section headings, then pass one of "
                                 "them to --section."),
    "output_conflict": (USAGE, "Pick another -o directory; parse-cli only writes into folders it created "
                               "(marked with a .paperparse file)."),
    "no_query": (USAGE, "Give a search query, e.g. parse-cli search \"contrastive loss\"."),
    "invalid_query": (USAGE, "Simplify the query: plain words, \"exact phrase\", OR, prefix*."),
    "tool_missing": (ENVIRONMENT, "Install the missing tool named in the message, then run 'parse-cli doctor'. "
                                  "Or choose a format/route that does not need it ('parse-cli formats')."),
    "mineru_missing": (ENVIRONMENT, "MinerU (mineru-kit) is needed for this PDF/image/Office file. Set "
                                    "PAPERPARSE_MINERU to mineru-kit.exe or install it (see README). If the paper is "
                                    "on arXiv, pass its arXiv id instead."),
    "server_unavailable": (TIMEOUT, "Start the app ('parse-cli serve' or launch.vbs), or drop --server to run "
                                    "in-process."),
    "server_error": (INTERNAL, "The paperparse server answered with an error. Check 'parse-cli status' and retry; "
                               "or use --local to run in-process."),
    "timeout": (TIMEOUT, "The work continues in the background if a job id is given: check it with "
                         "'parse-cli status <job>'. Repeat the same command later; finished results come back "
                         "instantly from the library. Or raise --timeout."),
    "gpu_busy": (TIMEOUT, "Another program holds the GPU (see detail.holder). Wait and retry, raise --timeout, or "
                          "pass an arXiv id (no GPU needed)."),
    "cancelled": (FAILED, "The job was cancelled. Run the command again to restart it."),
    "interrupted": (FAILED, "The app stopped while the job ran. Run the same command again."),
    "partial": (FAILED, "Some documents failed; see results[].error for each."),
    "conversion_failed": (FAILED, "The job that was converting this input failed; 'parse-cli status <job>' shows why. "
                                  "Run the read/convert command again to retry."),
    "job_finished": (USAGE, "The job already ended; nothing to cancel."),
    "not_supported": (USAGE, "This action needs the running app server ('parse-cli serve')."),
}


def hint_for(code: str) -> str:
    return ERRORS.get(code, ERRORS["error"])[1]


def exit_for(code: str) -> int:
    return ERRORS.get(code, ERRORS["error"])[0]


class CliError(Exception):
    """An error parse-cli reports: stable code, message, concrete hint, exit code."""

    def __init__(self, code: str, message: str, *, hint: str | None = None, exit: int | None = None, **detail: Any):
        super().__init__(message)
        self.code, self.message = code, message
        self.hint = hint or hint_for(code)
        self.exit = exit if exit is not None else exit_for(code)
        self.detail = {k: v for k, v in detail.items() if v is not None}

    @classmethod
    def from_error(cls, e) -> "CliError":
        """From paperparse.errors.PaperparseError (or an error dict from a job/server)."""
        d = e.to_dict() if hasattr(e, "to_dict") else dict(e)
        return cls(d.get("code") or "error", d.get("message") or str(e), hint=d.get("hint"), **(d.get("detail") or {}))

    def to_dict(self) -> dict:
        out = {"code": self.code, "message": self.message, "hint": self.hint}
        if self.detail:
            out["detail"] = {k: (v if isinstance(v, (str, int, float, bool, list, dict, type(None))) else str(v))
                             for k, v in self.detail.items()}
        return out


def error_dict(err: dict | None) -> dict | None:
    """Give a stored error dict (from a job or DocResult) its hint."""
    if not err:
        return None
    out = dict(err)
    code = out.get("code") or "error"
    if code == "mineru_failed" and (out.get("detail") or {}).get("exe") and "찾을 수 없다" in (out.get("message") or ""):
        code = out["code"] = "mineru_missing"
    out.setdefault("hint", hint_for(code))
    return out


def error_codes() -> list[dict]:
    from ..errors import ERROR_CODES

    codes = sorted(set(ERRORS) | set(ERROR_CODES))
    return [{"code": c, "exit": exit_for(c), "hint": hint_for(c)} for c in codes]
