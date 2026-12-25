from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Lock
from time import monotonic, sleep
from typing import Any

from app.services.rag.indexing import sanitize_ci_log

SENSITIVE_ROLES = {"security", "contract", "migration", "config"}


def classify_file_role(filename: str) -> str:
    """Use path conventions only. A test or documentation path takes precedence."""
    path = filename.replace("\\", "/")
    words = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", path)
    parts = set(re.split(r"[/_.-]+", re.sub(r"([a-z])([A-Z])", r"\1_\2", words).lower()))
    name = path.lower()
    if parts & {"test", "tests", "spec", "specs", "testing"}:
        return "test"
    if parts & {"docs", "doc"} or name.endswith((".md", ".mdx", ".rst")):
        return "doc"
    if parts & {"migration", "migrations"} or name.endswith(".sql"):
        return "migration"
    if parts & {"auth", "authentication", "authorization", "security", "rbac", "jwt", "permission", "permissions", "oauth"}:
        return "security"
    if parts & {"openapi", "dto", "controller", "controllers", "route", "routes", "router", "routers",
                "schema", "schemas", "contract", "contracts", "api", "proto"}:
        return "contract"
    if parts & {"config", "configuration", "settings", "workflows"} or name.endswith((".yml", ".yaml", ".toml", ".ini", ".properties")):
        return "config"
    return "code"


CI_ERROR_PATTERN = re.compile(
    r"(assertionerror|nullpointerexception|typeerror|valueerror|keyerror|runtimeerror|"
    r"oomkilled|permission denied|error ts\d+|"
    r"traceback|exception|fatal|failed|error:|npm err|compilation (?:failure|error)|"
    r"build failure|exit(?:ed with)? code [1-9]|exit status [1-9])",
    re.IGNORECASE,
)

HUNK_HEADER_PATTERN = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@(.*)$")


@dataclass
class DiffFileArtifact:
    filename: str
    status: str
    additions: int
    deletions: int
    raw_patch: str
    lines: list[str]
    sensitive: bool
    hunk_anchors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def file_role(self) -> str:
        return classify_file_role(self.filename)


@dataclass
class OffloadedEvidenceArtifact:
    artifact_id: str
    kind: str  # "pr_diff" | "ci_log" | "contract_diff"
    fingerprint: str
    total_chars: int
    total_lines: int
    index_summary: dict[str, Any]
    diff_files: dict[str, DiffFileArtifact] = field(default_factory=dict)
    raw_lines: list[str] = field(default_factory=list)
    error_anchors: list[dict[str, Any]] = field(default_factory=list)


