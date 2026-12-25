"""Offline protocol, routing and telemetry checks using real SDK objects."""

import base64
import json
import re
import secrets
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app import main
from app.core import tracing
from app.core.config import settings
from app.db import session
from app.mcp import review_mcp_server as review
from app.services.agents.review_pipeline import CodeReviewPipeline
from app.services.evidence_offload import EvidenceOffloadStore
from app.services.llm import client
from app.services.rag import document_processing

ROOT = Path(__file__).resolve().parents[3]
TOOLS = {"read_diff_lines", "read_ci_window", "read_repo_file", "search_repo_symbol", "list_review_skills"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


@pytest.mark.asyncio
async def test_fastmcp_exact_read_only_surface():
    tools = await review.mcp.list_tools()
    assert {tool.name for tool in tools} == TOOLS
    assert all(tool.annotations.readOnlyHint and not tool.annotations.destructiveHint for tool in tools)
    _, structured = await review.mcp.call_tool("list_review_skills", {})
    assert {"pr-review", "ci-debug"} <= {s["name"] for s in structured["result"]}


def test_stdio_initialization():
    completed = subprocess.run(
        [sys.executable, "-m", "app.mcp.review_mcp_server"],
        input=json.dumps(INITIALIZE) + "\n",
        text=True,
        capture_output=True,
        check=True,
        timeout=30,
    )
    assert json.loads(completed.stdout)["result"]["serverInfo"]["name"] == "MergeGuardAgent Review"


@pytest.fixture
def local_app(monkeypatch, tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/app.db")
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(session, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(settings, "auto_sync_enabled", False)
    monkeypatch.setattr(settings, "milvus_enabled", False)
    monkeypatch.setattr(settings, "internal_service_token", secrets.token_hex(24))
    yield main.app
    engine.dispose()


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "backend:8000"])
def test_mcp_http_requires_token_and_supports_repeated_lifespans(local_app, host):
    for path in ("/mcp", "/mcp/"):
        with TestClient(local_app, base_url=f"http://{host}") as http:
            assert http.get("/health").status_code == 200
            assert http.post(path, json=INITIALIZE).status_code == 401
            headers = {
                "X-Internal-Service-Token": settings.internal_service_token,
                "Accept": "application/json, text/event-stream",
            }
            response = http.post(path, headers=headers, json=INITIALIZE, follow_redirects=False)
            assert response.status_code == 200, response.text
            rejected = http.post(path, headers={**headers, "Host": "backend.attacker.test:8000"}, json=INITIALIZE)
            assert rejected.status_code == 421
            result = http.post(
                path, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
            )
            assert {tool["name"] for tool in result.json()["result"]["tools"]} == TOOLS


def test_read_only_persisted_evidence(monkeypatch, tmp_path):
    db = tmp_path / "store.db"
    monkeypatch.setattr(settings, "evidence_store_path", str(db))
    store = EvidenceOffloadStore(db)
    diff = store.offload_pr_diff({"files": [{"filename": "a.py", "patch": "-old\n+new"}]})
    log = store.offload_ci_log({"logs_text": "start\nerror\nend"})
    assert review.read_diff_lines(diff.artifact_id, "a.py", 2)["content"].endswith("+new")
    assert review.read_ci_window(log.artifact_id, 2, before=0, after=0)["content"].endswith("error")
    assert review.read_ci_window(log.artifact_id, start_line=3)["content"].endswith("end")
    with pytest.raises(ValueError):
        review.read_diff_lines(diff.artifact_id, "../a.py")
    with pytest.raises(ValueError):
        review.read_ci_window("../store.db")
    with pytest.raises(KeyError):
        review.read_ci_window(diff.artifact_id)
    expired = EvidenceOffloadStore(db, ttl_seconds=-1).offload_ci_log({"logs_text": "expired"})
    with pytest.raises(KeyError):
        review.read_ci_window(expired.artifact_id)


@pytest.mark.parametrize("path", ["../private", "/etc/passwd", "C:\\private", ".env", "link", ".git/config"])
def test_mcp_denies_traversal_and_sensitive_files(monkeypatch, tmp_path, path):
    repo = tmp_path / "allowed"
    repo.mkdir()
    (tmp_path / "private").write_text("secret")
    (repo / "link").symlink_to(tmp_path / "private")
    (repo / ".env").write_text("secret")
    monkeypatch.setattr(settings, "review_allowed_repo_roots", str(repo))
    with pytest.raises(ValueError):
        review.read_repo_file(str(repo), path)


def test_symbol_and_file_reads_require_explicit_roots(monkeypatch, tmp_path):
    repo = tmp_path / "src"
    repo.mkdir()
    (repo / "app.py").write_text("def render():\n    render()")
    monkeypatch.setattr(settings, "review_allowed_repo_roots", "")
    with pytest.raises(ValueError):
        review.search_repo_symbol(str(repo), "render")
    monkeypatch.setattr(settings, "review_allowed_repo_roots", str(repo))
    for bad in (tmp_path, repo / ".." / "src"):
        with pytest.raises(ValueError):
            review.search_repo_symbol(str(bad), "render")
    assert review.read_repo_file(str(repo), "app.py", 2)["anchor"] == "repo:app.py:2-2"
    hits = review.search_repo_symbol(str(repo), "render", 1)
    assert len(hits["matches"]) == 1 and hits["total_matches"] == 2


@pytest.fixture
def routed(monkeypatch):
    monkeypatch.setenv("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    import litellm

    completion = AsyncMock()
    monkeypatch.setattr(litellm, "acompletion", completion)
    monkeypatch.setattr(client.asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(settings, "llm_use_litellm", True)
    monkeypatch.setattr(settings, "llm_fallback_models", " provider/a, ,provider/b ")
    return client.LLMClient(api_key=secrets.token_hex(16), model="gpt-4o-mini"), completion


def response(content):
    from litellm import ModelResponse

    return ModelResponse(
        model="gpt-4o-mini",
        choices=[{"message": {"role": "assistant", "content": content}}],
        usage={"prompt_tokens": 12, "completion_tokens": 4, "prompt_tokens_details": {"cached_tokens": 5}},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 500, 503])
async def test_litellm_retry_usage_fallback_and_json(monkeypatch, routed, status):
    llm, complete = routed
    problem = RuntimeError()
    problem.status_code = status
    complete.side_effect = [problem, response("{}"), response('{"done":true}')]
    monkeypatch.setattr(client, "record_llm_span", Mock(side_effect=RuntimeError()))
    result, meta = await llm.chat_json_with_meta("review", {"input": "private"})
    assert result == {"done": True} and meta["attempts"] == 3
    assert meta["usage"]["prompt_cache_hit_tokens"] == 5 and meta["prompt_cache_miss_tokens"] == 7
    assert meta["completion_tokens"] == 4
    params = complete.await_args.kwargs
    assert params["api_key"] == llm.api_key and params["api_base"] == llm.base_url
    assert params["response_format"] == {"type": "json_object"} and params["num_retries"] == 0
    assert params["fallbacks"] == ["provider/a", "provider/b"]


@pytest.mark.asyncio
async def test_litellm_bad_request_is_terminal(routed):
    llm, complete = routed
    error = RuntimeError("private provider detail")
    error.status_code = 400
    complete.side_effect = error
    _, meta = await llm.chat_json_with_meta("review", {})
    assert not meta["ok"] and meta["status_code"] == 400 and meta["attempts"] == 1
    assert "private" not in meta["error"]
    complete.assert_awaited_once()
    assert "fallbacks" not in complete.await_args.kwargs


@pytest.mark.asyncio
async def test_litellm_text_and_explicit_opt_in(monkeypatch, routed):
    _, complete = routed
    monkeypatch.setattr(settings, "llm_use_litellm", False)
    monkeypatch.setattr(settings, "llm_fallback_models", "")
    llm = client.LLMClient(api_key=secrets.token_hex(16), use_litellm=True)
    complete.side_effect = [response(""), response("ready")]
    assert await llm.chat_text("review", "content") == "ready"
    assert "response_format" not in complete.await_args.kwargs
    assert "fallbacks" not in complete.await_args.kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["deepseek-chat", "qwen-plus", "custom-model", "gpt-4o-mini"])
async def test_compatible_model_resolves_in_litellm_and_streams_unprefixed(monkeypatch, routed, model):
    import litellm

    _, complete = routed
    llm = client.LLMClient(api_key="test", base_url="https://gateway.test/v1", model=model, reasoning_effort="")
    complete.return_value = response("ready")
    assert await llm.chat_text("system", "hello") == "ready"
    kwargs = complete.await_args.kwargs
    assert kwargs["drop_params"] is True
    assert kwargs["model"] == model and kwargs["custom_llm_provider"] == "openai"
    resolved, provider, _, base = litellm.get_llm_provider(
        model=kwargs["model"], custom_llm_provider=kwargs["custom_llm_provider"], api_base=kwargs["api_base"]
    )
    assert (resolved, provider, base) == (model, "openai", llm.base_url)

    def stream(request):
        assert json.loads(request.content)["model"] == model
        return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"ready"}}]}\n\ndata: [DONE]\n')

    transport_client = httpx.AsyncClient(transport=httpx.MockTransport(stream))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_: transport_client)
    assert [part async for part in llm.chat_text_stream("system", [])] == ["ready"]
    assert llm.model == model


