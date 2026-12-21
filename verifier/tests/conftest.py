"""verifier pytest 夹具。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
VERIFIER = HERE.parent
FIXTURES = VERIFIER / "fixtures"
for p in (str(HERE), str(FIXTURES)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_hidden_fixture  # noqa: E402
from support import ADMIN_TOKEN, FIXTURES as SUPPORT_FIXTURES, Server, candidate_dir, load_legacy  # noqa: E402


@pytest.fixture(scope="session")
def candidate():
    return candidate_dir()


@pytest.fixture(scope="session")
def hidden_legacy(tmp_path_factory):
    path = tmp_path_factory.mktemp("hidden") / "hidden-legacy.sqlite"
    build_hidden_fixture.build(str(path))
    return path


@pytest.fixture(scope="session")
def hidden_legacy_data(hidden_legacy):
    return load_legacy(hidden_legacy)


@pytest.fixture(scope="session")
def seed_legacy():
    return SUPPORT_FIXTURES / "seed-legacy.sqlite"


@pytest.fixture(scope="session")
def seed_legacy_data(seed_legacy):
    return load_legacy(seed_legacy)


@pytest.fixture(scope="session")
def server_factory(candidate):
    servers: list[Server] = []

    def start(legacy_db, *, ttl: int = 1800, session_ttl: int = 86400, admin_token: str = ADMIN_TOKEN) -> Server:
        srv = Server(legacy_db, candidate=candidate, ttl=ttl, session_ttl=session_ttl, admin_token=admin_token)
        servers.append(srv)
        srv.start()
        return srv

    yield start
    for srv in servers:
        srv.stop()
