"""Bornage des sorties Bash avant exécution (bash_rewriter/borne.py + hooks/borne_sortie.py), testé dans un vrai bash."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "src"))
from token_savior.bash_rewriter import borne


def lancer(commande, env=None, cwd=None):
    """La commande enveloppée dans un vrai bash ; rend (sortie, code, cwd final)."""
    script = borne.envelopper(commande) + '\n__rc=$?; echo "@@pwd=$(pwd)"; exit $__rc'
    e = {**os.environ, **(env or {})}
    p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=e, cwd=cwd, timeout=60, check=False)
    sortie, _, fin = p.stdout.rpartition("@@pwd=")
    return sortie, p.returncode, fin.strip()


@pytest.fixture(autouse=True)
def base_isolee(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("TOKEN_SAVIOR_DATA_DIR", str(tmp_path / "ts"))
    yield


def test_sortie_courte_intacte():
    s, rc, _ = lancer("echo bonjour; echo erreur >&2")
    assert s == "bonjour\nerreur\n" and rc == 0


def test_code_de_sortie_conserve():
    _, rc, _ = lancer("false")
    assert rc == 1
    _, rc, _ = lancer("python3 -c 'import sys; sys.exit(3)'")
    assert rc == 3


def test_cd_persiste_dans_le_shell_courant(tmp_path):
    _, _, cwd = lancer(f"cd {tmp_path}")
    assert cwd == str(tmp_path)


def test_grosse_sortie_bornee_avec_erreurs_et_fin(tmp_path):
    cmd = "for i in $(seq 1 3000); do echo \"ligne $i\"; done; echo 'Traceback: ERREUR au milieu' ; for i in $(seq 1 3000); do echo \"suite $i\"; done; echo DERNIERE"
    s, rc, _ = lancer(cmd)
    assert rc == 0
    assert s.startswith("ligne 1\n")
    assert "[token-savior:borne]" in s and "ts://capture/" in s
    assert "Traceback: ERREUR au milieu" in s          # ligne d'erreur du milieu gardée
    assert s.rstrip().endswith("DERNIERE")              # la fin est là
    assert len(s) < 7000                                # au lieu de ~70 Ko
    mesure = (tmp_path / ".local/state/token-savior/borne.jsonl").read_text().strip().splitlines()
    assert json.loads(mesure[-1])["octets"] > 60000


def test_sortie_moyenne_non_bornee():
    s, _, _ = lancer("python3 -c \"print('x'*5000)\"")
    assert "[token-savior:borne]" not in s and s.count("x") == 5000


def test_heredoc_et_variables():
    s, _, _ = lancer("A=12\ncat <<'EOF'\nvaleur $A\n}\nEOF\necho \"$A\"")
    assert s == "valeur $A\n}\n12\n"


@pytest.mark.parametrize("cmd", ["exit 1", "sleep 5 &", "set -e; false", "nohup x", "echo a # ts:brut", "read x", "exec bash"])
def test_commandes_jamais_enveloppees(cmd):
    assert not borne.peut_envelopper(cmd)


@pytest.mark.parametrize("cmd", ["ls 2>&1", "a && b", "cmd &> f", "echo x >&2"])
def test_esperluettes_qui_ne_sont_pas_des_taches_de_fond(cmd):
    assert borne.peut_envelopper(cmd)


def test_autorisations_jamais_elargies(monkeypatch):
    monkeypatch.setenv("TS_BASH_BORNE", "1")
    monkeypatch.setattr(borne, "regles_autorisees", lambda cwd: ["Bash(python3:*)", "Bash(git push:*)", "Bash(ls /x)"])
    # mode sans demande : enveloppé, sans décision
    cmd, dec = borne.decider("rm -rf /tmp/x", {}, "bypassPermissions", None)
    assert cmd and dec is None
    # mode normal : seulement ce que les règles accordaient déjà, et la même décision
    assert borne.decider("python3 a.py", {}, "default", None)[1] == "allow"
    assert borne.decider("git push origin x", {}, "default", None)[1] == "allow"
    assert borne.decider("ls /x", {}, "default", None)[1] == "allow"
    assert borne.decider("ls /y", {}, "default", None) == (None, None)
    assert borne.decider("python3 a.py && rm -rf /", {}, "default", None) == (None, None)
    assert borne.decider("pythonx a.py", {}, "default", None) == (None, None)
    # tâche de fond et désactivation
    assert borne.decider("python3 a.py", {"run_in_background": True}, "bypassPermissions", None) == (None, None)
    monkeypatch.setenv("TS_BASH_BORNE", "0")
    assert borne.decider("python3 a.py", {}, "bypassPermissions", None) == (None, None)


def test_hook_complet(monkeypatch):
    ev = {"tool_name": "Bash", "tool_input": {"command": "python3 x.py", "description": "d"}, "permission_mode": "bypassPermissions", "cwd": "/tmp"}
    env = {**os.environ, "TS_BASH_BORNE": "1", "TS_BASH_REWRITE": "0"}
    p = subprocess.run([sys.executable, str(RACINE / "hooks/bash_rewriter_hook.py")], input=json.dumps(ev), capture_output=True, text=True, env=env, check=False)
    out = json.loads(p.stdout)["hookSpecificOutput"]
    assert "permissionDecision" not in out
    assert out["updatedInput"]["command"].startswith("{\npython3 x.py\n}") and out["updatedInput"]["description"] == "d"


def test_filtre_en_panne_ne_perd_rien(tmp_path, monkeypatch):
    """Si le filtre lève une exception en route, la sortie part brute (jamais de perte)."""
    monkeypatch.setenv("TS_BASH_BORNE_MAX", "pas-un-nombre")   # fait planter le filtre dès l'import
    s, rc, _ = lancer("echo un; echo deux")
    assert rc == 0 and s == "un\ndeux\n"
    # module qui plante à l'import : le shell ne voit rien, mais le hook refuse d'envelopper un filtre malade
    monkeypatch.setattr(borne, "FILTRE", tmp_path / "filtre_casse.py")
    (tmp_path / "filtre_casse.py").write_text("def (:\n")
    monkeypatch.setenv("TS_BASH_BORNE", "1")
    assert borne.decider("ls", {}, "bypassPermissions", None) == (None, None)