@pytest.mark.asyncio
async def test_litellm_preserves_provider_prefixes_and_normalizes_bare_fallbacks(monkeypatch, routed):
    llm, complete = routed
    complete.return_value = response("ready")
    llm.base_url = "https://gateway.test/v1"
    monkeypatch.setattr(settings, "llm_fallback_models", " qwen-plus, ,groq/alternate,openai/gpt-4o ")
    for prefix in (
        "openai", "anthropic", "gemini", "vertex_ai", "bedrock", "azure", "cohere",
        "ollama", "huggingface", "groq", "mistral", "openrouter", "deepseek",
    ):
        model = f"{prefix}/primary"
        await llm._completion({"model": model, "messages": []}, timeout=1, attempt=1)
        kwargs = complete.await_args.kwargs
        assert kwargs["model"] == model
        assert "custom_llm_provider" not in kwargs and kwargs["drop_params"] is True
        assert kwargs["fallbacks"] == ["openai/qwen-plus", "groq/alternate", "openai/gpt-4o"]
    llm.base_url = ""
    await llm._completion({"model": "bare", "messages": []}, timeout=1, attempt=1)
    assert "custom_llm_provider" not in complete.await_args.kwargs
    assert complete.await_args.kwargs["fallbacks"][0] == "qwen-plus"


