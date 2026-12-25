"""Unit tests must never contact a configured provider or start a GPU workload."""
import os
import socket

import pytest

os.environ.update(LLM_API_KEY="", LLM_USE_LITELLM="false", LITELLM_LOCAL_MODEL_COST_MAP="True",
                  OTEL_EXPORTER_OTLP_ENDPOINT="", LANGFUSE_HOST="",
                  CUDA_VISIBLE_DEVICES="", LOCAL_EMBEDDING_DEVICE="cpu")


def _no_network(*args, **kwargs):
    raise AssertionError("Network calls are disabled in the unit suite")


def pytest_configure(config):
    config.network_guard = pytest.MonkeyPatch()
    config.network_guard.setattr(socket.socket, "connect", _no_network)
    config.network_guard.setattr(socket.socket, "connect_ex", _no_network)
    config.network_guard.setattr(socket, "getaddrinfo", _no_network)


def pytest_unconfigure(config):
    config.network_guard.undo()
