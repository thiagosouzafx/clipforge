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

from . import descoberta
from .jobpaths import arg, launcher, work

TEMPLATES = Path(__file__).resolve().parent / "prompt_templates"
VOICES = {
    "reporter": ("Qual detalhe demonstrável muda o que o público entende?",
                 "uma afirmação, um exemplo concreto e a ressalva relevante."),
    "narrador": ("Em que momento alguém precisou decidir e arcar com a consequência?",
                 "a situação, a virada e o desfecho, com a pausa que dá sentido à reação."),
    "provocador": ("Que fala põe em xeque uma expectativa real do público?",
                   "a expectativa, a frase que a contraria e a explicação do próprio falante."),
}
IMAGE_RULES = """- "images": de 0 a 3 momentos de imagem na tela dividida (a imagem ocupa metade da tela por alguns segundos).
  Proponha SÓ onde a fala cita algo concreto e visual: um lugar, uma pessoa conhecida, um objeto, um evento, um dado
  ou uma passagem bíblica. Na maioria dos cortes a resposta certa é nenhuma: use [] quando nada pedir imagem. Nunca
  ilustre sentimento, ideia abstrata ou o próprio orador. Cada item:
  {"frase": "3 a 8 palavras LITERAIS da transcrição (do --words) onde a imagem entra",
   "busca": "termos curtos de busca (inglês costuma achar mais; pode mandar uma lista com os dois)",
   "posicao": "top" | "bottom" | "full" (full raro, só para algo que pede a tela toda), "dur": 2 a 5 (segundos)}
  As imagens são buscadas e postas sozinhas depois; o usuário troca ou tira no painel.
"""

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
    return {
        "CF": launcher(), "JOB": job.as_posix(), "MAP": (job / "map.md").as_posix(),
        "TRANSCRIPT": arg(job / "transcript.json"),
        "OBJETIVO": b.get("objetivo") or "cortes para redes sociais",
        "PUBLICO": b.get("publico") or "público geral do canal",
        "DURACAO": _duracao(b), "OBS": b.get("observacoes") or "nenhuma",
        "MODELO_HOOK": b.get("modelo_hook") or "minimal", "ROTULO": b.get("rotulo") or "(nenhum)",
    }


def render(job: Path, template: str, out_name: str, **extra: str) -> Path:
    text = Template((TEMPLATES / template).read_text(encoding="utf-8")).safe_substitute({**base_vars(job), **extra})
    out = curadoria_dir(job) / out_name
    out.write_text(text, encoding="utf-8")
    return out


def _spans(spans: list[tuple[float, float]]) -> str:
    return ", ".join(f"{a:.0f}–{b:.0f}" for a, b in spans) or "nenhum"


def used_spans(job: Path) -> list[tuple[float, float]]:
    """Intervalos dos cortes que já estão no plano (os rejeitados também: não servem de novo)."""
    f = job / "edit-plan.json"
    clips = json.loads(f.read_text(encoding="utf-8-sig"))["clips"] if f.is_file() else []
    return sorted((float(c["source_start_seconds"]), float(c["source_end_seconds"])) for c in clips)


def _curator(job: Path, part: dict[str, Any], total: int, name: str, role: str, **text: str) -> dict[str, str]:
    out = render(job, "A.md", f"prompt-{name}.md", TAG=name, PARTE=str(part["n"]), PARTES=str(total),
                 INICIO=f"{part['inicio']:.0f}", FIM=f"{part['fim']:.0f}", **text)
    return {"papel": role, "prompt": out.as_posix(),
            "salvar_resposta_em": (curadoria_dir(job) / f"{name}.json").as_posix()}


def discovery(job: Path, parts: list[dict[str, Any]], total: int) -> list[dict[str, str]]:
    """Um curador A por parte do vídeo (rodam em paralelo)."""
    reading = "Leia a parte inteira, em ordem, com janelas seguidas de 300 a 480 s do início ao fim, sem pular:"
    return [_curator(job, p, total, descoberta.tag(p), f"A parte {p['n']}", EXTRA="", LEITURA=reading,
                     MINIMO=f"Mínimo nesta parte: {p['min']} cortes.") for p in parts]


