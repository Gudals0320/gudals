"""작업·문서·설정을 SQLite(<home>/paperparse.sqlite)에 둔다. 다시 켜도 남는다.

작업(job): id, status(queued|running|done|failed|cancelled), inputs, options(JSON), created/started/finished(ISO UTC),
           error {code, message}, result(JSON: docs 목록), progress(JSON: 마지막 진행 상태), rerun_of, replace_doc.
문서(document): id, slug, title, route, pages, tokens, out_dir, source_input, created, … (변환에 성공한 논문 하나)
설정(settings): key → JSON 값.
문서 열쇠(doc_keys): 입력 열쇠(sha256:<hex> 원문 파일, arxiv:<id>, tree:<hex> LaTeX 폴더, doc:<id> 훑었다는 표시) → 문서.
  parse-cli가 같은 입력을 다시 바꾸지 않고 서재에서 찾는 데 쓴다.

프로세스가 죽을 때 running이던 작업은 다음에 열 때 failed(code "interrupted")가 된다(다시 실행할 수 있다).
"""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATUSES = ("queued", "running", "done", "failed", "cancelled")
FINAL = frozenset({"done", "failed", "cancelled"})

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, status TEXT NOT NULL, inputs TEXT NOT NULL, options TEXT NOT NULL,
  created TEXT NOT NULL, started TEXT, finished TEXT, error_code TEXT, error_message TEXT,
  result TEXT, progress TEXT, rerun_of TEXT, replace_doc TEXT, seq INTEGER
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, seq);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, slug TEXT NOT NULL, title TEXT, route TEXT, pages INTEGER, tokens TEXT,
  out_dir TEXT NOT NULL, source_input TEXT, created TEXT NOT NULL, updated TEXT, job_id TEXT,
  source TEXT, outputs TEXT, counts TEXT, options TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS doc_keys (key TEXT NOT NULL, doc TEXT NOT NULL, PRIMARY KEY (key, doc));
