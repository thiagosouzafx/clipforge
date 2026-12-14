"""Qual nível de modelo cada tarefa da curadoria usa. O usuário escolhe; vale para esta máquina.

    clipforge modelos                                   # mostra a configuração atual
    clipforge modelos --perfil economico                # economico | equilibrado | maximo
    clipforge modelos --papel descoberta=forte          # muda uma tarefa só (repita para outras)
    clipforge modelos --nome forte=opus --ferramenta claude-code   # nome do modelo em cada IDE

Os níveis (forte, medio, leve) não citam fabricante: cada IDE tem os seus modelos. O nome só é gravado quando o
usuário quer fixar um. Arquivo: ~/.clipforge/modelos.json. O briefing de um job pode sobrescrever ("modelos").
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import unicodedata
from pathlib import Path
from typing import Any

from .runtime import read_json, write_json

PAPEIS = {"descoberta": "achar os cortes (lê o vídeo inteiro; é onde o modelo mais pesa)",
          "autores": "escolher os 3 destaques",
          "revisao": "revisar os cortes (B e C)",
          "criativo": "hook, ênfases, capa e textos"}
NIVEIS = ("forte", "medio", "leve")
PADRAO = "equilibrado"
PERFIS = {
    "economico": {"descoberta": "medio", "autores": "medio", "revisao": "leve", "criativo": "leve"},
    "equilibrado": {"descoberta": "medio", "autores": "medio", "revisao": "medio", "criativo": "medio"},
    "maximo": {"descoberta": "forte", "autores": "forte", "revisao": "medio", "criativo": "medio"},
}
FERRAMENTAS = ("claude-code", "codex", "cursor", "antigravity", "outra")
# Só entram nomes estáveis (apelidos, não versões). No Codex e no Cursor o agente escolhe pelo nível, ou usa o nome que
# o usuário gravou. No Antigravity o modelo é fixo no arquivo do agente: "pro" = agente clipforge-curator-forte.
NOMES_PADRAO = {"claude-code": {"forte": "opus", "medio": "sonnet", "leve": "haiku"},
                "antigravity": {"forte": "pro", "medio": "flash", "leve": "flash"}}


def arquivo() -> Path:
    return Path.home() / ".clipforge" / "modelos.json"


def plain(text: Any) -> str:
    """'Econômico' → 'economico'."""
    return unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode().strip().lower()


def ferramenta() -> str | None:
    """IDE/CLI em uso, quando dá para saber pelo ambiente. CLIPFORGE_FERRAMENTA força um valor."""
    forced = plain(os.environ.get("CLIPFORGE_FERRAMENTA", ""))
    if forced:
        return forced
    if os.environ.get("CLAUDECODE"):
        return "claude-code"
    for prefix, name in (("CODEX_", "codex"), ("CURSOR_", "cursor"), ("ANTIGRAVITY_", "antigravity")):
        if any(k.startswith(prefix) for k in os.environ):
            return name
    return None


def errors_in(choice: Any) -> list[str]:
    """Valida {"perfil": ..., "<tarefa>": "<nível>"} (o formato do briefing e das opções)."""
    if not isinstance(choice, dict):
        return ["'modelos' deve ser um objeto, ex.: {\"descoberta\": \"forte\"}"]
    out = []
    for k, v in choice.items():
        if plain(k) == "perfil":
            if plain(v) not in PERFIS:
                out.append(f"perfil '{v}' não existe (use {', '.join(PERFIS)})")
        elif plain(k) not in PAPEIS:
            out.append(f"tarefa '{k}' não existe (use {', '.join(PAPEIS)})")
        elif plain(v) not in NIVEIS:
            out.append(f"nível '{v}' não existe (use {', '.join(NIVEIS)})")
    return out


def load() -> dict[str, Any]:
    try:
        data = read_json(arquivo())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def apply_choice(levels: dict[str, str], choice: Any) -> dict[str, str]:
    """Aplica uma escolha por cima de outra. Perfil troca tudo; tarefa troca só ela. Valor inválido é ignorado."""
    clean = {plain(k): plain(v) for k, v in choice.items()} if isinstance(choice, dict) else {}
    if clean.get("perfil") in PERFIS:
        levels = dict(PERFIS[clean["perfil"]])
    return {**levels, **{k: v for k, v in clean.items() if k in PAPEIS and v in NIVEIS}}


def names(config: dict[str, Any], tool: str | None) -> dict[str, str]:
    """Nome do modelo por nível. `nomes` aceita {"forte": ...} (vale em todas) e {"codex": {"forte": ...}}."""
    saved = config.get("nomes")
    saved = saved if isinstance(saved, dict) else {}
    generic = {k: v for k, v in saved.items() if k in NIVEIS and isinstance(v, str)}
    own = saved.get(tool or "")
    return {**NOMES_PADRAO.get(tool or "", {}), **generic, **(own if isinstance(own, dict) else {})}


def resolve(briefing: dict[str, Any] | None = None) -> dict[str, dict[str, str]]:
    """{tarefa: {"nivel": ..., "nome": ...}}: perfil da máquina → ajustes da máquina → briefing do job."""
    config = load()
    levels = apply_choice(dict(PERFIS[PADRAO]), {"perfil": config.get("perfil", PADRAO)})
    levels = apply_choice(levels, config.get("papeis"))
    levels = apply_choice(levels, (briefing or {}).get("modelos"))
    known = names(config, ferramenta())
    return {role: {"nivel": lv, **({"nome": known[lv]} if known.get(lv) else {})} for role, lv in levels.items()}


def _pairs(values: list[str]) -> dict[str, str]:
    out = {}
    for v in values:
        key, sep, value = v.partition("=")
        if not sep or not value.strip():
            raise ValueError(f"'{v}': use chave=valor")
        out[plain(key)] = value.strip()
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="clipforge modelos", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--perfil", help="economico | equilibrado | maximo (zera os ajustes por tarefa)")
    ap.add_argument("--papel", action="append", default=[], metavar="TAREFA=NIVEL")
    ap.add_argument("--nome", action="append", default=[], metavar="NIVEL=MODELO")
    ap.add_argument("--ferramenta", help=f"a IDE do --nome: {', '.join(FERRAMENTAS)} (padrão: a detectada)")
    a = ap.parse_args(argv)
    try:
        roles, named = _pairs(a.papel), _pairs(a.nome)
    except ValueError as err:
        print(json.dumps({"ok": False, "errors": [str(err)]}, ensure_ascii=False))
        return 1
    tool = plain(a.ferramenta) if a.ferramenta else ferramenta()
    errs = errors_in({**({"perfil": a.perfil} if a.perfil else {}), **{k: v for k, v in roles.items() if k != "perfil"}})
    if "perfil" in roles:
        errs.append("para trocar o perfil use --perfil")
    errs += [f"nível '{k}' não existe (use {', '.join(NIVEIS)})" for k in named if k not in NIVEIS]
    if a.ferramenta and tool not in FERRAMENTAS:
        errs.append(f"ferramenta '{a.ferramenta}' não existe (use {', '.join(FERRAMENTAS)})")
    if named and not tool:
        errs.append("não sei em qual IDE estou: acrescente --ferramenta")
    if errs:
        print(json.dumps({"ok": False, "errors": errs}, ensure_ascii=False, indent=1))
        return 1
    config = load()
    if a.perfil:
        config["perfil"], config["papeis"] = plain(a.perfil), {}
    if roles:
        old = config.get("papeis") if isinstance(config.get("papeis"), dict) else {}
        config["papeis"] = {**old, **{k: plain(v) for k, v in roles.items()}}
    if named:
        saved = config.get("nomes") if isinstance(config.get("nomes"), dict) else {}
        own = saved.get(tool) if isinstance(saved.get(tool), dict) else {}
        config["nomes"] = {**saved, tool: {**own, **named}}
    if a.perfil or roles or named:
        config.setdefault("perfil", PADRAO)
        config.setdefault("papeis", {})
        write_json(arquivo(), config)
    print(json.dumps({"ok": True, "configurado": arquivo().is_file(), "perfil": config.get("perfil", PADRAO),
                      "ferramenta": ferramenta(),
                      "tarefas": {r: {**m, "o_que_faz": PAPEIS[r]} for r, m in resolve().items()},
                      "perfis": PERFIS}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
