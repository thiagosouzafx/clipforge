"""Gera os prompts prontos dos curadores (A, autores, B, C, criativo) para o job atual.

O `next` chama isto na fase de curadoria/revisão: cada prompt sai em <job>/_trabalho/curadoria/prompt-*.md com
caminhos absolutos, briefing e comandos já preenchidos. O agente só dispara um subagente com o conteúdo do arquivo
e salva a resposta no arquivo indicado. Os modelos ficam em clipforge/prompt_templates/*.md.
"""

from __future__ import annotations

import json
from pathlib import Path
from string import Template
from typing import Any

from .jobpaths import launcher, work

TEMPLATES = Path(__file__).resolve().parent / "prompt_templates"
VOICES = {
    "reporter": ("Qual detalhe demonstrável muda o que o público entende?",
                 "uma afirmação, um exemplo concreto e a ressalva relevante."),
    "narrador": ("Em que momento alguém precisou decidir e arcar com a consequência?",
                 "a situação, a virada e o desfecho, com a pausa que dá sentido à reação."),
    "provocador": ("Que fala põe em xeque uma expectativa real do público?",
                   "a expectativa, a frase que a contraria e a explicação do próprio falante."),
}
STYLE_RULES = """- "edit_style": {"style": "<estilo>", "cues": [{"start": s, "end": s, "text": "até 5 palavras"}]}
  OBRIGATÓRIO nos cortes marcados [estilo obrigatório]; ${OPCIONAL}
  Estilos: "virada" (a expectativa se inverte), "evidencia" (um dado, detalhe ou demonstração dá peso),
  "dialogo" (pergunta e resposta, dois lados), "relato" (memória, testemunho), "cadencia" (enumeração, contraste).
  "cues": 1 a 4 frases curtas que aparecem na tela no momento em que são ditas. "start"/"end" em segundos DESDE O
  INÍCIO DO CORTE (= tempo da palavra na fonte menos o início do corte), cada cue com 1 a 2,5 s, sem sobrepor.
"""


def curadoria_dir(job: Path) -> Path:
    d = work(job, "curadoria")
    d.mkdir(parents=True, exist_ok=True)
    return d


def briefing(job: Path) -> dict[str, Any]:
    f = job / "briefing.json"
    return json.loads(f.read_text(encoding="utf-8-sig")) if f.is_file() else {}


def _duracao(b: dict[str, Any]) -> str:
    d = b.get("duracao") or {}
    modo = d.get("modo", "natural")
    if modo == "bounded":
        return f"entre {d.get('min', 20)} e {d.get('max', 75)} segundos (limite rígido)"
    if modo == "preferred":
        return f"perto de {d.get('alvo', 45)} s (entre {d.get('min', 20)} e {d.get('max', 90)} s)"
    return "natural: o tempo que a ideia pede (normalmente 30 a 90 s)"


def base_vars(job: Path) -> dict[str, str]:
    b = briefing(job)
    q = b.get("quantidade")
    return {
        "CF": launcher(), "JOB": job.as_posix(), "MAP": (job / "map.md").as_posix(),
        "TRANSCRIPT": (job / "transcript.json").as_posix(),
        "OBJETIVO": b.get("objetivo") or "cortes para redes sociais",
        "PUBLICO": b.get("publico") or "público geral do canal",
        "QUANTIDADE": f"{q} cortes" if q else "não definida (use a referência de ~10 por hora)",
        "DURACAO": _duracao(b), "OBS": b.get("observacoes") or "nenhuma",
        "MODELO_HOOK": b.get("modelo_hook") or "minimal", "ROTULO": b.get("rotulo") or "(nenhum)",
    }


def render(job: Path, template: str, out_name: str, **extra: str) -> Path:
    text = Template((TEMPLATES / template).read_text(encoding="utf-8")).safe_substitute({**base_vars(job), **extra})
    out = curadoria_dir(job) / out_name
    out.write_text(text, encoding="utf-8")
    return out


def discovery(job: Path) -> list[dict[str, str]]:
    """Prompts de A + 3 autores (rodam em paralelo)."""
    d = curadoria_dir(job)
    jobs = [{"papel": "A", "prompt": render(job, "A.md", "prompt-A.md").as_posix(),
             "salvar_resposta_em": (d / "A.json").as_posix()}]
    for voice, (question, proof) in VOICES.items():
        p = render(job, "autor.md", f"prompt-autor-{voice}.md", VOZ=voice, PERGUNTA=question, PROVA=proof)
        jobs.append({"papel": f"autor {voice}", "prompt": p.as_posix(),
                     "salvar_resposta_em": (d / f"autor-{voice}.json").as_posix()})
    return jobs


def reviewer(job: Path, role: str, clips: list[dict[str, Any]], notes: dict[str, str]) -> dict[str, str]:
    from .evidence import packets

    d = curadoria_dir(job)
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8-sig"))
    transcript = json.loads((job / "transcript.json").read_text(encoding="utf-8-sig"))
    pack = packets(plan, transcript, [c["id"] for c in clips], 30)
    pack_path = d / f"pacote-{role}.json"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False, indent=1), encoding="utf-8")
    revisar = ""
    if notes:
        lines = "\n".join(f"- {cid}: {n}" for cid, n in notes.items())
        revisar = ("\nVocê já pediu revisão destes cortes; a sua nota anterior está abaixo. Agora responda só "
                   f"\"passa\" (com bordas novas, se preciso) ou \"rejeitar\":\n{lines}\n")
    p = render(job, f"{role}.md", f"prompt-{role}.md", PACK=pack_path.as_posix(), REVISAR=revisar)
    return {"papel": role, "prompt": p.as_posix(), "salvar_resposta_em": (d / f"{role}.json").as_posix()}


def creative(job: Path, clips: list[dict[str, Any]], errors: dict[str, list[str]]) -> dict[str, str]:
    b = briefing(job)
    edicao = b.get("edicao", "natural")
    need_style = []
    rows = []
    for c in clips:
        tags = []
        if c.get("highlight"):
            tags.append(f"destaque {c['highlight']['voice']}")
        if c.get("highlight") or edicao == "dinamico":
            tags.append("estilo obrigatório")
            need_style.append(c["id"])
        s, e = float(c["source_start_seconds"]), float(c["source_end_seconds"])
        rows.append(f"- {c['id']} [{', '.join(tags) or 'comum'}] fonte {s:.1f}–{e:.1f} ({e - s:.0f} s) · "
                    f"{c.get('title', '')} · {c.get('central_idea', '')}")
    has_style = bool(need_style) or edicao == "misto"
    opcional = ("nos outros, use só se um gesto, resposta, exemplo ou virada justificar."
                if edicao == "misto" else "nos outros, NÃO use.")
    err = ""
    if errors:
        err = "\nA tentativa anterior foi recusada pelo validador. Corrija exatamente isto:\n" + "\n".join(
            f"- {cid}: {'; '.join(e)}" for cid, e in errors.items()) + "\n"
    d = curadoria_dir(job)
    p = render(job, "criativo.md", "prompt-criativo.md", CORTES="\n".join(rows), ERROS=err,
               ESTILO_TITULO=" e o estilo de edição" if has_style else "",
               ESTILO_REGRAS=Template(STYLE_RULES).safe_substitute(OPCIONAL=opcional) if has_style else "",
               ESTILO_EXEMPLO=(',\n   "edit_style": {"style": "virada", "cues": [{"start": 4.2, "end": 5.6, '
                               '"text": "EU IA DESISTIR"}]}') if has_style else "")
    return {"papel": "criativo", "prompt": p.as_posix(), "salvar_resposta_em": (d / "criativo.json").as_posix()}