def discovery_extra(job: Path, state: dict[str, Any], parts: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Rodada extra (uma só) das partes que ficaram abaixo do mínimo ou pouco lidas."""
    used = used_spans(job)
    tasks = []
    for p in parts:
        c = descoberta.check(job, state, p)
        logged = c["cobertura"] is not None
        left = descoberta.unread(p, c["spans"]) if logged else []
        mine = [(a, b) for a, b in used if b > p["inicio"] and a < p["fim"]]
        extra = ("\nEsta é uma segunda passada: outro curador já olhou esta parte e deixou trechos de fora.\n"
                 f"- Já são cortes, não repita (segundos da fonte): {_spans(mine)}\n"
                 f"- Ainda não lidos (segundos da fonte): {_spans(left) if logged else 'sem registro'}\n")
        if left:
            reading = ("Leia primeiro todos os trechos ainda não lidos, com janelas de até 480 s. Depois releia o resto "
                       "da parte, em ordem, procurando o que ficou de fora:")
        else:
            reading = ("Leia de novo a parte inteira, em ordem, com janelas seguidas de 300 a 480 s, procurando o que "
                       "ficou de fora:")
        minimum = f"Mínimo nesta passada: {c['faltam']} cortes novos." if c["faltam"] else "Traga só cortes novos."
        tasks.append(_curator(job, p, len(state["partes"]), descoberta.tag(p, True), f"A parte {p['n']} (extra)",
                              EXTRA=extra, LEITURA=reading, MINIMO=minimum))
    return tasks


def authors(job: Path, voices: list[str]) -> list[dict[str, str]]:
    """Autores de destaque: rodam depois do A, já sabendo quais trechos foram escolhidos."""
    d = curadoria_dir(job)
    used = _spans(used_spans(job))
    tasks = []
    for voice in voices:
        question, proof = VOICES[voice]
        p = render(job, "autor.md", f"prompt-autor-{voice}.md", VOZ=voice, PERGUNTA=question, PROVA=proof, USADOS=used)
        tasks.append({"papel": f"autor {voice}", "prompt": p.as_posix(),
                      "salvar_resposta_em": (d / f"autor-{voice}.json").as_posix()})
    return tasks


# Com mais cortes por vídeo, um pacote único ficaria grande demais para um subagente.
REVIEW_BATCH = 16
CREATIVE_BATCH = 12


def batches(clips: list[dict[str, Any]], size: int) -> list[tuple[str, list[dict[str, Any]]]]:
    """Lotes seguidos e de tamanho parecido: [("", todos)] ou [("-lote1", ...), ("-lote2", ...)]."""
    n = max(1, -(-len(clips) // size))
    if n == 1:
        return [("", clips)]
    cuts = [round(i * len(clips) / n) for i in range(n + 1)]
    return [(f"-lote{i + 1}", clips[cuts[i]:cuts[i + 1]]) for i in range(n)]


def reviewers(job: Path, role: str, clips: list[dict[str, Any]], notes: dict[str, str]) -> list[dict[str, str]]:
    return [reviewer(job, role, part, {c["id"]: notes[c["id"]] for c in part if c["id"] in notes}, suffix)
            for suffix, part in batches(clips, REVIEW_BATCH)]


def creatives(job: Path, clips: list[dict[str, Any]], errors: dict[str, list[str]]) -> list[dict[str, str]]:
    from . import tema_central

    tema = tema_central.needed(job)  # só o 1º lote escreve o tema central, e só enquanto o job não tem
    return [creative(job, part, {c["id"]: errors[c["id"]] for c in part if c["id"] in errors}, suffix,
                     tema=tema and i == 0)
            for i, (suffix, part) in enumerate(batches(clips, CREATIVE_BATCH))]


TEMA_RULES = """
## Tema central do vídeo inteiro (uma vez, além dos cortes)
Leia a lista abaixo: são todos os momentos escolhidos do vídeo (podcast, culto, entrevista, aula, conversa...).
Escreva 3 sugestões de tema central, cada uma com no MÁXIMO 4 palavras, na língua do vídeo, que resumam a conversa
inteira ou o seu assunto mais importante. Servem de título do vídeo principal ou de apresentação da série de cortes.
Concretas e diferentes entre si (não três variações da mesma frase); sem aspas, sem ponto final, sem emoji.
Responda num item a mais da lista: {"id": "_video", "temas_video": ["...", "...", "..."]}.
${TODOS}
"""


def _all_clip_rows(job: Path) -> str:
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8-sig"))
    rows = [f"- {c.get('title', '')} · {c.get('central_idea', '')}" for c in plan.get("clips", [])
            if c.get("status") != "withdrawn" and c.get("curation_status") != "rejected"]
    return "\n".join(rows)


def reviewer(job: Path, role: str, clips: list[dict[str, Any]], notes: dict[str, str],
             suffix: str = "") -> dict[str, str]:
    from .evidence import packets

    d = curadoria_dir(job)
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8-sig"))
    transcript = json.loads((job / "transcript.json").read_text(encoding="utf-8-sig"))
    pack = packets(plan, transcript, [c["id"] for c in clips], 30)
    pack_path = d / f"pacote-{role}{suffix}.json"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False, indent=1), encoding="utf-8")
    revisar = ""
    if notes:
        lines = "\n".join(f"- {cid}: {n}" for cid, n in notes.items())
        revisar = ("\nVocê já pediu revisão destes cortes; a sua nota anterior está abaixo. Agora responda só "
                   f"\"passa\" (com bordas novas, se preciso) ou \"rejeitar\":\n{lines}\n")
    p = render(job, f"{role}.md", f"prompt-{role}{suffix}.md", PACK=pack_path.as_posix(), REVISAR=revisar)
    return {"papel": role + suffix.replace("-", " "), "prompt": p.as_posix(),
            "salvar_resposta_em": (d / f"{role}{suffix}.json").as_posix()}


def creative(job: Path, clips: list[dict[str, Any]], errors: dict[str, list[str]],
             suffix: str = "", tema: bool = False) -> dict[str, str]:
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
    imagens = b.get("imagens") == "auto"
    d = curadoria_dir(job)
    p = render(job, "criativo.md", f"prompt-criativo{suffix}.md", CORTES="\n".join(rows), ERROS=err,
               TEMA_TITULO=" e, uma vez, o tema central do vídeo inteiro" if tema else "",
               TEMA_REGRAS=Template(TEMA_RULES).safe_substitute(TODOS=_all_clip_rows(job)) if tema else "",
               TEMA_EXEMPLO=(',\n  {"id": "_video", "temas_video": ["Cura nos relacionamentos", '
                             '"Laços que curam", "Ninguém se cura sozinho"]}') if tema else "",
               IMAGENS_TITULO=" e os momentos de imagem" if imagens else "",
               IMAGENS_REGRAS=IMAGE_RULES if imagens else "",
               IMAGENS_EXEMPLO=(',\n   "images": [{"frase": "quando cheguei em Jerusalém", '
                                '"busca": ["Jerusalem old city", "Jerusalém cidade antiga"], "posicao": "top", "dur": 3}]')
               if imagens else "",
               ESTILO_TITULO=" e o estilo de edição" if has_style else "",
               ESTILO_REGRAS=Template(STYLE_RULES).safe_substitute(OPCIONAL=opcional) if has_style else "",
               ESTILO_EXEMPLO=(',\n   "edit_style": {"style": "virada", "cues": [{"start": 4.2, "end": 5.6, '
                               '"text": "EU IA DESISTIR"}]}') if has_style else "")
    return {"papel": "criativo" + suffix.replace("-", " "), "prompt": p.as_posix(),
            "salvar_resposta_em": (d / f"criativo{suffix}.json").as_posix()}
