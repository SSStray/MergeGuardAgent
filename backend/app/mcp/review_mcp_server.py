"""Read-only MergeGuardAgent review tools over stdio and authenticated Streamable HTTP."""

from __future__ import annotations

import asyncio
import hmac
import re
from contextlib import asynccontextmanager
from functools import wraps
from pathlib import Path, PureWindowsPath
from typing import Any

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import Receive, Scope, Send

from app.core.config import settings
from app.services.evidence_offload import EvidenceOffloadStore
from app.services.skills import get_skill_registry
from app.services.tools.repo_context import RepoContextReader
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations


def _store(artifact_id: str) -> EvidenceOffloadStore:
    if not re.fullmatch(r"(diff|ci)_[0-9a-f]{16}", artifact_id):
        raise ValueError("Invalid artifact id")
    return EvidenceOffloadStore(settings.evidence_store_path, read_only=True)


def _repo(repo_root: str) -> RepoContextReader:
    roots = [Path(root.strip()) for root in settings.review_allowed_repo_roots.split(",") if root.strip()]
    if not roots or ".." in Path(repo_root).parts or "\\" in repo_root:
        raise ValueError("Repository unavailable")
    # The shared reader resolves the root against each allowlisted directory,
    # checks relative paths, then opens each component with O_NOFOLLOW.
    return RepoContextReader(repo_root, allowed_roots=roots)


def read_diff_lines(
    artifact_id: str, filename: str, start_line: int = 1, line_count: int = 80
) -> dict[str, Any]:
    """Read numbered patch lines for a single file in an unexpired diff."""
    path = Path(filename)
    if (
        not path.parts
        or path.is_absolute()
        or PureWindowsPath(filename).drive
        or ".." in path.parts
        or "\\" in filename
        or not filename.isprintable()
    ):
        raise ValueError("Invalid diff filename")
    return _store(artifact_id).read_diff_lines(
        artifact_id, filename, start_line=start_line, line_count=line_count
    )


def read_ci_window(
    artifact_id: str,
    center_line: int | None = None,
    start_line: int = 1,
    line_count: int = 80,
    before: int = 20,
    after: int = 20,
) -> dict[str, Any]:
    """Read a sanitized CI log range or a window around a numbered line."""
    store = _store(artifact_id)
    if center_line is not None:
        if center_line < 1 or not 0 <= before <= 99 or not 0 <= after <= 100:
            raise ValueError("Invalid CI window")
        return store.read_log_window(artifact_id, center_line, before=before, after=after)
    return store.read_log_range(artifact_id, start_line=start_line, line_count=line_count)


def read_repo_file(
    repo_root: str, relative_path: str, start_line: int = 1, line_count: int = 120
) -> dict[str, Any]:
    """Read up to 200 lines from an allowlisted checkout."""
    return _repo(repo_root).read_repo_file(relative_path, start_line=start_line, line_count=line_count)


def search_repo_symbol(repo_root: str, symbol: str, max_hits: int = 20) -> dict[str, Any]:
    """Find literal symbol occurrences in at most 400 files without executing code."""
    if not symbol.isidentifier():
        raise ValueError("Expected a single identifier")
    return _repo(repo_root).search_symbol(symbol, max_results=max(1, min(max_hits, 50)))


def list_review_skills() -> list[dict[str, Any]]:
    """List built-in skill manifests without exposing local paths or executing skills."""
    return [skill.manifest.model_dump() for skill in get_skill_registry().list_skills()]


def _threaded(tool):
    # Synchronous checkout scans and SQLite reads must not block FastAPI's event loop.
    @wraps(tool)
    async def invoke(**kwargs):
        return await asyncio.to_thread(tool, **kwargs)

    return invoke


def create_server() -> FastMCP:
    server = FastMCP(
        "MergeGuardAgent Review",
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", "backend:*"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
        ),
    )
    hints = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    )
    for tool in (read_diff_lines, read_ci_window, read_repo_file, search_repo_symbol, list_review_skills):
        server.add_tool(_threaded(tool), annotations=hints)
    return server


class ReviewHTTP:
    """A fresh SDK session manager for each ASGI lifespan, including repeated TestClient runs."""

    @asynccontextmanager
    async def lifespan(self):
        server = create_server()
        self.application = server.streamable_http_app()
        async with server.session_manager.run():
            yield

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["path"] not in ("/mcp", "/mcp/"):
            await JSONResponse({"detail": "Not found"}, status_code=404)(scope, receive, send)
            return
        expected = settings.internal_service_token.strip()
        supplied = Headers(scope=scope).get("x-internal-service-token", "")
        if not expected or not hmac.compare_digest(expected.encode(), supplied.encode()):
            await JSONResponse({"detail": "Unauthorized"}, status_code=401)(scope, receive, send)
            return
        # Normalize the exact /mcp route and the /mcp/ mount without redirecting POSTs.
        await self.application({**scope, "path": "/"}, receive, send)


mcp = create_server()

if __name__ == "__main__":
    mcp.run(transport="stdio")
