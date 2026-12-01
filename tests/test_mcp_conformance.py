"""Conformite MCP : schemas d'outils (#120) et erreurs d'appel (#117).

Les deux se verifient au niveau protocole (stdio), pas par appel de fonction :
c'est ce que voit le client.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

import pytest

_COMBINATEURS = ("anyOf", "oneOf", "allOf")


def _tous_les_outils():
    """Tous les outils enregistres, quel que soit le profil actif : `TOOLS`
    peut etre filtre (profil, rechargement d'un autre test)."""
    from token_savior.server import _description_for, _schema_for
    from token_savior.tool_schemas import TOOL_SCHEMAS

    out = []
    for nom, spec in TOOL_SCHEMAS.items():
        schema = _schema_for(spec, nom)
        out.append((nom, schema, _description_for(nom, spec["description"], schema)))
    return out


# --------------------------------------------------------------------------
# #120 : aucun schema d'outil ne porte de combinateur a la racine
# --------------------------------------------------------------------------

def test_aucun_outil_n_a_de_combinateur_a_la_racine() -> None:
    """L'API Anthropic refuse anyOf/oneOf/allOf a la racine d'un input_schema ;
    les clients masquent alors l'outil sans rien dire (#120)."""
    from token_savior.server import TOOLS

    outils = _tous_les_outils() + [(t.name, t.inputSchema, t.description) for t in TOOLS]
    assert len(outils) > 50
    for nom, schema, _ in outils:
        assert isinstance(schema, dict), nom
        assert schema.get("type") == "object", nom
        assert isinstance(schema.get("properties", {}), dict), nom
        for cle in _COMBINATEURS:
            assert cle not in schema, f"{nom}: {cle} a la racine"
        requis = schema.get("required", [])
        assert isinstance(requis, list), nom
        assert set(requis) <= set(schema.get("properties", {})), nom


def test_list_tools_n_annonce_aucun_combinateur_a_la_racine() -> None:
    from token_savior.server import list_tools

    outils = asyncio.run(list_tools())
    assert outils
    for outil in outils:
        schema = getattr(outil, "inputSchema", None) or outil.input_schema  # SDK 1.x / 2.x
        for cle in _COMBINATEURS:
            assert cle not in schema, f"{outil.name}: {cle}"


def test_les_alias_restent_declares_et_le_canonique_obligatoire() -> None:
    from token_savior.server import _ARG_ALIASES

    par_nom = {n: sc for n, sc, _ in _tous_les_outils()}
    for nom, table in _ARG_ALIASES.items():
        schema = par_nom[nom]
        requis = schema.get("required", [])
        for alias, canonique in table.items():
            if canonique in schema["properties"] and alias not in schema["properties"]:
                pytest.fail(f"{nom}: alias {alias} non declare")
            assert alias not in requis, f"{nom}: alias {alias} obligatoire"


def test_la_contrainte_d_entree_reste_dans_la_description() -> None:
    par_nom = {n: d for n, _, d in _tous_les_outils()}
    d = par_nom["search_codebase"]
    assert d.startswith("Input constraint: Provide parameters for at least one of:")
    assert "(pattern)" in d and "(query)" in d
    # un outil sans alias sur un argument obligatoire n'en recoit pas
    assert "Input constraint" not in par_nom["list_projects"]


def test_un_alias_est_traduit_avant_la_validation() -> None:
    from token_savior.server import ToolCallError, _valider_arguments

    assert _valider_arguments("search_codebase", {"query": "x"}) == {"pattern": "x"}
    assert _valider_arguments("search_codebase", {"pattern": "bon", "query": "a"})["pattern"] == "bon"
    with pytest.raises(ToolCallError, match="pattern"):
        _valider_arguments("search_codebase", {})
    with pytest.raises(ToolCallError, match="validation"):
        _valider_arguments("search_codebase", {"query": 12})


# --------------------------------------------------------------------------
# #120 : validation faite apres la traduction des alias (isError au protocole)
# --------------------------------------------------------------------------

class _Stdio:
    def __init__(self, racine: str, version: str):
        env = dict(os.environ, WORKSPACE_ROOTS=racine, TOKEN_SAVIOR_PROFILE="full",
                   TOKEN_SAVIOR_NO_WARMUP="1")
        env.pop("TOKEN_SAVIOR_AUTODISCOVER", None)
        self.p = subprocess.Popen(
            [sys.executable, "-m", "token_savior.server"], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env,
            bufsize=1, cwd=racine)
        self.i = 0
        r = self.rpc("initialize", {"protocolVersion": version, "capabilities": {},
                                    "clientInfo": {"name": "t", "version": "1"}})
        self.initialisation = r
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0",
                                       "method": "notifications/initialized"}) + "\n")
        self.p.stdin.flush()

    def rpc(self, methode: str, params: dict) -> dict:
        self.i += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.i, "method": methode,
                                       "params": params}) + "\n")
        self.p.stdin.flush()
        for _ in range(2000):
            ligne = self.p.stdout.readline()
            if not ligne:
                break
            try:
                d = json.loads(ligne)
            except ValueError:
                continue
            if d.get("id") == self.i:
                return d
        raise AssertionError("pas de reponse")

    def stop(self) -> None:
        self.p.kill()


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    racine = tmp_path_factory.mktemp("conf")
    (racine / "m.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    c = _Stdio(str(racine), "2025-11-25")
    yield c
    c.stop()


def test_argument_obligatoire_absent_est_une_erreur_au_protocole(client) -> None:
    r = client.rpc("tools/call", {"name": "search_codebase", "arguments": {}})
    assert r["result"]["isError"] is True
    assert "pattern" in r["result"]["content"][0]["text"]


def test_un_alias_traverse_le_protocole_sans_erreur(client) -> None:
    r = client.rpc("tools/call", {"name": "search_codebase", "arguments": {"query": "def f"}})
    assert r["result"].get("isError") in (False, None)


def test_un_outil_valide_n_est_pas_en_erreur(client) -> None:
    r = client.rpc("tools/call", {"name": "list_projects", "arguments": {}})
    assert r["result"].get("isError") in (False, None)


def test_tools_list_sans_combinateur_a_la_racine_via_protocole(client) -> None:
    outils = client.rpc("tools/list", {})["result"]["tools"]
    assert outils
    for o in outils:
        for cle in _COMBINATEURS:
            assert cle not in o["inputSchema"], f"{o['name']}: {cle}"


# --------------------------------------------------------------------------
# #117 : un outil inconnu est une erreur (isError: true), MCP 2025-11-25
# --------------------------------------------------------------------------

def test_outil_inconnu_est_une_erreur_au_protocole(client) -> None:
    r = client.rpc("tools/call", {"name": "__mcp_spec_test_nonexistent_tool__", "arguments": {}})
    resultat = r.get("result")
    if resultat is None:  # une erreur JSON-RPC est aussi conforme
        assert "error" in r
        return
    assert resultat["isError"] is True
    assert "unknown tool" in resultat["content"][0]["text"]


def test_outil_inconnu_leve_avant_toute_resolution_de_projet() -> None:
    """Sans projet enregistre, l'erreur doit rester « unknown tool », pas un
    message de projet absent rendu comme un resultat."""
    from token_savior.server import ToolCallError, call_tool

    with pytest.raises(ToolCallError, match="unknown tool 'zz_n_existe_pas'"):
        asyncio.run(call_tool("zz_n_existe_pas", {}))


def test_outil_inconnu_via_ts_extended_est_une_erreur() -> None:
    from token_savior.server import ToolCallError, _dispatch_tool

    with pytest.raises(ToolCallError, match="unknown tool"):
        _dispatch_tool("zz_n_existe_pas", {}, "")


@pytest.mark.skipif(
    __import__("token_savior.server", fromlist=["x"])._sdk_mcp_majeur() < 2,
    reason="SDK MCP 1.x : l'enveloppe est faite par le decorateur du SDK",
)
def test_chemin_sdk2_marque_l_outil_inconnu_en_erreur() -> None:
    from mcp import Client

    from token_savior.server import _serveur_sdk2

    async def scenario():
        async with Client(_serveur_sdk2(), mode="legacy") as c:
            return await c.call_tool("zz_n_existe_pas", {})

    r = asyncio.run(scenario())
    assert r.is_error is True
