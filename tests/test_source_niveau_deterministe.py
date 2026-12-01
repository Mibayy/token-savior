"""#121: an omitted `level` always returns the full body; an explicit
abbreviated level says that the body is elided."""

from __future__ import annotations

import random

import pytest

from token_savior.project_indexer import ProjectIndexer
from token_savior.query_api import create_project_query_functions
from token_savior.server_handlers import code_nav

SRC = '''import ipaddress


def lan_ipv4(value: str) -> str | None:
    """Return value if it is a private IPv4 LAN address."""
    try:
        ip = ipaddress.IPv4Address(value.strip())
    except ValueError:
        return None
    if ip.is_loopback or ip.is_link_local or not ip.is_private:
        return None
    return str(ip)
'''


@pytest.fixture
def qfns(tmp_path):
    (tmp_path / "m.py").write_text(SRC)
    return create_project_query_functions(ProjectIndexer(str(tmp_path)).index())


def test_omitted_level_always_has_body(qfns, monkeypatch):
    # Even with the bandit env flag and a hostile sampler, no level means L0.
    monkeypatch.setenv("TS_LEVEL_BANDIT", "1")
    monkeypatch.setattr(
        code_nav.memory_db, "thompson_sample_level", lambda *_a, **_k: 2, raising=False
    )
    for seed in range(200):
        random.seed(seed)
        level, ctx = code_nav._niveau_de_source({"name": "lan_ipv4"})
        assert (level, ctx) == (0, None)
        out = qfns["get_function_source"]("lan_ipv4", level=level)
        assert "is_loopback" in out and "return str(ip)" in out


@pytest.mark.parametrize("level", [1, 2, 3])
def test_explicit_abbreviated_level_marks_elision(qfns, level):
    out = qfns["get_function_source"]("lan_ipv4", level=level)
    assert "[body elided" in out
    assert "level=0" in out
    assert "return str(ip)" not in out


def test_explicit_level_zero_has_no_marker(qfns):
    out = qfns["get_function_source"]("lan_ipv4", level=0)
    assert "[body elided" not in out and "return str(ip)" in out
