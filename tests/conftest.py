"""Pytest configuration: make the project importable and keep tests isolated."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _forbidden_network(*args, **kwargs):
    raise RuntimeError(
        "Real network access is forbidden in offline tests; inject an in-process mocked transport"
    )


@pytest.fixture(autouse=True)
def forbid_real_network(monkeypatch):
    """Defense in depth: no test may open an outbound socket by accident."""

    monkeypatch.setenv("TARGETFORGE_OFFLINE", "1")
    monkeypatch.delenv("TARGETFORGE_TWSCRAPE_POLICY", raising=False)
    monkeypatch.delenv("TARGETFORGE_NETWORK_AUTHORIZATION", raising=False)
    monkeypatch.delenv("TARGETFORGE_DATASET_REVIEWS", raising=False)
    monkeypatch.setattr(socket.socket, "connect", _forbidden_network)
    monkeypatch.setattr(socket.socket, "connect_ex", _forbidden_network)
    monkeypatch.setattr(socket, "create_connection", _forbidden_network)
    monkeypatch.setattr(socket, "getaddrinfo", _forbidden_network)
