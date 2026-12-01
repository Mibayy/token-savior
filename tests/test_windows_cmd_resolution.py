"""Windows batch files (npm.cmd, npx.cmd, mvn.cmd) must be resolved (issue #124)."""

import json
import subprocess

import pytest

from token_savior import diagnostics, proc
from token_savior.project_actions import run_project_action


def _fake_which(table):
    return lambda name, *a, **k: table.get(name)


def test_resolve_command_uses_which_for_cmd_files(monkeypatch):
    monkeypatch.setattr(proc.os, "name", "nt")
    monkeypatch.setattr(
        proc.shutil, "which", _fake_which({"npm": r"C:\nodejs\npm.cmd"})
    )
    assert proc.resolve_command(["npm", "run", "test"]) == [
        r"C:\nodejs\npm.cmd", "run", "test",
    ]


def test_resolve_command_missing_names_program(monkeypatch):
    monkeypatch.setattr(proc.shutil, "which", _fake_which({}))
    with pytest.raises(FileNotFoundError) as ei:
        proc.resolve_command(["mvn", "test"])
    assert ei.value.filename == "mvn"
    assert "mvn" in str(ei.value) and "None" not in str(ei.value)


def test_resolve_command_unchanged_for_real_program():
    import sys
    assert proc.resolve_command([sys.executable, "-V"])[1:] == ["-V"]
    assert proc.resolve_command(["git", "status"]) == ["git", "status"]
    assert proc.resolve_command(["./gradlew", "test"]) == ["./gradlew", "test"]


def _node_project(tmp_path):
    (tmp_path / "package.json").write_text(
        json.dumps({"scripts": {"test": "echo hi"}})
    )
    return str(tmp_path)


def test_run_project_action_runs_resolved_npm_cmd(monkeypatch, tmp_path):
    root = _node_project(tmp_path)
    monkeypatch.setattr(proc.os, "name", "nt")
    monkeypatch.setattr(
        proc.shutil, "which", _fake_which({"npm": r"C:\nodejs\npm.cmd"})
    )
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        seen["shell"] = kw.get("shell", False)
        return subprocess.CompletedProcess(cmd, 0, "ok", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = run_project_action(root, "npm:test")
    assert res["ok"] is True
    assert seen["cmd"][0] == r"C:\nodejs\npm.cmd"
    assert seen["cmd"][1:] == ["run", "test"]
    assert not seen["shell"]


def test_run_project_action_missing_program_names_it(monkeypatch, tmp_path):
    root = _node_project(tmp_path)
    monkeypatch.setattr(proc.shutil, "which", _fake_which({}))
    res = run_project_action(root, "npm:test")
    assert res["ok"] is False
    assert res["error"] == "Command not found: npm"


def test_diagnostics_tsc_resolves_npx_cmd(monkeypatch, tmp_path):
    monkeypatch.setattr(proc.os, "name", "nt")
    monkeypatch.setattr(
        proc.shutil, "which", _fake_which({"npx": r"C:\nodejs\npx.cmd"})
    )
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, "out", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    out, err = diagnostics.executer(str(tmp_path), "tsc")
    assert err is None and out == "out"
    assert seen["cmd"][0] == r"C:\nodejs\npx.cmd"


def test_diagnostics_missing_npx_names_it(monkeypatch, tmp_path):
    monkeypatch.setattr(proc.shutil, "which", _fake_which({}))
    out, err = diagnostics.executer(str(tmp_path), "tsc")
    assert out == "" and "npx" in err