@pytest.mark.parametrize("flush_error", [None, RuntimeError("export failed")])
def test_shutdown_drains_only_active_trace_providers(local_app, monkeypatch, flush_error):
    from opentelemetry.sdk import trace
    from opentelemetry.sdk.trace import export

    factory = Mock()
    monkeypatch.setattr(trace, "TracerProvider", factory)
    monkeypatch.setattr(export, "BatchSpanProcessor", Mock())
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "http://collector.test:4318")
    tracing.shutdown_tracing()
    factory.assert_not_called()
    for _ in range(2):
        provider = factory.return_value = Mock()
        provider.force_flush.side_effect = flush_error
        with TestClient(local_app):
            tracing.record_llm_span(model="test", latency_ms=1, ok=True)
            provider.shutdown.assert_not_called()
        tracing.shutdown_tracing()
        assert provider.method_calls[-2:] == [call.force_flush(timeout_millis=2000), call.shutdown()]
        provider.shutdown.assert_called_once_with()


def test_tracing_noop_and_endpoint_precedence(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(tracing, "_tracer", factory)
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "")
    monkeypatch.setattr(settings, "langfuse_host", "https://example.org/")
    monkeypatch.setattr(settings, "langfuse_secret_key", "")
    tracing.record_llm_span(model="test", latency_ms=1, ok=True)
    factory.assert_not_called()
    monkeypatch.setattr(settings, "langfuse_public_key", "test")
    monkeypatch.setattr(settings, "langfuse_secret_key", "sample")
    assert tracing._target() == (
        "https://example.org/api/public/otel/v1/traces",
        "Basic " + base64.b64encode(b"test:sample").decode(),
    )
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "http://collector:4318")
    assert tracing._target() == ("http://collector:4318/v1/traces", "")


