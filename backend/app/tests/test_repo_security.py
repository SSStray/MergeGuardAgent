import subprocess
import traceback
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.api.routes import chat, repos
from app.core.config import settings
from app.core.security import decrypt_token
from app.db.models import Base, Repository
from app.schemas.repos import RepoConnectRequest
from app.services import code_analysis, code_search
from app.services.github.client import GitHubClient


@pytest.fixture(autouse=True)
def github_config(monkeypatch):
    monkeypatch.setattr(settings, "github_api_base_url", "https://api.github.com")
    monkeypatch.setattr(settings, "github_readonly_token", "global-read")
    monkeypatch.setattr(settings, "github_allowed_api_hosts", "")


def test_global_github_token_requires_exact_origin():
    assert GitHubClient().token == "global-read"
    assert GitHubClient(base_url="https://API.github.com:443/api/v3").token == "global-read"
    for url in (
        "https://api.github.com.other.test", "http://api.github.com", "https://api.github.com:444",
        "https://api.github.com@other.test", "https://api.github.com:bad",
    ):
        assert "Authorization" not in GitHubClient(base_url=url)._headers()
    assert GitHubClient("repo-read", "https://other.test")._headers()["Authorization"] == "Bearer repo-read"


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "http://public.test", "ftp://other.test", "missing-scheme.test", "https://", "///",
    "https://public.test:99999", "https://user@public.test", "https://localhost",
    "https://127.1.2.3", "https://10.2.3.4", "https://169.254.169.254",
    "https://172.31.255.254", "https://192.168.2.3:443/v3", "https://[::1]",
    "https://[fd00::1]", "https://[fe80::1]", "https://[::ffff:127.0.0.1]",
    "https://127.1", "https://2130706433", "https://0x7f000001",
])
async def test_connect_rejects_unsafe_api_base_before_verification_or_storage(url, monkeypatch):
    monkeypatch.setattr(settings, "github_allowed_api_hosts", "other.test,10.2.3.40")
    client = Mock()
    monkeypatch.setattr(repos, "GitHubClient", client)
    db = Mock()
    payload = RepoConnectRequest(owner="org", repo="repo", provider="github_compatible", api_base_url=url)
    with pytest.raises(HTTPException) as error:
        await repos.connect_repo(payload, BackgroundTasks(), db)
    assert error.value.status_code == 400
    client.assert_not_called()
    db.query.assert_not_called()


@pytest.mark.asyncio
async def test_inferred_local_remote_is_validated_even_in_demo_mode(monkeypatch, tmp_path):
    remote = repos._parse_git_remote_url("https://10.2.3.4/org/repo.git")
    monkeypatch.setattr(repos, "_inspect_local_repository", lambda _: (tmp_path, remote))
    with pytest.raises(HTTPException) as error:
        await repos.connect_repo(RepoConnectRequest(local_path=str(tmp_path), demo_mode=True), BackgroundTasks(), Mock())
    assert error.value.status_code == 400


@pytest.mark.asyncio
async def test_reconnect_keeps_replaces_or_clears_token_by_origin(monkeypatch):
    monkeypatch.setattr(settings, "token_encryption_key", "test-only")
    monkeypatch.setattr(settings, "github_allowed_api_hosts", "Internal.test, 10.1.2.3, ::1")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        async def connect(url, token=None):
            payload = RepoConnectRequest(
                owner="org", repo="repo", provider="github_compatible", api_base_url=url, token=token, demo_mode=True,
            )
            await repos.connect_repo(payload, BackgroundTasks(), db)
            return db.query(Repository).one().github_token_encrypted

        encrypted = await connect("https://first.test/v3", "initial")
        assert encrypted and await connect("https://FIRST.test:443/path") == encrypted
        assert await connect("https://first.test:8443") is None
        await connect("https://first.test", "second")
        assert await connect("https://second.test") is None
        await connect("https://internal.test", "third")
        assert await connect("http://internal.test") is None
        await connect("https://[::1]/api", "fourth")
        replacement = await connect("http://10.1.2.3:8000/api", "fresh")
        assert decrypt_token(replacement, settings.token_encryption_key) == "fresh"
    engine.dispose()


