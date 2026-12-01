"""#122: the index cache is written only when the index changed, coalesced,
and atomically."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from token_savior import slot_manager as sm
from token_savior.cache_ops import CacheManager
from token_savior.project_indexer import ProjectIndexer


def _repo(tmp_path, n=6):
    for i in range(n):
        (tmp_path / f"m{i}.py").write_text(f"def f{i}():\n    return {i}\n")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    for cmd in (["init", "-q"], ["add", "."], ["commit", "-qm", "i"]):
        subprocess.run(["git", *cmd], cwd=tmp_path, check=True, env=env)
    return str(tmp_path)


@pytest.fixture
def mgr(tmp_path, monkeypatch):
    monkeypatch.delenv("TOKEN_SAVIOR_CACHE_NO_PERSIST", raising=False)
    root = _repo(tmp_path)
    m = sm.SlotManager(cache_version=2)
    writes = []
    real = CacheManager.save

    def counting(self, index):
        writes.append(index.root_path)
        return real(self, index)

    monkeypatch.setattr(CacheManager, "save", counting)
    return m, root, writes


def _index(root):
    idx = ProjectIndexer(root).index()
    idx.last_indexed_git_ref = "abc"
    return idx


def test_no_rewrite_when_nothing_changed(mgr):
    m, root, writes = mgr
    idx = _index(root)
    m._save_cache(idx, force=True)
    assert len(writes) == 1
    for _ in range(5):
        m._save_cache(idx)
    m.flush_cache(force=True)
    assert len(writes) == 1


def test_loaded_cache_counts_as_clean(mgr):
    m, root, writes = mgr
    idx = _index(root)
    m._note_cache_clean(idx)
    m._save_cache(idx)
    m.flush_cache(force=True)
    assert writes == []


def test_changes_coalesce_into_one_deferred_write(mgr, monkeypatch):
    m, root, writes = mgr
    monkeypatch.setenv("TOKEN_SAVIOR_CACHE_FLUSH_INTERVAL", "3600")
    idx = _index(root)
    m._note_cache_clean(idx)
    for i in range(5):  # five successive modifications
        idx.file_mtimes[f"m{i}.py"] = 1.0 + i
        m._save_cache(idx)
    assert writes == []  # deferred, nothing written on the call path
    assert m.flush_cache() == 0  # interval not elapsed
    assert m.flush_cache(force=True) == 1  # idle/shutdown flush
    assert len(writes) == 1
    assert m.flush_cache(force=True) == 0


def test_write_happens_after_interval(mgr, monkeypatch):
    m, root, writes = mgr
    monkeypatch.setenv("TOKEN_SAVIOR_CACHE_FLUSH_INTERVAL", "0")
    idx = _index(root)
    m._note_cache_clean(idx)
    idx.file_mtimes["m0.py"] = 42.0
    m._save_cache(idx)
    assert len(writes) == 1


def test_no_persist_opt_out(mgr, monkeypatch):
    m, root, writes = mgr
    monkeypatch.setenv("TOKEN_SAVIOR_CACHE_NO_PERSIST", "1")
    m._save_cache(_index(root), force=True)
    assert writes == []


def test_atomic_write_leaves_old_cache_on_failure(tmp_path, monkeypatch):
    root = _repo(tmp_path)
    cm = CacheManager(root, 2)
    idx = _index(root)
    cm.save(idx)
    path = cm.path()
    with open(path) as fh:
        before = fh.read()
    assert json.loads(before)["version"] == 2

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    idx.total_files = 999
    cm.save(idx)  # swallows and logs, as before
    monkeypatch.undo()
    with open(path) as fh:
        assert fh.read() == before  # untouched, still valid JSON
    assert not [f for f in os.listdir(root) if f.endswith(".tmp")]
    assert CacheManager(root, 2).load() is not None


def test_restart_loads_consistent_cache(mgr):
    m, root, _writes = mgr
    idx = _index(root)
    m._save_cache(idx, force=True)
    loaded = CacheManager(root, 2).load()
    assert loaded is not None and loaded.total_files == idx.total_files