class EvidenceOffloadStore:
    """Lossless artifact offloading store for raw PR diffs and CI logs.

    Raw evidence is NEVER summarized before verification. Instead, only compact
    structural indexes and line/offset anchors enter the prompt; agents read
    exact line ranges on demand so every finding remains line-verifiable.
    """

    def __init__(self, db_path: str | Path | None = None, ttl_seconds: int = 7 * 24 * 3600,
                 *, read_only: bool = False) -> None:
        self.read_only = read_only
        self.db_path = Path(db_path).resolve() if db_path is not None else None
        self.ttl_seconds = ttl_seconds
        self._artifacts: dict[str, tuple[float, OffloadedEvidenceArtifact]] = {}
        self._lock = Lock()
        if self.db_path is not None and not read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            if not self.db_path.exists():
                self.db_path.touch(mode=0o600, exist_ok=True)
            with closing(self._connect()) as db, db:
                # Simultaneous first opens can get SQLITE_BUSY on a journal-mode
                # change without invoking SQLite's busy timeout.
                deadline = monotonic() + 5.0
                while True:
                    try:
                        mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                        if mode != "wal":
                            raise RuntimeError("Evidence database requires WAL mode")
                        break
                    except sqlite3.OperationalError as exc:
                        if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY or monotonic() >= deadline:
                            raise
                        sleep(0.02)
                db.execute("""
                    CREATE TABLE IF NOT EXISTS evidence_artifacts (
                        artifact_id TEXT PRIMARY KEY, kind TEXT NOT NULL, fingerprint TEXT UNIQUE NOT NULL,
                        total_chars INTEGER NOT NULL, total_lines INTEGER NOT NULL, payload_json TEXT NOT NULL,
                        created_at REAL NOT NULL, expires_at REAL NOT NULL
                    )
                """)
                db.execute("CREATE INDEX IF NOT EXISTS evidence_expiry ON evidence_artifacts(expires_at)")

    def _connect(self) -> sqlite3.Connection:
        assert self.db_path is not None
        if self.read_only:
            return sqlite3.connect(self.db_path.as_uri() + "?mode=ro", uri=True, timeout=5.0)
        return sqlite3.connect(self.db_path, timeout=5.0)

    def _save(self, artifact: OffloadedEvidenceArtifact) -> None:
        now = time.time()
        expires = now + self.ttl_seconds
        if self.db_path is None:
            with self._lock:
                self._artifacts[artifact.artifact_id] = expires, artifact
            return
        payload = json.dumps(asdict(artifact), ensure_ascii=False, separators=(",", ":"))
        with closing(self._connect()) as db, db:
            db.execute("""
                INSERT INTO evidence_artifacts
                    (artifact_id, kind, fingerprint, total_chars, total_lines, payload_json, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET
                    payload_json=excluded.payload_json, expires_at=excluded.expires_at
            """, (artifact.artifact_id, artifact.kind, artifact.fingerprint, artifact.total_chars,
                  artifact.total_lines, payload, now, expires))

    def get_artifact(self, artifact_id: str) -> OffloadedEvidenceArtifact | None:
        if self.db_path is None:
            with self._lock:
                row = self._artifacts.get(artifact_id)
                return row[1] if row and row[0] > time.time() else None
        with closing(self._connect()) as db:
            stored = db.execute(
                "SELECT payload_json FROM evidence_artifacts WHERE artifact_id=? AND expires_at>?",
                (artifact_id, time.time()),
            ).fetchone()
        if stored is None:
            return None
        data = json.loads(stored[0])
        data["diff_files"] = {name: DiffFileArtifact(**item) for name, item in data["diff_files"].items()}
        return OffloadedEvidenceArtifact(**data)

    def exists(self, artifact_id: str) -> bool:
        if self.db_path is None:
            return self.get_artifact(artifact_id) is not None
        with closing(self._connect()) as db:
            return db.execute(
                "SELECT 1 FROM evidence_artifacts WHERE artifact_id=? AND expires_at>?",
                (artifact_id, time.time()),
            ).fetchone() is not None

    def prune_expired(self) -> int:
        now = time.time()
        if self.db_path is None:
            with self._lock:
                expired = [key for key, (expiry, _) in self._artifacts.items() if expiry <= now]
                for key in expired:
                    del self._artifacts[key]
                return len(expired)
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM evidence_artifacts WHERE expires_at<=?", (now,)).rowcount

    def offload_pr_diff(self, pr_payload: dict[str, Any]) -> OffloadedEvidenceArtifact:
        files = pr_payload.get("files") or []
        diff_files: dict[str, DiffFileArtifact] = {}
        file_index: list[dict[str, Any]] = []
        total_chars = 0
        total_lines = 0
        hasher = hashlib.sha256(b"pr_diff\0")

        for file_item in files:
            filename = str(file_item.get("filename") or "").strip()
            if not filename:
                continue
            status = str(file_item.get("status") or "modified")
            patch = str(file_item.get("patch") or "")
            lines = patch.splitlines()
            additions = int(file_item.get("additions") or sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++")))
            deletions = int(file_item.get("deletions") or sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---")))
            role = classify_file_role(filename)
            sensitive = role in SENSITIVE_ROLES
            anchors = self._extract_diff_anchors(filename, lines)

            total_chars += len(patch)
            total_lines += len(lines)
            hasher.update(json.dumps([filename, status, patch], ensure_ascii=False).encode("utf-8"))

            diff_files[filename] = DiffFileArtifact(
                filename=filename,
                status=status,
                additions=additions,
                deletions=deletions,
                raw_patch=patch,
                lines=lines,
                sensitive=sensitive,
                hunk_anchors=anchors,
            )
            # Sample by position, including both ends, independent of content.
            indexed_hunks = anchors if len(anchors) <= 24 else [
                anchors[i * (len(anchors) - 1) // 23] for i in range(24)
            ]

            file_index.append(
                {
                    "filename": filename,
                    "status": status,
                    "additions": additions,
                    "deletions": deletions,
                    "patch_lines": len(lines),
                    "sensitive": sensitive,
                    "file_role": role,
                    "hunk_count": len(anchors),
                    "hunks": [
                        {
                            **a,
                            "hint_lines": a["risk_lines"],
                        }
                        for a in indexed_hunks
                    ],
                    "risk_anchors": [a for a in anchors if a.get("has_risk_signal")][:16],
                }
            )

        fingerprint = hasher.hexdigest()
        artifact_id = f"diff_{fingerprint[:16]}"
        index_summary = {
            "artifact_id": artifact_id,
            "kind": "pr_diff",
            "indexing_strategy": "structural_hunk_v2",
            "pr_number": pr_payload.get("number"),
            "title": str(pr_payload.get("title") or ""),
            "total_files": len(file_index),
            "total_lines": total_lines,
            "total_chars": total_chars,
            "sensitive_files": [f["filename"] for f in file_index if f["sensitive"]],
            "files": file_index,
            "read_instruction": "Call read_diff_lines(artifact_id, filename, start_line, line_count) to inspect exact raw diff lines before raising blocking findings.",
        }
        artifact = OffloadedEvidenceArtifact(
            artifact_id=artifact_id,
            kind="pr_diff",
            fingerprint=fingerprint,
            total_chars=total_chars,
            total_lines=total_lines,
            index_summary=index_summary,
            diff_files=diff_files,
        )
        self._save(artifact)
        return artifact

    def offload_ci_log(self, workflow_run: dict[str, Any]) -> OffloadedEvidenceArtifact:
        raw_text = sanitize_ci_log(str(workflow_run.get("logs_text") or ""))
        lines = raw_text.splitlines()
        error_anchors: list[dict[str, Any]] = []
        for idx, line in enumerate(lines, start=1):
            if CI_ERROR_PATTERN.search(line):
                error_anchors.append(
                    {
                        "line": idx,
                        "preview": line.strip()[:160],
                    }
                )
        fingerprint = hashlib.sha256(b"ci_log\0" + raw_text.encode("utf-8")).hexdigest()
        artifact_id = f"ci_{fingerprint[:16]}"
        failed_jobs = [
            str(job.get("name") or "")
            for job in workflow_run.get("jobs") or []
            if isinstance(job, dict) and job.get("conclusion") == "failure"
        ]
        indexed_error_anchors = (
            error_anchors
            if len(error_anchors) <= 12
            else list({a["line"]: a for a in [*error_anchors[:6], *error_anchors[-6:]]}.values())
        )
        tail_window = None
        if lines or workflow_run.get("conclusion") == "failure":
            start = max(1, len(lines) - 39)
            tail_window = {
                "anchor": f"ci_log:{start}-{len(lines)}" if lines else None,
                "start_line": start, "end_line": len(lines),
                "center_line": max(1, len(lines)), "before": 39, "after": 0,
            }
        index_summary = {
            "artifact_id": artifact_id,
            "kind": "ci_log",
            "tail_window": tail_window,
            "run_name": str(workflow_run.get("name") or ""),
            "conclusion": str(workflow_run.get("conclusion") or ""),
            "failed_jobs": failed_jobs,
            "total_lines": len(lines),
            "total_chars": len(raw_text),
            "first_error_line": error_anchors[0]["line"] if error_anchors else None,
            "last_error_line": error_anchors[-1]["line"] if error_anchors else None,
            "error_anchor_count": len(error_anchors),
            "error_anchors": indexed_error_anchors,
            "read_instruction": "Call read_log_window(artifact_id, center_line, before, after) or read_log_range(artifact_id, start_line, line_count) to inspect exact CI log lines.",
        }
        artifact = OffloadedEvidenceArtifact(
            artifact_id=artifact_id,
            kind="ci_log",
            fingerprint=fingerprint,
            total_chars=len(raw_text),
            total_lines=len(lines),
            index_summary=index_summary,
            raw_lines=lines,
            error_anchors=error_anchors,
        )
        self._save(artifact)
        return artifact

    def get(self, artifact_id: str) -> OffloadedEvidenceArtifact | None:
        return self.get_artifact(artifact_id)

    def read_diff_lines(
        self,
        artifact_id: str,
        filename: str,
        *,
        start_line: int = 1,
        line_count: int = 80,
    ) -> dict[str, Any]:
        artifact = self.get_artifact(artifact_id)
        if artifact is None or artifact.kind != "pr_diff":
            raise KeyError(f"Unknown pr_diff artifact: {artifact_id}")
        file_art = artifact.diff_files.get(filename)
        if file_art is None:
            raise KeyError(f"File '{filename}' not found in artifact {artifact_id}")
        start = max(1, start_line)
        count = max(1, min(line_count, 200))
        sliced = file_art.lines[start - 1 : start - 1 + count]
        end = start + len(sliced) - 1 if sliced else start
        numbered = [f"{line_no:>4d} | {text}" for line_no, text in enumerate(sliced, start=start)]
        return {
            "artifact_id": artifact_id,
            "filename": filename,
            "start_line": start,
            "end_line": end,
            "total_lines": len(file_art.lines),
            "has_more": end < len(file_art.lines),
            "next_start_line": end + 1 if end < len(file_art.lines) else None,
            "anchor": f"{filename}:{start}-{end}",
            "content": "\n".join(numbered),
        }

    def read_log_window(
        self,
        artifact_id: str,
        center_line: int,
        *,
        before: int = 12,
        after: int = 24,
    ) -> dict[str, Any]:
        artifact = self.get_artifact(artifact_id)
        if artifact is None or artifact.kind != "ci_log":
            raise KeyError(f"Unknown ci_log artifact: {artifact_id}")
        total = len(artifact.raw_lines)
        start = max(1, center_line - max(0, before))
        end = min(total, center_line + max(0, after))
        sliced = artifact.raw_lines[start - 1 : end]
        numbered = [f"{line_no:>5d} | {text}" for line_no, text in enumerate(sliced, start=start)]
        return {
            "artifact_id": artifact_id,
            "center_line": center_line,
            "start_line": start,
            "end_line": end,
            "total_lines": total,
            "has_more": end < total,
            "anchor": f"ci_log:{start}-{end}",
            "content": "\n".join(numbered),
        }

    def read_log_range(
        self,
        artifact_id: str,
        *,
        start_line: int = 1,
        line_count: int = 80,
    ) -> dict[str, Any]:
        artifact = self.get_artifact(artifact_id)
        if artifact is None or artifact.kind != "ci_log":
            raise KeyError(f"Unknown ci_log artifact: {artifact_id}")
        total = len(artifact.raw_lines)
        start = max(1, start_line)
        count = max(1, min(line_count, 200))
        sliced = artifact.raw_lines[start - 1 : start - 1 + count]
        end = start + len(sliced) - 1 if sliced else start
        numbered = [f"{line_no:>5d} | {text}" for line_no, text in enumerate(sliced, start=start)]
        return {
            "artifact_id": artifact_id,
            "start_line": start,
            "end_line": end,
            "total_lines": total,
            "has_more": end < total,
            "next_start_line": end + 1 if end < total else None,
            "anchor": f"ci_log:{start}-{end}",
            "content": "\n".join(numbered),
        }

    @staticmethod
    def _extract_diff_anchors(filename: str, lines: list[str]) -> list[dict[str, Any]]:
        """Index patch-relative line numbers, never matching changed source text."""
        role = classify_file_role(filename)
        anchors: list[dict[str, Any]] = []
        start, header, symbol = 1, "file-start", ""
        added: list[int] = []
        deleted: list[int] = []

        def flush(end: int) -> None:
            if end < start or (header == "file-start" and not (added or deleted) and end < len(lines)):
                return
            changed = len(added) + len(deleted)
            signal = role in SENSITIVE_ROLES or (changed > 0 and role not in {"doc", "test"})
            anchors.append({
                "filename": filename, "file_role": role, "start_line": start, "end_line": end,
                "header": header[:120], "symbol_hint": symbol,
                "added_lines": len(added), "deleted_lines": len(deleted), "changed_lines": changed,
                "added_line_numbers": added[:16], "deleted_line_numbers": deleted[:16],
                "has_risk_signal": signal,
                "risk_lines": sorted(added[:16] + deleted[:16])[:16] if signal else [],
            })

        for index, line in enumerate(lines, 1):
            match = HUNK_HEADER_PATTERN.match(line)
            if match:
                flush(index - 1)
                start, header, symbol = index, line.strip(), match.group(5).strip()[:120]
                added, deleted = [], []
            elif header == "file-start" and line.startswith(("+++ ", "--- ")):
                continue
            elif line.startswith("+"):
                added.append(index)
            elif line.startswith("-"):
                deleted.append(index)
        flush(len(lines))
        return anchors
