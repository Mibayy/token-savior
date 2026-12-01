"""Filtre de sortie Bash posé AVANT exécution par ``token_savior.bash_rewriter.borne`` (voir ce module).

Lit la sortie de la commande sur stdin, en flux : le début passe tout de suite (si la commande est coupée par le
délai de Claude Code, ce début reste visible) ; à la fin, si la sortie dépasse la borne, n'affiche que les lignes
d'erreur du milieu et la fin, range la sortie complète dans les captures et note la mesure dans
``~/.local/state/token-savior/borne.jsonl``. Ne doit jamais rien perdre : en cas d'erreur, tout part brut.
Usage interne : python borne_sortie.py <commande en base64>
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from pathlib import Path


def _entier(nom: str, defaut: int) -> int:
    try:
        return max(200, int(os.environ.get(nom, defaut)))
    except (TypeError, ValueError):
        return defaut


MAX = _entier("TS_BASH_BORNE_MAX", 6000)
TETE = _entier("TS_BASH_BORNE_TETE", 3000)
QUEUE = _entier("TS_BASH_BORNE_QUEUE", 1500)
LIGNES_ERREUR = 15
RE_ERREUR = re.compile(rb"(?i)(error|erreur|exception|traceback|fatal|fail|\xc3\xa9chec|echec|denied|refus|warning|assert)")
MARQUE = "[token-savior:borne]"


def main() -> None:
    donnees, affiche = bytearray(), [0]
    try:
        _main(donnees, affiche)
    except BaseException as e:   # jamais de perte, même sur une erreur imprévue
        try:
            sys.stdout.buffer.write(bytes(donnees[affiche[0]:]))
            reste = sys.stdin.buffer.read()
            sys.stdout.buffer.write(reste)
            sys.stdout.buffer.flush()
            sys.stderr.write(f"[ts-borne] filtre en échec ({e!r}), sortie brute\n")
        except Exception:
            pass


def _main(donnees: bytearray, affiche_ref: list) -> None:
    commande = ""
    try:
        commande = base64.b64decode(sys.argv[1]).decode("utf-8", "replace") if len(sys.argv) > 1 else ""
    except Exception:
        pass
    sortie = sys.stdout.buffer
    affiche = 0
    fd = sys.stdin.fileno()
    while True:
        bloc = os.read(fd, 65536)
        if not bloc:
            break
        donnees += bloc
        if affiche < TETE:
            # le début en direct, coupé à une fin de ligne quand on franchit la tête
            fin = min(len(donnees), TETE)
            if fin < len(donnees):
                nl = donnees.rfind(b"\n", affiche, fin)
                fin = nl + 1 if nl >= affiche else fin
            if fin > affiche:
                sortie.write(donnees[affiche:fin])
                sortie.flush()
                affiche = fin
                affiche_ref[0] = affiche
    total = len(donnees)
    if total <= MAX or total - affiche <= QUEUE + 400:
        sortie.write(donnees[affiche:])
        sortie.flush()
        return
    try:
        reste = bytes(donnees[affiche:])
        debut_queue = len(reste) - QUEUE
        nl = reste.find(b"\n", debut_queue)
        debut_queue = nl + 1 if 0 <= nl < len(reste) - 1 else debut_queue
        milieu, queue = reste[:debut_queue], reste[debut_queue:]
        erreurs = [l[:300] for l in milieu.split(b"\n") if RE_ERREUR.search(l)][:LIGNES_ERREUR]
        uri = None
        try:
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
            from token_savior.memory import tool_capture
            r = tool_capture.capture_put(tool_name="Bash", output=donnees.decode("utf-8", "replace"),
                                         args_summary=json.dumps({"command": commande[:300]}),
                                         project_root=os.getcwd(), meta={"hook": "PreToolUse", "mode": "borne"})
            uri = r.get("uri")
        except Exception as e:
            sys.stderr.write(f"[ts-borne] capture impossible : {e}\n")
        lignes_masquees = milieu.count(b"\n")
        note = (f"\n… {MARQUE} {lignes_masquees} lignes ({len(milieu) // 1024} Ko) masquées sur {total // 1024} Ko"
                + (f" — sortie complète : {uri} (capture_get / capture_search)" if uri else " — capture indisponible")
                + " ; « # ts:brut » dans la commande pour la sortie brute.\n")
        sortie.write(note.encode("utf-8"))
        if erreurs:
            sortie.write(b"  lignes d'erreur du milieu :\n")
            for l in erreurs:
                sortie.write(b"  \xe2\x8b\xae " + l.rstrip(b"\r") + b"\n")
        sortie.write(b"\xe2\x80\xa6\n" + queue)
        sortie.flush()
        montre = affiche + len(note.encode()) + sum(len(l) + 6 for l in erreurs) + len(queue)
        try:
            d = Path.home() / ".local" / "state" / "token-savior"
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "borne.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": int(time.time()), "octets": total, "montres": montre, "uri": uri,
                                    "commande": commande.split()[0][:40] if commande.split() else ""}) + "\n")
        except Exception:
            pass
    except Exception as e:
        # jamais de perte : tout ce qui n'est pas encore affiché part brut
        sys.stderr.write(f"[ts-borne] filtre en échec ({e}), sortie brute\n")
        sortie.write(donnees[affiche:])
        sortie.flush()


if __name__ == "__main__":
    main()