@pytest.mark.asyncio
async def test_github_redirects_validate_destination_and_drop_authorization(monkeypatch):
    seen = []

    def respond(request):
        seen.append(request)
        if request.url.host == "api.github.com":
            target = "https://127.0.0.1" if request.url.path == "/unsafe" else "https://logs.test/download"
            return httpx.Response(302, headers={"Location": target})
        return httpx.Response(200, content=b"logs")

    async_client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: async_client(transport=httpx.MockTransport(respond), **kw))
    client = GitHubClient()
    assert await client.get_bytes("/logs") == b"logs"
    assert seen[0].headers["Authorization"] == "Bearer global-read"
    assert "Authorization" not in seen[1].headers
    with pytest.raises(ValueError, match="explicitly allowed"):
        await client.get("/unsafe")
    assert len(seen) == 3


def test_repository_paths_never_expand_server_variables(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVATE_PATH", "hidden-value")
    literal = tmp_path / "${PRIVATE_PATH}"
    with pytest.raises(HTTPException) as error:
        repos._inspect_local_repository(str(literal))
    assert "hidden-value" not in error.value.detail
    assert repos._clone_target_from_parent(str(literal), "demo") == literal / "demo"
    literal.mkdir()
    repo = SimpleNamespace(local_path=str(literal))
    assert code_analysis._stored_checkout_path(repo) == literal
    assert chat._repo_checkout_path(repo) == literal


@pytest.mark.parametrize("failure", ["stderr", "command", "timeout"])
def test_git_failure_redacts_urls_in_exceptions_and_logs(monkeypatch, tmp_path, caplog, failure):
    url = "https://x-access-token:secret-value@git.test/org/repo.git"

    def fail(command, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 1, stderr=url.encode())
        raise subprocess.CalledProcessError(128, command, stderr=url if failure == "stderr" else "")

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(RuntimeError) as error:
        code_analysis._run_git(["clone", url])
    assert "secret-value" not in "".join(traceback.format_exception(error.value))
    assert "https://***@git.test" in str(error.value)
    (tmp_path / ".git").mkdir()
    repo = SimpleNamespace(local_path=str(tmp_path), clone_url=url, default_branch="main")
    assert code_analysis._sync_checkout(repo, None) == tmp_path
    assert caplog.records and "secret-value" not in caplog.text
    if failure != "command":
        assert "https://***@git.test" in caplog.text


def test_python_search_skips_escaped_symlinks_before_reading(tmp_path, monkeypatch):
    checkout = tmp_path / "repo"
    root = checkout / "src"
    root.mkdir(parents=True)
    source = root / "inside.py"
    source.write_text("needle")
    for target in [tmp_path / "outside.py", checkout / "sibling.py", root / ".env"]:
        target.write_text("needle")
        (root / f"link-{target.name}.py").symlink_to(target)
    (root / "loop.py").symlink_to(root / "loop.py")
    monkeypatch.setattr(code_search.shutil, "which", lambda _: None)
    reader = Mock(wraps=code_search._read_text)
    monkeypatch.setattr(code_search, "_read_text", reader)
    hits = code_search.search_checkout_code(checkout, "needle", relative_path="src")
    assert [hit["source_id"] for hit in hits] == ["src/inside.py"]
    reader.assert_called_once_with(source)


def test_code_graph_skips_symlinks_in_both_scan_passes(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("def external_symbol(): pass")
    (root / "linked.py").symlink_to(outside)
    reader = Mock(wraps=code_analysis._read_text)
    monkeypatch.setattr(code_analysis, "_read_text", reader)
    count = code_analysis._sync_code_graph(Mock(), Mock(), root, branch="main", commit_sha=None)
    assert count == 0
    reader.assert_not_called()
