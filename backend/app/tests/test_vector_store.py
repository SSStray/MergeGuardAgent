import uuid
from unittest.mock import MagicMock

import pytest

from app.core.config import settings
from app.db.models import Document
from app.services.rag import embeddings
from app.services.rag.embeddings import (
    embed_knowledge_texts,
    validate_embedding_contract,
)
from app.services.rag.knowledge_base import model_catalog
from app.services.rag.vector_store import (
    _clip_utf8,
    _collection_dimensions,
    upsert_milvus_documents,
)


def test_clip_utf8_limits_encoded_length_without_breaking_characters() -> None:
    value = "\u732b" * 3000
    clipped = _clip_utf8(value, 8192)

    assert len(clipped.encode("utf-8")) <= 8192
    assert clipped
    assert set(clipped) == {"\u732b"}


def test_collection_dimension_is_read_from_milvus_schema() -> None:
    assert _collection_dimensions(
        {"fields": [{"name": "embedding", "params": {"dim": "1024"}}]}
    ) == 1024


def test_embedding_contract_rejects_per_repository_vector_spaces() -> None:
    with pytest.raises(ValueError, match="Embedding contract mismatch"):
        validate_embedding_contract("deterministic", "other-model", 384)


def test_explicit_deterministic_provider_is_allowed_without_becoming_a_fallback(monkeypatch) -> None:
    monkeypatch.setattr(settings, "embedding_provider", "deterministic")
    monkeypatch.setattr(settings, "embedding_model", "deterministic-local")
    monkeypatch.setattr(settings, "embedding_dimensions", 8)

    vectors = embed_knowledge_texts(
        ["token failure"],
        provider="deterministic",
        model="deterministic-local",
        dimensions=8,
    )

    assert len(vectors) == 1
    assert len(vectors[0]) == 8


def test_embedding_provider_failure_is_not_replaced_with_hash_vectors(monkeypatch) -> None:
    monkeypatch.setattr(settings, "embedding_provider", "openai_compatible")
    monkeypatch.setattr(settings, "embedding_model", "configured-model")
    monkeypatch.setattr(settings, "embedding_dimensions", 8)
    monkeypatch.setattr(
        "app.services.rag.embeddings._embed_openai_compatible",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("provider offline")),
    )

    with pytest.raises(RuntimeError, match="provider offline"):
        embed_knowledge_texts(
            ["token failure"],
            provider="openai_compatible",
            model="configured-model",
            dimensions=8,
        )


@pytest.fixture
def remote_embeddings(monkeypatch):
    monkeypatch.setattr(settings, "embedding_provider", "openai_compatible")
    monkeypatch.setattr(settings, "embedding_api_key", "")
    monkeypatch.setattr(settings, "embedding_base_url", None)
    monkeypatch.setattr(settings, "llm_base_url", "https://api.example.test/v1")
    monkeypatch.setattr(settings, "llm_api_key", "chat-only")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    client = MagicMock()
    client.return_value.__enter__.return_value = client
    client.post.return_value.json.return_value = {"data": [{"embedding": [1.0]}]}
    monkeypatch.setattr(embeddings.httpx, "Client", client)
    return client


@pytest.mark.parametrize("url", [
    "https://api.example.test.other.test/v1",
    "http://api.example.test/v1",
    "https://api.example.test:8443/v1",
    "https://api.example.test@other.test/v1",
    "https://api.example.test:invalid/v1",
])
def test_foreign_embedding_origin_never_receives_chat_key(monkeypatch, remote_embeddings, url):
    monkeypatch.setattr(settings, "embedding_base_url", url)
    assert not model_catalog()["embedding_models"][0]["available"]
    with pytest.raises(RuntimeError, match="embedding API key"):
        embeddings._embed_openai_compatible(["document"], 1)
    remote_embeddings.assert_not_called()


def test_embedding_url_override_cannot_borrow_chat_key(remote_embeddings):
    with pytest.raises(RuntimeError, match="embedding API key"):
        embeddings._embed_openai_compatible(["document"], 1, base_url="https://other.test/v1")
    remote_embeddings.assert_not_called()


def test_ambient_openai_key_only_applies_to_openai(monkeypatch, remote_embeddings):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-only")
    assert embeddings.embedding_api_key_for() == "chat-only"
    monkeypatch.setattr(settings, "embedding_base_url", "https://api.openai.com/v1")
    assert embeddings.embedding_api_key_for() == "openai-only"
    monkeypatch.setattr(settings, "embedding_base_url", "https://other.test/v1")
    assert embeddings.embedding_api_key_for() is None


@pytest.mark.parametrize(("url", "key", "expected"), [
    (None, "", "chat-only"),
    ("https://API.example.test:443/emb", "", "chat-only"),
    ("https://vectors.test/v1", "embeddings-only", "embeddings-only"),
])
def test_embedding_credentials_are_scoped_to_destination(monkeypatch, remote_embeddings, url, key, expected):
    monkeypatch.setattr(settings, "embedding_base_url", url)
    monkeypatch.setattr(settings, "embedding_api_key", key)
    assert model_catalog()["embedding_models"][0]["available"]
    assert embeddings._embed_openai_compatible(["document"], 1) == [[1.0]]
    assert remote_embeddings.post.call_args.kwargs["headers"] == {"Authorization": f"Bearer {expected}"}


def test_milvus_upsert_rejects_dimension_fitting_before_connecting(monkeypatch) -> None:
    monkeypatch.setattr(settings, "embedding_dimensions", 4)
    document = Document(
        id=uuid.uuid4(),
        repo_id=uuid.uuid4(),
        source_type="issue",
        source_id=uuid.uuid4(),
        title="Token failure",
        content="Refresh failed.",
        meta={},
    )

    with pytest.raises(ValueError, match="Refusing to truncate or pad"):
        upsert_milvus_documents([document], [[1.0, 0.0]])