CREATE INDEX IF NOT EXISTS doc_keys_doc ON doc_keys(doc);
"""

_JOB_JSON = ("inputs", "options", "result", "progress")
_DOC_JSON = ("tokens", "source", "outputs", "counts", "options")


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


def new_id(prefix: str) -> str:
    return prefix + secrets.token_hex(5)


def open_wal(db: sqlite3.Connection, schema: str, tries: int = 100) -> None:
    """WAL로 바꾸고 표를 만든다. 새 파일을 두 프로세스가 동시에 열면 journal_mode 전환이 busy 대기 없이 'database is locked'를
    내므로 잠깐씩 다시 해 본다(parse-cli 여럿, 서버와 CLI)."""
    import time

    for i in range(tries):
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(schema)
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or i == tries - 1:
                raise
            time.sleep(0.05)


def _dumps(v: Any) -> str | None:
    return None if v is None else json.dumps(v, ensure_ascii=False)


def _loads(v: str | None) -> Any:
    return None if v is None else json.loads(v)


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        with self._lock:
            open_wal(self.db, SCHEMA)

    def close(self) -> None:
        with self._lock:
            self.db.close()

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.db.execute(sql, args).fetchall()

    # 작업 ------------------------------------------------------------------
    @staticmethod
    def _job(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in _JOB_JSON:
            d[k] = _loads(d[k])
        code, msg = d.pop("error_code"), d.pop("error_message")
        d["error"] = {"code": code, "message": msg} if code else None
        d.pop("seq", None)
        return d

    def create_job(self, inputs: list[dict], options: dict, *, rerun_of: str | None = None,
                   replace_doc: str | None = None) -> dict:
        jid = new_id("j")
        with self._lock:
            seq = (self.db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM jobs").fetchone()[0])
            self.db.execute(
                "INSERT INTO jobs (id, status, inputs, options, created, rerun_of, replace_doc, seq, progress) "
                "VALUES (?, 'queued', ?, ?, ?, ?, ?, ?, ?)",
                (jid, _dumps(inputs), _dumps(options), now(), rerun_of, replace_doc, seq,
                 _dumps({"stage": "queued", "message": "", "percent": 0, "docs": []})))
        return self.get_job(jid)

    def get_job(self, jid: str) -> dict | None:
        rows = self._q("SELECT * FROM jobs WHERE id = ?", (jid,))
        return self._job(rows[0] if rows else None)

    def list_jobs(self, *, status: str | None = None, limit: int = 200) -> list[dict]:
        if status:
            sts = [s for s in status.split(",") if s]
            rows = self._q(f"SELECT * FROM jobs WHERE status IN ({','.join('?' * len(sts))}) ORDER BY seq DESC LIMIT ?",
                           (*sts, limit))
        else:
            rows = self._q("SELECT * FROM jobs ORDER BY seq DESC LIMIT ?", (limit,))
        return [self._job(r) for r in rows]

    def claim_next(self) -> dict | None:
        """가장 먼저 들어온 queued 작업을 running으로 바꿔 돌려준다."""
        with self._lock:
            row = self.db.execute("SELECT id FROM jobs WHERE status = 'queued' ORDER BY seq LIMIT 1").fetchone()
            if row is None:
                return None
            self.db.execute("UPDATE jobs SET status = 'running', started = ? WHERE id = ? AND status = 'queued'",
                            (now(), row["id"]))
            return self.get_job(row["id"])

    def claim(self, jid: str) -> dict | None:
        """이 queued 작업을 running으로 바꿔 돌려준다(다른 프로세스가 먼저 가져갔으면 None)."""
        with self._lock:
            cur = self.db.execute("UPDATE jobs SET status = 'running', started = ? WHERE id = ? AND status = 'queued'",
                                  (now(), jid))
            if cur.rowcount != 1:
                return None
        return self.get_job(jid)

    def set_progress(self, jid: str, progress: dict) -> None:
        self._q("UPDATE jobs SET progress = ? WHERE id = ?", (_dumps(progress), jid))

    def finish_job(self, jid: str, status: str, *, result: dict | None = None, error: dict | None = None,
                   progress: dict | None = None) -> dict:
        assert status in FINAL, status
        err = error or {}
        with self._lock:
            self.db.execute(
                "UPDATE jobs SET status = ?, finished = ?, result = COALESCE(?, result), error_code = ?, "
                "error_message = ?, progress = COALESCE(?, progress) WHERE id = ?",
                (status, now(), _dumps(result), err.get("code"), err.get("message"), _dumps(progress), jid))
        return self.get_job(jid)

    def cancel_queued(self, jid: str) -> bool:
        with self._lock:
            cur = self.db.execute(
                "UPDATE jobs SET status = 'cancelled', finished = ?, error_code = 'cancelled', "
                "error_message = '사용자가 취소했다' WHERE id = ? AND status = 'queued'", (now(), jid))
            return cur.rowcount == 1

    def recover(self) -> list[str]:
        """running으로 남은 작업(프로세스가 죽었다)을 failed/interrupted로 바꾼다."""
        with self._lock:
            ids = [r["id"] for r in self.db.execute("SELECT id FROM jobs WHERE status = 'running'")]
            self.db.execute(
                "UPDATE jobs SET status = 'failed', finished = ?, error_code = 'interrupted', "
                "error_message = '앱이 꺼져 작업이 중단됐다. 다시 실행할 수 있다.' WHERE status = 'running'", (now(),))
        return ids

    def counts(self) -> dict:
        rows = self._q("SELECT status, COUNT(*) AS n FROM jobs GROUP BY status")
        return {s: 0 for s in STATUSES} | {r["status"]: r["n"] for r in rows}

    def delete_job(self, jid: str) -> bool:
        with self._lock:
            return self.db.execute("DELETE FROM jobs WHERE id = ?", (jid,)).rowcount == 1

    # 문서 ------------------------------------------------------------------
    @staticmethod
    def _doc(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in _DOC_JSON:
            d[k] = _loads(d[k])
        return d

    def put_document(self, doc: dict) -> dict:
        """문서를 넣거나(같은 id면) 바꾼다. created는 처음 값을 지킨다."""
        d = dict(doc)
        d.setdefault("created", now())
        d["updated"] = now()
        cols = ("id", "slug", "title", "route", "pages", "tokens", "out_dir", "source_input", "created", "updated",
                "job_id", "source", "outputs", "counts", "options")
        vals = tuple(_dumps(d.get(c)) if c in _DOC_JSON else d.get(c) for c in cols)
        with self._lock:
            old = self.db.execute("SELECT created FROM documents WHERE id = ?", (d["id"],)).fetchone()
            if old:
                vals = tuple(old["created"] if c == "created" else v for c, v in zip(cols, vals))
            self.db.execute(f"INSERT OR REPLACE INTO documents ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                            vals)
        return self.get_document(d["id"])

    def get_document(self, did: str) -> dict | None:
        rows = self._q("SELECT * FROM documents WHERE id = ?", (did,))
        return self._doc(rows[0] if rows else None)

    def list_documents(self, *, limit: int = 1000) -> list[dict]:
        return [self._doc(r) for r in self._q("SELECT * FROM documents ORDER BY created DESC LIMIT ?", (limit,))]

    def delete_document(self, did: str) -> bool:
        with self._lock:
            self.db.execute("DELETE FROM doc_keys WHERE doc = ?", (did,))
            return self.db.execute("DELETE FROM documents WHERE id = ?", (did,)).rowcount == 1

    # 문서 열쇠(같은 입력 찾기) -------------------------------------------------
    def add_doc_keys(self, did: str, keys: list[str]) -> None:
        with self._lock:
            self.db.executemany("INSERT OR IGNORE INTO doc_keys (key, doc) VALUES (?, ?)",
                                [(k, did) for k in keys if k])

    def docs_for_key(self, key: str, *, prefix: bool = False) -> list[str]:
        if prefix:
            esc = key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = self._q("SELECT DISTINCT doc FROM doc_keys WHERE key LIKE ? ESCAPE '\\'", (esc + "%",))
        else:
            rows = self._q("SELECT doc FROM doc_keys WHERE key = ?", (key,))
        return [r["doc"] for r in rows]

    def keyed_docs(self) -> set[str]:
        return {r["doc"] for r in self._q("SELECT DISTINCT doc FROM doc_keys WHERE key LIKE 'doc:%'")}

    # 설정 ------------------------------------------------------------------
    def settings(self) -> dict:
        return {r["key"]: _loads(r["value"]) for r in self._q("SELECT key, value FROM settings")}

    def set_settings(self, values: dict) -> dict:
        with self._lock:
            for k, v in values.items():
                if v is None:
                    self.db.execute("DELETE FROM settings WHERE key = ?", (k,))
                else:
                    self.db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, _dumps(v)))
        return self.settings()
