"""Bornage des sorties Bash AVANT exécution (PreToolUse).

Pourquoi : un hook PostToolUse ne peut économiser aucun jeton (la sortie est déjà partie vers le modèle) ; seule une
réécriture de la commande avant son exécution le peut. Mesuré le 26/10/2026 sur 400 transcrits : les sorties Bash
pèsent 35 % du budget, et celles de plus de 2 Ko (12 % des appels) en font 58 %. Idée reprise de context-mode
(mksglu/context-mode), sans son bac à sable ni ses consignes concurrentes.

La commande est exécutée telle quelle, dans le shell courant (un ``cd`` ou un ``export`` persistent), sa sortie
(stdout et stderr fusionnés) passe par ``hooks/borne_sortie.py`` :
  - jusqu'à ``TS_BASH_BORNE_MAX`` octets (6 000 par défaut) : sortie intacte ;
  - au-delà : le début s'affiche en direct, puis les lignes d'erreur du milieu et la fin ; la sortie complète est
    rangée dans les captures (``ts://capture/N``, lue par ``capture_get`` / ``capture_search``).
Le code de sortie est conservé. ``# ts:brut`` dans la commande la laisse intacte.

Prudence sur les autorisations : la commande enveloppée ne commence plus par le même mot, donc une règle
``Bash(python3:*)`` ne la reconnaîtrait plus. On n'enveloppe que si aucune règle n'est en jeu (modes sans demande)
ou si la commande d'origine est autorisée par une règle simple, et l'on rend alors la même décision (« allow »).
"""
from __future__ import annotations

import base64
import os
import re
import shlex
from pathlib import Path

ICI = Path(__file__).resolve()
FILTRE = ICI.parents[3] / "hooks" / "borne_sortie.py"
VENV_PY = Path("/root/.local/token-savior-venv/bin/python")

MODES_SANS_DEMANDE = {"bypassPermissions", "auto", "dontAsk"}

# Ce qui ne doit pas tourner dans une accolade du shell courant, ou dont la sortie doit rester brute.
_JAMAIS = re.compile(
    r"(?:^|[\s;&|(`])(?:exit|exec|trap|wait|disown|nohup|setsid|tmux|screen|fg|bg|logout|read)\b"
    r"|\bset\s+-[a-z]*e|\bset\s+-o\s+errexit"
    r"|ts:brut"
)
# Un « & » qui lance une tâche de fond (pas &&, pas 2>&1, pas &>, pas >&).
_FOND = re.compile(r"(?<![&>|<])&(?![&>])")
# Opérateurs : une commande composée n'est jamais rapprochée d'une règle d'autorisation (on n'enveloppe pas).
_COMPOSE = re.compile(r"&&|\|\||[;|`\n]|\$\(|>|<")


def _regles_bash(regles: list[str]) -> list[tuple[str, bool]]:
    """``Bash(git push:*)`` -> ("git push", préfixe) ; ``Bash(ls /x)`` -> ("ls /x", exact)."""
    out = []
    for r in regles or []:
        m = re.fullmatch(r"Bash\((.*)\)", r.strip())
        if not m:
            continue
        motif = m.group(1).strip()
        if motif.endswith(":*"):
            out.append((motif[:-2].strip(), True))
        elif motif and "*" not in motif:
            out.append((motif, False))
    return out


def autorisee_par_regle(commande: str, regles: list[str]) -> bool:
    c = commande.strip()
    if not c or _COMPOSE.search(c):
        return False
    for motif, prefixe in _regles_bash(regles):
        if (prefixe and (c == motif or c.startswith(motif + " "))) or (not prefixe and c == motif):
            return True
    return False


def regles_autorisees(cwd: str | None) -> list[str]:
    """Les règles « allow » des réglages Claude (utilisateur, puis projet), lues sans planter."""
    import json
    fichiers = [Path.home() / ".claude" / "settings.json", Path.home() / ".claude" / "settings.local.json"]
    if cwd:
        fichiers += [Path(cwd) / ".claude" / "settings.json", Path(cwd) / ".claude" / "settings.local.json"]
    regles: list[str] = []
    for f in fichiers:
        try:
            regles += (json.loads(f.read_text(encoding="utf-8")).get("permissions") or {}).get("allow") or []
        except Exception:
            continue
    return regles


def filtre_sain() -> bool:
    """Le filtre doit au moins se compiler : s'il plantait au démarrage, la sortie entière serait perdue."""
    try:
        compile(FILTRE.read_text(encoding="utf-8"), str(FILTRE), "exec")
        return True
    except Exception:
        return False


def peut_envelopper(commande: str) -> bool:
    c = commande.strip()
    if not c or len(c) > 60_000:
        return False
    return not (_JAMAIS.search(c) or _FOND.search(c))


def _python_du_filtre() -> str:
    """Interpréteur du filtre : TOKEN_SAVIOR_PYTHON, sinon le venv du VPS s'il est lisible, sinon l'actuel.

    Un ``exists()`` sur un /root illisible lève PermissionError (runner CI) : chaque sonde est protégée.
    """
    choisi = os.environ.get("TOKEN_SAVIOR_PYTHON", "").strip()
    if choisi:
        return choisi
    try:
        if VENV_PY.exists() and os.access(VENV_PY, os.X_OK):
            return str(VENV_PY)
    except OSError:
        pass
    import sys

    return sys.executable or "python3"


def envelopper(commande: str) -> str:
    """La commande, exécutée dans le shell courant, sortie filtrée par borne_sortie.py, code de sortie conservé."""
    py = _python_du_filtre()
    b64 = base64.b64encode(commande.encode("utf-8")).decode("ascii")
    filtre = f"{shlex.quote(py)} {shlex.quote(str(FILTRE))} {b64}"
    return ("{\n" + commande.rstrip("\n") + "\n} > >(" + filtre + ") 2>&1; __ts_rc=$?; wait $! 2>/dev/null; (exit $__ts_rc)")


def decider(commande: str, tool_input: dict, permission_mode: str | None, cwd: str | None) -> tuple[str | None, str | None]:
    """(commande enveloppée, décision) ; (None, None) = ne rien changer. La décision vaut None ou « allow »."""
    if os.environ.get("TS_BASH_BORNE") != "1":
        return None, None
    if tool_input.get("run_in_background") or not FILTRE.exists() or not peut_envelopper(commande) or not filtre_sain():
        return None, None
    if permission_mode in MODES_SANS_DEMANDE:
        return envelopper(commande), None
    if autorisee_par_regle(commande, regles_autorisees(cwd)):
        return envelopper(commande), "allow"
    return None, None
