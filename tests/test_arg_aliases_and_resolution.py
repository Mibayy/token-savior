"""Ne jamais refuser ce qu'on peut resoudre.

Deux familles d'echecs mesurees en rejouant 100 appels reels de sessions
enregistrees. Les deux etaient classees « pas des defauts » a la premiere
lecture, et les deux en sont.

**Noms d'arguments.** 9 appels sur 295 utilisaient un nom inexistant, et chacun
etait le nom employe par un outil VOISIN pour la meme chose : `query` vient de
`ts_search`, `source` de `replace_symbol_source`. Le meme concept portait trois
noms selon l'outil (`name` / `project` / `symbol_name`), donc l'appelant
devinait. Une devinette ratee coute un aller-retour complet.

**Resolution de projet.** `scribe-transcription` ne trouvait jamais le projet
`scribe` : le flou ne cherchait que le hint DANS le nom, jamais l'inverse. Et
un chemin reel non enregistre etait refuse alors qu'on savait quoi faire.
"""
from __future__ import annotations

import os

import pytest

from token_savior.server import _normalize_arguments
from token_savior.slot_manager import SlotManager

# --- Alias d'arguments ----------------------------------------------------- #

@pytest.mark.parametrize("outil,donne,attendu", [
    ("search_codebase", {"query": "def foo"}, {"pattern": "def foo"}),
    ("search_codebase", {"q": "x"}, {"pattern": "x"}),
    ("insert_near_symbol", {"source": "code"}, {"content": "code"}),
    ("insert_near_symbol", {"new_source": "code"}, {"content": "code"}),
    ("replace_symbol_source", {"content": "code"}, {"new_source": "code"}),
    ("switch_project", {"project": "p"}, {"name": "p"}),
    ("set_project_root", {"project": "/x"}, {"path": "/x"}),
    ("get_function_source", {"symbol_name": "f"}, {"name": "f"}),
    ("get_full_context", {"symbol": "f"}, {"name": "f"}),
    ("ts_search", {"pattern": "x"}, {"query": "x"}),
    ("ts_execute", {"code": "return 1;"}, {"script": "return 1;"}),
    ("find_symbol", {"query": "f"}, {"name": "f"}),
])
def test_traduit_les_alias_reellement_observes(outil, donne, attendu) -> None:
    assert _normalize_arguments(outil, donne) == attendu


def test_le_nom_canonique_l_emporte_sur_l_alias() -> None:
    """Si l'appelant fournit les deux, on ne doit pas ecraser le bon."""
    out = _normalize_arguments("search_codebase", {"pattern": "bon", "query": "alias"})
    assert out["pattern"] == "bon"


def test_n_invente_rien_pour_un_outil_sans_table() -> None:
    args = {"foo": 1}
    assert _normalize_arguments("get_git_status", args) == args


def test_ne_mute_pas_l_appelant() -> None:
    args = {"query": "x"}
    _normalize_arguments("search_codebase", args)
    assert args == {"query": "x"}, "l'argument d'origine doit rester intact"


@pytest.mark.parametrize("args", [None, "pas un dict", 42])
def test_tolere_une_entree_malformee(args) -> None:
    assert _normalize_arguments("search_codebase", args) == args


# --- Resolution de projet -------------------------------------------------- #

def _mgr(tmp_path, *noms):
    m = SlotManager(cache_version=1)
    roots = []
    for n in noms:
        d = tmp_path / n
        d.mkdir(parents=True, exist_ok=True)
        (d / "a.py").write_text("x = 1\n", encoding="utf-8")
        roots.append(str(d))
    m.register_roots(roots)
    return m


def test_un_hint_plus_long_que_le_nom_du_projet(tmp_path) -> None:
    """Le cas mesure : `scribe-transcription` doit trouver `scribe`."""
    m = _mgr(tmp_path, "scribe", "intel")
    slot, err = m.resolve("scribe-transcription")
    assert err == "", err
    assert slot.root.endswith("scribe")


def test_le_nom_le_plus_long_gagne(tmp_path) -> None:
    """`api` ne doit pas rafler ce qui appartient a `api-client`."""
    m = _mgr(tmp_path, "api-client", "apix")
    slot, err = m.resolve("mon-api-client-v2")
    assert err == ""
    assert slot.root.endswith("api-client")


def test_les_noms_trop_courts_ne_matchent_pas_a_l_envers(tmp_path) -> None:
    """Un projet nomme `ui` matcherait la moitie des phrases."""
    m = _mgr(tmp_path, "ui", "core")
    _, err = m.resolve("construire-ui-et-autre-chose")
    assert err != "", "un nom de 2 lettres ne doit pas capturer par inclusion"