@pytest.mark.asyncio
async def test_real_otel_spans_do_not_export_payloads(monkeypatch, routed):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    provider = TracerProvider()
    exporter = InMemorySpanExporter()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", "http://collector:4318")
    monkeypatch.setattr(tracing, "_tracer", lambda *_: provider.get_tracer("test"))
    llm, complete = routed
    complete.return_value = response('{"summary":"private text"}')
    await llm.chat_json_with_meta("private text", {"diff": "private text"})
    await CodeReviewPipeline().run(
        pr_payload={"files": [{"filename": "x", "patch": "+private text"}]}, use_llm=False
    )
    model, pipeline = exporter.get_finished_spans()
    assert model.attributes["prompt_cache_hit_tokens"] == 5
    assert model.attributes["attempts"] == 1 and model.attributes["ok"]
    assert pipeline.attributes["strategy"] == "adaptive_hybrid"
    assert isinstance(pipeline.attributes["reviewer_escalated"], bool)
    for span in (model, pipeline):
        assert "private" not in str(span.attributes) and llm.api_key not in str(span.attributes)
    provider.shutdown()


def test_compose_profiles_health_auth_and_ports():
    raw = (ROOT / "docker-compose.yml").read_text()
    compose = yaml.safe_load(re.sub(r"\$\{[A-Z_]+_PORT:-(\d+)\}", r"\1", raw))
    services = compose["services"]
    assert compose["name"] == "mergeguard"
    assert {s for s, spec in services.items() if "profiles" not in spec} == {
        "postgres",
        "redis",
        "rabbitmq",
        "backend",
        "platform-service",
        "frontend",
    }
    assert set(services["minio"]["profiles"]) == {"milvus", "langfuse"}
    ports = [int(port.split(":")[-2]) for spec in services.values() for port in spec.get("ports", [])]
    assert len(set(ports)) == len(ports)
    assert services["frontend"]["ports"][0].endswith("3000:3000")
    assert services["langfuse"]["ports"][0].endswith("3100:3000")
    assert services["langfuse"]["environment"]["NEXTAUTH_URL"] == "http://localhost:3100"
    backend = services["backend"]["environment"]
    platform = services["platform-service"]["environment"]
    assert backend["INTERNAL_SERVICE_TOKEN"] == platform["MERGEGUARD_INTERNAL_SERVICE_TOKEN"]
    assert backend["MILVUS_ENABLED"] == "${MILVUS_ENABLED:-false}"
    for spec in services.values():
        assert "container_name" not in spec
        for dependency in spec.get("depends_on", {}):
            assert dependency in services
            if "profiles" in services[dependency]:
                assert set(spec["profiles"]) <= set(services[dependency]["profiles"])
            assert (
                "healthcheck" in services[dependency]
                or "HEALTHCHECK" in (ROOT / dependency / "Dockerfile").read_text()
            )
    yaml.safe_load((ROOT / "scripts/litellm.yaml").read_text())
    yaml.safe_load((ROOT / "platform-service/src/main/resources/application.yml").read_text())


def test_compose_image_host_port_overrides_and_offline_defaults():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    example = dict(
        line.split("=", 1) for line in (ROOT / ".env.example").read_text().splitlines()
        if line and not line.startswith("#")
    )
    assert services["minio"]["image"] == "coollabsio/minio:RELEASE.2025-10-15T17-29-55Z"
    ports = {
        "postgres": [("POSTGRES", 5432, 5432)],
        "redis": [("REDIS", 6379, 6379)],
        "rabbitmq": [("RABBITMQ", 5672, 5672), ("RABBITMQ_UI", 15672, 15672)],
        "backend": [("BACKEND", 8000, 8000)],
        "platform-service": [("PLATFORM", 8080, 8080)],
        "frontend": [("FRONTEND", 3000, 3000)],
        "minio": [("MINIO", 9000, 9000), ("MINIO_CONSOLE", 9001, 9001)],
        "milvus": [("MILVUS", 19530, 19530)],
        "langfuse": [("LANGFUSE", 3100, 3000)],
        "litellm": [("LITELLM", 4000, 4000)],
    }
    assert {name for name, service in services.items() if service.get("ports")} == set(ports)
    for service, bindings in ports.items():
        expected = []
        for name, host, container in bindings:
            assert example[f"{name}_PORT"] == str(host)
            expected.append(f"127.0.0.1:${{{name}_PORT:-{host}}}:{container}")
        assert services[service]["ports"] == expected
    assert example["EMBEDDING_PROVIDER"] == "deterministic"
    assert "EMBEDDING_PROVIDER=deterministic" in (ROOT / "backend/Dockerfile").read_text()
    assert services["backend"]["environment"]["EMBEDDING_PROVIDER"] == "${EMBEDDING_PROVIDER:-deterministic}"
    assert services["platform-service"]["environment"]["MERGEGUARD_ENGINE_BASE_URL"] == "http://backend:8000"
    args = services["frontend"]["build"]["args"]
    assert args["NEXT_PUBLIC_API_BASE_URL"] == "${NEXT_PUBLIC_API_BASE_URL:-}"
    assert args["NEXT_PUBLIC_PLATFORM_API_BASE_URL"] == "${NEXT_PUBLIC_PLATFORM_API_BASE_URL:-}"
    frontend_env = services["frontend"]["environment"]
    assert frontend_env["INTERNAL_API_BASE_URL"] == "http://backend:8000"
    assert frontend_env["INTERNAL_PLATFORM_API_BASE_URL"] == "http://platform-service:8080"


