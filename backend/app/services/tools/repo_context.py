"""Bounded read-only access to a configured checkout. Never invokes repository code."""
from __future__ import annotations

import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path, PureWindowsPath
from typing import Any

from app.services.code_search import SECRET_FILENAMES, SKIP_DIRS

_MAX_FILE_BYTES = 1024 * 1024
_SKIP = SKIP_DIRS | {".ssh", ".aws", ".gnupg", ".data", "resume", ".serena"}


def _denied(name: str) -> bool:
    name = name.lower()
    return (name in SECRET_FILENAMES or name in _SKIP
            or name.startswith((".env.", "id_rsa", "credentials"))
            or name.endswith((".pem", ".key", ".p12", ".pfx")))


class RepoContextReader:
    def __init__(self, repo_root: str | Path, *, allowed_roots: list[Path] | None = None):
        try:
            root = Path(repo_root).resolve(strict=True)
            if not str(repo_root).strip() or not root.is_dir():
                raise ValueError("Invalid repository directory")
            if allowed_roots:
                for allowed in allowed_roots:
                    base = Path(allowed).resolve()
                    if root.is_relative_to(base) and not any(_denied(p) for p in root.relative_to(base).parts):
                        break
                else:
                    raise ValueError("Repository outside allowed roots")
        except (OSError, RuntimeError) as exc:
            raise ValueError("Invalid repository directory") from exc
        self.repo_root = root
        self._root_stat = root.stat()

    def _relative(self, rel_path: str) -> Path:
        path = Path(rel_path)
        if (not path.parts or path.is_absolute() or PureWindowsPath(rel_path).drive
                or "\\" in rel_path or ".." in path.parts or any(_denied(p) for p in path.parts)
                or any(ord(c) < 32 for c in rel_path)):
            raise ValueError("Disallowed repository path")
        try:
            resolved = (self.repo_root / path).resolve()
        except (OSError, RuntimeError) as exc:
            raise ValueError("Invalid repository path") from exc
        if not resolved.is_relative_to(self.repo_root) or resolved != self.repo_root / path:
            raise ValueError("Repository symlinks are not permitted")
        return path

    def _lines(self, path: Path) -> list[str]:
        # Open relative to directory descriptors to resist symlink swaps after validation.
        try:
            with ExitStack() as stack:
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                parent = os.open(self.repo_root, flags)
                stack.callback(os.close, parent)
                if not os.path.samestat(os.fstat(parent), self._root_stat):
                    raise ValueError("Repository root changed")
                for directory in path.parts[:-1]:
                    parent = os.open(directory, flags, dir_fd=parent)
                    stack.callback(os.close, parent)
                fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                stack.callback(os.close, fd)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_FILE_BYTES:
                    raise ValueError("Not a regular text file of at most 1 MiB")
                with os.fdopen(fd, "rb", closefd=False) as stream:
                    data = stream.read(_MAX_FILE_BYTES + 1)
        except OSError as exc:
            raise ValueError("Repository file unavailable") from exc
        if len(data) > _MAX_FILE_BYTES or b"\0" in data:
            raise ValueError("Binary or oversized repository file")
        return data.decode("utf-8").splitlines()

    def read_repo_file(self, rel_path: str, *, start_line: int = 1, line_count: int = 80) -> dict[str, Any]:
        path = self._relative(rel_path)
        lines = self._lines(path)
        start = max(1, start_line)
        selected = lines[start - 1:start - 1 + min(200, max(1, line_count))]
        end = start + len(selected) - 1
        return {
            "filename": path.as_posix(), "start_line": start, "end_line": end,
            "anchor": f"repo:{path.as_posix()}:{start}-{end}", "total_lines": len(lines),
            "has_more": end < len(lines),
            "content": "\n".join(f"{i:>4d} | {line}" for i, line in enumerate(selected, start)),
        }

    def search_symbol(self, symbol: str, *, max_results: int = 20, max_files: int = 400) -> dict[str, Any]:
        symbol = symbol.strip()
        if not symbol or len(symbol) > 160 or not symbol.isprintable():
            raise ValueError("Invalid symbol")
        pattern = re.compile(r"(?<!\w)" + re.escape(symbol) + r"(?!\w)")
        matches = []
        total = scanned = 0
        for directory, dirs, files in os.walk(self.repo_root, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not _denied(d) and not (Path(directory) / d).is_symlink())
            for name in sorted(files):
                if scanned >= max_files:
                    return {"matches": matches, "total_matches": total}
                if _denied(name):
                    continue
                filename = (Path(directory) / name).relative_to(self.repo_root).as_posix()
                scanned += 1
                try:
                    lines = self._lines(self._relative(filename))
                except ValueError:
                    continue
                for number, line in enumerate(lines, 1):
                    hit = pattern.search(line)
                    if hit:
                        total += 1
                        if len(matches) < max_results:
                            left = max(0, hit.start() - 60)
                            matches.append({
                                "filename": filename, "line": number, "snippet": line[left:left + 240],
                                "anchor": f"repo:{filename}:{number}-{number}", "total_lines": len(lines),
                            })
        return {"matches": matches, "total_matches": total}

    def list_related_files(self, rel_path: str, *, limit: int = 20) -> list[str]:
        path = self._relative(rel_path)
        siblings = []
        for entry in sorted((self.repo_root / path.parent).iterdir()):
            if len(siblings) >= limit:
                break
            if entry.name == path.name or _denied(entry.name) or entry.is_symlink() or not entry.is_file():
                continue
            name = entry.relative_to(self.repo_root).as_posix()
            try:
                self._lines(self._relative(name))
            except ValueError:
                continue
            siblings.append(name)
        return siblings
