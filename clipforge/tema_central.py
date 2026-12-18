"""Tema central do vídeo inteiro: 3 sugestões de até 4 palavras para o título do vídeo principal.

Sai na mesma chamada do criativo (sem custo extra de IA): o 1º lote recebe a lista de todos os cortes e devolve,
além dos cortes, um item {"id": "_video", "temas_video": ["...", "...", "..."]}. Fica em <job>/tema-central.json
e no topo dos textos-para-postagem*.txt. Resposta fora da regra vira aviso, nunca erro: o lote segue.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ID = "_video"
COUNT = 3
MAX_WORDS = 4


def path(job: Path) -> Path:
    return Path(job) / "tema-central.json"


def clean(raw: Any) -> tuple[list[str], list[str]]:
    """(temas válidos, avisos). Válido: texto de 1 a 4 palavras, sem repetir; o ideal são exatamente 3."""
    avisos: list[str] = []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return [], ["tema central: esperava uma lista de 3 sugestões"]
    temas: list[str] = []
    for item in raw:
        t = " ".join(str(item or "").split()).strip(" .")
        if not t:
            continue
        n = len(t.split())
        if n > MAX_WORDS:
            avisos.append(f"tema central: '{t}' tem {n} palavras (máximo {MAX_WORDS}); ficou de fora")
            continue
        if t.casefold() not in [x.casefold() for x in temas]:
            temas.append(t)
    if len(temas) > COUNT:
        avisos.append(f"tema central: vieram {len(temas)} sugestões; fiquei com as {COUNT} primeiras")
        temas = temas[:COUNT]
    elif len(temas) < COUNT:
        avisos.append(f"tema central: vieram {len(temas)} sugestões válidas (o pedido é {COUNT})")
    return temas, avisos


def load(job: Path) -> list[str]:
    f = path(job)
    if not f.is_file():
        return []
    try:
        data = json.loads(f.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    return [str(t) for t in (data.get("temas") or []) if str(t).strip()]


def needed(job: Path) -> bool:
    """Pedir ao criativo só enquanto o job não tem as 3 sugestões."""
    return len(load(job)) < COUNT


def save(job: Path, raw: Any) -> list[str]:
    """Grava as sugestões válidas (se houver) e devolve os avisos. Uma resposta pior não apaga a anterior."""
    temas, avisos = clean(raw)
    if temas and len(temas) >= len(load(job)):
        path(job).write_text(json.dumps({"temas": temas}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return avisos


def split(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Any]:
    """Separa o item do vídeo (id "_video") dos itens de corte. Devolve (cortes, temas brutos ou None)."""
    raw = None
    rest = []
    for it in items:
        if isinstance(it, dict) and it.get("id") == ID:
            raw = it.get("temas_video", it.get("temas"))
        else:
            rest.append(it)
    return rest, raw


def block(job: Path) -> str | None:
    """Bloco legível para o topo dos textos de postagem (None se ainda não há sugestões)."""
    temas = load(job)
    if not temas:
        return None
    lines = "\n".join(f"{i}. {t}" for i, t in enumerate(temas, 1))
    return f"Tema central do vídeo (sugestões para o título do vídeo principal):\n{lines}"