def test_litellm_proxy_has_separate_client_and_upstream_credentials():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    env = services["litellm"]["environment"]
    assert env["LITELLM_MASTER_KEY"] == "${LITELLM_MASTER_KEY:-}"
    assert env["UPSTREAM_API_KEY"] == "${UPSTREAM_API_KEY:-}"
    assert "LLM_API_KEY" not in str(env)
    assert "UPSTREAM_API_KEY" not in str(services["backend"]["environment"])
    proxy = yaml.safe_load((ROOT / "scripts/litellm.yaml").read_text())
    assert proxy["general_settings"]["master_key"] == "os.environ/LITELLM_MASTER_KEY"
    assert {route["litellm_params"]["api_key"] for route in proxy["model_list"]} == {"os.environ/UPSTREAM_API_KEY"}


def test_upload_completes_offline_with_compose_defaults(local_app, monkeypatch, tmp_path):
    env = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["backend"]["environment"]
    for key in ("EMBEDDING_PROVIDER", "EMBEDDING_MODEL", "EMBEDDING_API_KEY", "LLM_API_KEY"):
        default = env[key].removeprefix("${" + key + ":-").removesuffix("}")
        monkeypatch.setattr(settings, key.lower(), default)
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path / "uploads"))
    monkeypatch.setattr(document_processing, "SessionLocal", session.SessionLocal)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with TestClient(local_app) as http:
        repo = http.post("/api/repos/connect", json={"owner": "org", "repo": "demo", "demo_mode": True})
        assert repo.status_code == 200
        url = f"/api/rag/repositories/{repo.json()['repo_id']}/documents"
        upload = http.post(url, files={"file": ("guide.txt", b"Offline document indexing.", "text/plain")})
        assert upload.status_code == 202
        document, = http.get(url).json()
        assert document["status"] == "completed" and document["error_message"] is None
        chunks = http.get(f"{url}/{document['id']}/chunks").json()
        assert len(chunks) == document["chunk_count"] == 1
        assert "Offline document indexing" in chunks[0]["content"]


def test_otlp_exporter_receives_langfuse_auth_only_in_headers(monkeypatch):
    from opentelemetry.exporter.otlp.proto.http import trace_exporter
    from opentelemetry.sdk.trace import export

    public = secrets.token_hex(12)
    secret = secrets.token_hex(20)
    monkeypatch.setattr(settings, "otel_exporter_otlp_endpoint", None)
    monkeypatch.setattr(settings, "langfuse_host", "https://example.org")
    monkeypatch.setattr(settings, "langfuse_public_key", public)
    monkeypatch.setattr(settings, "langfuse_secret_key", secret)
    factory = Mock()
    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", factory)
    monkeypatch.setattr(export, "BatchSpanProcessor", export.SimpleSpanProcessor)
    try:
        tracing.record_llm_span(
            model="provider/chat",
            latency_ms=34,
            attempts=2,
            ok=False,
            usage={"raw_content": secret, "completion_tokens": 123},
        )
        auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
        factory.assert_called_once_with(
            endpoint="https://example.org/api/public/otel/v1/traces",
            headers={"Authorization": "Basic " + auth},
        )
        span = factory.return_value.export.call_args.args[0][0]
        assert span.attributes["completion_tokens"] == 123
        assert span.end_time - span.start_time == 34_000_000
        assert span.status.status_code.name == "ERROR"
        assert all(value not in str(span.attributes) for value in (public, secret, auth))
    finally:
        tracing.shutdown_tracing()
