# parse-cli for AI agents

Paste this into the CLAUDE.md / AGENTS.md of any project whose agents read papers:

```markdown
To read papers or documents (PDF, arXiv id/URL, DOCX/PPTX/XLSX, images, LaTeX), use `parse-cli`.
Run `parse-cli help` first (`parse-cli guide` for choosing formats and checking trust).
`parse-cli read <file|arXiv id>` prints the paper as Markdown; results are cached, so repeat calls are instant.
```

## The usual moves

| Goal | Command |
|---|---|
| Read a paper | `parse-cli read paper.pdf` (Markdown on stdout, progress on stderr) |
| arXiv paper | `parse-cli read 1512.03385` (exact LaTeX math, no GPU; better than the PDF) |
| Save tokens | `parse-cli read X --toc`, then `--section "Method"` or `--pages 3-4` |
| Bounded read | `parse-cli read X --max-tokens 8000` (last line says how to continue) |
| References | `parse-cli read X --with-refs` (not in paper.md by default) |
| Files | `parse-cli convert X --to tex,bib -o out/` (md tex typ html docx chunks bib assets json all) |
| Can I trust it? | `parse-cli status X` (verdict, warnings, fixes, weak pages, original PDF) |
| Find across papers | `parse-cli search "query"` |

- Every command takes `--json`; errors are `{"ok": false, "error": {"code", "message", "hint"}}` and the hint is the next step.
- Exit codes: 0 ok, 1 some documents failed, 2 usage/input error, 3 missing tool (`parse-cli doctor`),
  4 timed out waiting for GPU/server (the work is not lost), 5 internal error.
- PDFs that are not on arXiv go through MinerU on the local GPU (one job at a time, ~1-3 s/page). If the paperparse app is
  running, jobs go to its queue and results show up in its library; otherwise parse-cli runs them itself. Same library.
- `parse-cli help --json` is the full contract (commands, options, defaults, output fields, exit and error codes).

## Install (Windows, this machine)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_cli.ps1             # writes %USERPROFILE%\.local\bin\parse-cli.cmd
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\install_cli.ps1 -Uninstall  # removes it (only if the script wrote it)
```

The shim runs `.envs\base\Scripts\python.exe -X utf8 -m paperparse.agentcli`. `-BinDir` and `-Python` pick other places;
an existing `parse-cli.cmd` the script did not write is never replaced (unless `-Force`).
- Long PDF conversions print the expected time first and a progress line on stderr every 15 s. Page anchors are PDF page indexes; `<!-- p.N printed=M -->` gives the journal's printed page M to cite.
- `parse-cli status X` gives verdict ok/check with reasons; notes are informational; it also works while X is still converting.