def test_un_chemin_reel_non_enregistre_est_rattache(tmp_path) -> None:
    """Refuser ici envoyait vers set_project_root sans raison : on connait le
    chemin, il existe, et l'enregistrer est exactement ce qui etait voulu."""
    m = _mgr(tmp_path, "connu")
    neuf = tmp_path / "jamais-vu"
    neuf.mkdir()
    (neuf / "b.py").write_text("y = 2\n", encoding="utf-8")
    slot, err = m.resolve(str(neuf))
    assert err == "", err
    assert slot.root == str(neuf)


def test_un_chemin_inexistant_reste_une_erreur_utile(tmp_path) -> None:
    m = _mgr(tmp_path, "connu")
    _, err = m.resolve("/chemin/qui/n/existe/pas")
    assert "not found" in err
    assert "connu" in err, "l'erreur doit lister ce qui existe"


# --- Routage par argument de chemin (agents paralleles, worktrees) --------- #
#
# Plusieurs agents, un seul serveur, active_root partage : le seul signal
# par appel qui ne se fait pas voler est un chemin ABSOLU dans les arguments.
# Il route l'appel vers l'arbre qui le possede (racine a marqueur la plus
# proche : un worktree imbrique gagne sur le checkout parent) sans jamais
# toucher au defaut partage.

def _depot_avec_worktree(tmp_path):
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / ".git").mkdir()
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    wt = repo / ".claude" / "worktrees" / "fix-98"
    (wt / "src").mkdir(parents=True)
    (wt / ".git").write_text("gitdir: ../../../.git/worktrees/fix-98\n")
    return str(repo), str(wt)


def test_implicit_project_path_ne_lit_que_l_absolu() -> None:
    from token_savior.server import _implicit_project_path

    assert _implicit_project_path({"file_path": "/abs/x.py"}) == "/abs/x.py"
    assert _implicit_project_path({"path": "/abs/y"}) == "/abs/y"
    assert _implicit_project_path({"file_path": "rel/x.py"}) is None
    assert _implicit_project_path({"name": "foo"}) is None


def test_un_chemin_absolu_route_l_appel_sans_toucher_l_actif(tmp_path, monkeypatch) -> None:
    import token_savior.server as srv
    from token_savior import server_state as s

    repo, wt = _depot_avec_worktree(tmp_path)
    m = SlotManager(cache_version=1)
    m.register_roots([repo])
    m.active_root = repo
    monkeypatch.setattr(s, "_slot_mgr", m)

    srv._dispatch_tool("get_git_status", {"file_path": os.path.join(wt, "src", "x.py")}, "")

    assert wt in m.projects, "le worktree du chemin doit obtenir son slot"
    assert m.active_root == repo, (
        "le routage implicite ne doit jamais deplacer le defaut partage : "
        "c'est la course entre agents paralleles"
    )


def test_ts_sticky_active_gele_la_promotion(tmp_path, monkeypatch) -> None:
    import token_savior.server as srv
    from token_savior import server_state as s

    repo, wt = _depot_avec_worktree(tmp_path)
    m = SlotManager(cache_version=1)
    m.register_roots([repo, wt])
    m.active_root = repo
    monkeypatch.setattr(s, "_slot_mgr", m)

    monkeypatch.setattr(s, "_STICKY_ACTIVE", True)
    srv._dispatch_tool("get_git_status", {"project": wt}, "")
    assert m.active_root == repo, "hint explicite servi, mais defaut partage gele"

    monkeypatch.setattr(s, "_STICKY_ACTIVE", False)
    srv._dispatch_tool("get_git_status", {"project": wt}, "")
    assert m.active_root == wt, "sans le gel, la promotion historique demeure"


def test_l_ambiguite_reste_refusee(tmp_path) -> None:
    """Basculer en silence vers le mauvais projet coute plus cher qu'un refus."""
    m = _mgr(tmp_path, "app-front", "app-back")
    _, err = m.resolve("app")
    assert err != ""
    assert "Multiple" in err or "Did you mean" in err


def test_le_schema_de_ts_execute_accepte_code() -> None:
    """Sans l'alias dans le schema, la validation du SDK refuse l'appel avant
    que la traduction ne tourne (06/10/2026 : 8 echecs sur 30 jours)."""
    from token_savior.server import TOOLS
    schema = next(t.inputSchema for t in TOOLS if t.name == "ts_execute")
    assert "code" in schema["properties"]
    assert "anyOf" not in schema and "script" in schema["required"]


def test_une_seule_table_d_alias() -> None:
    """Deux tables homonymes avaient diverge : le schema lisait la premiere,
    la traduction la seconde."""
    import inspect

    import token_savior.server as srv
    assert inspect.getsource(srv).count("_ARG_ALIASES: dict") == 1
