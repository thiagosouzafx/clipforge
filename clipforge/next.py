"""Orquestrador de estado: diz (e executa) o próximo passo de um job.

Roda sozinho tudo que é determinístico e para no primeiro passo que precisa da LLM
ou do usuário, devolvendo um JSON curto com o que fazer. É o ponto de entrada da skill.

Uso (clipforge = launcher na raiz do ClipForge):
    clipforge next --input "<video ou URL>" --run      # job novo
    clipforge next --job-dir <job> --run               # retomar
    clipforge next --job-dir <job>                     # só consultar
    clipforge next --job-dir <job> --validate          # portão de qualidade da curadoria
    clipforge next --job-dir <job> --run --render      # também renderiza os aprovados (o painel faz isso)

Os jobs ficam em clipforge.local.json → jobs_dir (ou CLIPFORGE_JOBS_DIR; padrão ./jobs).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

PY = sys.executable


def jobs_root(cli_value: str | None) -> Path:
    return Path(cli_value or os.environ.get("CLIPFORGE_JOBS_DIR") or Path(__file__).resolve().parent.parent / "jobs")


def slug(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "job"


def load_plan(job: Path) -> dict | None:
    path = job / "edit-plan.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8-sig"))


def newer(a: Path, b: Path) -> bool:
    return a.is_file() and (not b.is_file() or a.stat().st_mtime > b.stat().st_mtime)


def pending_adjust(job: Path, clips: list[dict]) -> dict:
    """Pedidos de ajuste do painel (ajustes-pedidos.json) ainda abertos, por corte ativo.

    Um pedido fecha com status "resolved" ou quando a versão do corte passa da versão pedida."""
    path = job / "ajustes-pedidos.json"
    if not path.is_file():
        return {}
    versions = {c["id"]: int(c.get("version", 1)) for c in clips if c.get("human_decision") != "approved"}
    out: dict = {}
    for req in json.loads(path.read_text(encoding="utf-8-sig")).get("requests", []):
        cid = req.get("clip_id")
        if req.get("status", "pending") != "pending" or cid not in versions:
            continue
        if int(req.get("clip_version", versions[cid])) < versions[cid]:
            continue
        out.setdefault(cid, []).append({"note": req.get("note", ""), "range": req.get("range")})
    return out


def detect(job: Path) -> dict:
    """Determina a fase atual a partir dos artefatos do job (sem efeitos colaterais)."""
    tr = job / "transcript.json"
    if not tr.is_file():
        return {"phase": "ingest", "auto": True}
    if newer(tr, job / "map.md"):
        return {"phase": "triage", "auto": True}
    plan = load_plan(job)
    clips = [c for c in (plan or {}).get("clips", []) if c.get("status") != "withdrawn"]
    from clipforge import descoberta

    if not clips or descoberta.step(job):
        return {"phase": "curate", "auto": False, "who": "llm"}
    pending_cur = [c["id"] for c in clips if c.get("curation_status") != "passed"]
    if pending_cur:
        return {"phase": "review", "auto": False, "who": "llm", "clips": pending_cur}
    from clipforge.clip_editor import is_dressed

    undressed = [c["id"] for c in clips if c.get("human_decision") != "approved" and not is_dressed(job, c)]
    if undressed:
        return {"phase": "dress", "auto": True, "clips": undressed}
    from clipforge import auto_media

    media = auto_media.pending(job)
    if media:
        # Opção da execução no briefing (imagens/transicoes = auto): a IA já escolheu, aqui só se aplica, sem LLM.
        return {"phase": "imagens", "auto": True,
                "clips": sorted(set(media.get("imagens") or {}) | set(media.get("transicoes") or []))}
    pending_human = [c["id"] for c in clips if c.get("human_decision") != "approved"]
    to_render = [c["id"] for c in clips if c.get("human_decision") == "approved" and c.get("render_status") != "passed"]
    if to_render:
        return {"phase": "produce", "auto": True, "clips": to_render, "awaiting_approval": pending_human}
    adjust = pending_adjust(job, clips)
    if adjust:
        return {"phase": "adjust", "auto": False, "who": "llm", "clips": sorted(adjust), "requests": adjust}
    if pending_human:
        return {"phase": "approve", "auto": False, "who": "user", "clips": pending_human}
    return {"phase": "done", "auto": False, "clips": [c["id"] for c in clips]}


def _publication_errors(clip: dict) -> list[str]:
    """social_copy é saída obrigatória da curadoria: 2 parágrafos de 25-30 palavras (aceita 23-32), CTA literal no fim."""
    from clipforge.publication import publication_blocks

    if not clip.get("social_copy"):
        return ["curadoria: falta social_copy (2 parágrafos; ver publication-copy.md)."]
    lines = ((clip.get("presentation") or {}).get("openingHook") or {}).get("lines") or []
    item = {"filename": "corte.mp4", "title": clip.get("title") or "?", "hook": " ".join(lines) or None,
            "paragraphs": clip.get("social_copy")}
    try:
        publication_blocks([item], ["corte.mp4"])
    except ValueError as err:
        return [f"curadoria: social_copy/hook inválido: {str(err).removeprefix('corte.mp4: ')}"]
    return []


def validate(job: Path) -> dict:
    """Schema + review_errors (A/B/C) de todos os cortes, antes da aprovação humana. Só erros."""
    from clipforge.gatekeeper import Gatekeeper, review_errors

    plan = load_plan(job)
    if plan is None:
        return {"ok": False, "errors": {"edit-plan.json": ["ausente"]}}
    errors: dict[str, list[str]] = {}
    warnings: dict[str, list[str]] = {}
    schema_errs = [f"{'/'.join(map(str, e.absolute_path)) or '<raiz>'}: {e.message[:200]}"
                   for e in Gatekeeper().validator.iter_errors(plan)]
    if schema_errs:
        errors["schema"] = schema_errs
    from clipforge.production import validate_highlights
    try:
        validate_highlights(plan.get("clips", []))
    except ValueError as err:
        errors["destaques"] = [str(err)]
    for clip in plan.get("clips", []):
        if clip.get("status") == "withdrawn":
            continue
        from clipforge.jobpaths import launcher
        from clipforge.scene_framing import scenes_problem
        framing = scenes_problem(clip)
        if framing:
            # Aviso, não erro: o render ignora esses planos e usa o automático. Não vai para a curadoria.
            num = str(clip.get("id", "?")).split("-")[1] if str(clip.get("id", "")).count("-") else clip.get("id")
            warnings[clip.get("id", "?")] = [
                f"enquadramento: {framing}; o render ignora esses planos e usa o automático. Para limpar, com o OK "
                f"do usuário (o corte volta a pendente para ele conferir e aprovar): {launcher()} clip-editor "
                f"--job-dir {Path(job).as_posix()} --refazer-enquadramento {num}. Nunca edite presentation.scenes à mão."]
        try:
            errs = review_errors(plan, clip)
        except (KeyError, TypeError) as err:
            errs = [f"parecer malformado: {err}"]
        pres = clip.get("presentation") or {}
        if not (pres.get("openingHook") or {}).get("lines"):
            errs.append("curadoria: falta presentation.openingHook.lines (hook na tela).")
        if not pres.get("emphasisWords"):
            errs.append("curadoria: falta presentation.emphasisWords (2 a 5 palavras-chave).")
        if pres.get("coverFrame") is None:
            errs.append("curadoria: falta presentation.coverFrame.")
        errs.extend(_publication_errors(clip))
        if clip.get("highlight") and not pres.get("editStyle"):
            errs.append("curadoria: destaque sem presentation.editStyle (estilo + cues; ver destaques-e-edicao.md).")
        if errs:
            errors[clip.get("id", "?")] = errs
    return {"ok": not errors, "clips": len(plan.get("clips", [])), "errors": errors,
            **({"warnings": warnings} if warnings else {})}


def run(cmd: list[str], log: Path) -> None:
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as fh:
        fh.write("\n$ " + " ".join(cmd) + "\n")
        fh.flush()
        result = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT)
    if result.returncode != 0:
        raise RuntimeError(f"Falhou ({result.returncode}): {' '.join(cmd[2:4])}. Veja o final de {log.as_posix()}")


def user_restored(clip: dict) -> bool:
    """Aceite editorial humano também cobre propostas substituídas antes de B/C."""
    if clip.get("status") == "withdrawn":
        return False
    human = clip.get("human_editorial_approval") or {}
    human_accepts = (
        human.get("version") == clip.get("editorial_version", clip.get("version"))
        and bool(human.get("editorial_sha256"))
        and bool(str(human.get("notes") or "").strip())
    )
    return human_accepts or any(r.get("status") == "rejeitar" for r in clip.get("reviews", []))


def review_step(job: Path, clips: list[dict]) -> tuple[str, list[dict], dict]:
    """Sub-passo da revisão: B, depois C, depois criativo. Devolve (papel, cortes, notas/erros)."""
    active = [c for c in clips if c.get("curation_status") not in ("passed", "rejected")]
    for role in ("B", "C"):
        need, notes = [], {}
        for c in active:
            if user_restored(c):
                continue
            revs = {r["role"]: r for r in c.get("reviews", [])}
            if role == "C" and (revs.get("B") or {}).get("status") != "passa":
                continue
            r = revs.get(role)
            if r is None or r["status"] == "revisar":
                need.append(c)
                if r is not None:
                    notes[c["id"]] = " ".join(r.get("notes") or [])
        if need:
            return role, need, notes
    errs = validate(job)["errors"]
    need = [c for c in active if any(r["role"] == "C" and r["status"] == "passa" for r in c.get("reviews", []))
            or user_restored(c)]
    from clipforge.jobpaths import work

    tried = [c["id"] for c in need if c.get("social_copy") or (c.get("presentation") or {}).get("openingHook")]
    f = work(job, "curadoria/criativo-erros.json")
    own = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    tried += [cid for cid in own if cid not in tried and any(c["id"] == cid for c in need)]
    notes = {cid: list(dict.fromkeys(own.get(cid, []) + errs.get(cid, []))) for cid in tried}
    return "criativo", need, {k: v for k, v in notes.items() if v}


PARALLEL = ("Dispare um subagente por item de 'subagents', todos em paralelo (se a ferramenta limitar quantos rodam juntos, "
            "vá em grupos; sem subagentes, faça um item por vez). O prompt é o CONTEÚDO do arquivo 'prompt' (leia e passe "
            "inteiro) e o modelo é o de 'modelo' (ver \"Subagentes\" na skill; Claude Code: subagent_type "
            "clipforge-curator). Salve cada resposta, sem mudar nada, em 'salvar_resposta_em'. ")


def _tasks(tasks: list[dict], role: str, job: Path) -> list[dict]:
    from clipforge import modelos, prompts

    chosen = modelos.resolve(prompts.briefing(job))[role]
    return [{**t, "modelo": chosen} for t in tasks]


def _files(flag: str, tasks: list[dict]) -> str:
    from clipforge.jobpaths import arg

    return " ".join(f"{flag} {arg(t['salvar_resposta_em'])}" for t in tasks)


def curate_instructions(job: Path, cf: str, j: str, again: str) -> dict:
    """Descoberta: um A por parte → rodada extra das partes fracas → autores de destaque."""
    from clipforge import descoberta, prompts

    state = descoberta.ensure(job, prompts.briefing(job))
    current = descoberta.step(job, state)
    if current is None:
        return {"step": "sem cortes",
                "do": "Não há nenhum corte ativo e a busca já terminou. Conte isso ao usuário e pergunte como ele quer seguir."}
    name, items = current
    if name == "A":
        tasks = prompts.discovery(job, items, len(state["partes"]))
        why = f"O vídeo foi dividido em {len(state['partes'])} parte(s); cada uma tem o seu curador A. "
    elif name == "A extra":
        tasks = prompts.discovery_extra(job, state, items)
        why = "Estas partes ficaram abaixo do mínimo de cortes ou pouco lidas: cada uma ganha UMA rodada extra. "
    else:
        tasks = prompts.authors(job, items)
        why = "Os cortes já foram escolhidos; agora os autores de destaque procuram outros momentos. "
    return {
        "step": name,
        "do": why + PARALLEL + "Quando todos terminarem, rode 'then'. Se 'then' der erro num item, peça a correção ao "
              "subagente que o fez, salve por cima e rode de novo (repetir não duplica cortes). Depois rode 'next'.",
        "subagents": _tasks(tasks, "autores" if name == "autores" else "descoberta", job),
        "then": f"{cf} curate init --job-dir {j} {_files('--candidates', tasks)}",
        "next": again,
    }


def instructions(state: dict, job: Path) -> dict:
    from clipforge import descoberta, modelos, prompts
    from clipforge.jobpaths import arg, delivery, launcher

    cf = launcher()
    j = arg(job)
    plan_file, transcript_file = arg(job / "edit-plan.json"), arg(job / "transcript.json")
    phase = state["phase"]
    again = f"{cf} next --job-dir {j}"
    avisos = descoberta.warnings(job) if phase in ("review", "approve") else []
    if phase in ("approve", "produce", "adjust", "imagens"):
        from clipforge import auto_media

        avisos = avisos + auto_media.warnings(job)
    more = {"avisos": avisos} if avisos else {}
    if phase == "curate":
        if not (job / "briefing.json").is_file():
            f = prompts.curadoria_dir(job) / "briefing.json"
            out = {
                "step": "briefing",
                "do": "Faça o briefing com o usuário (perguntas em templates/briefing.md da skill; se ele delegar, use "
                      f"os padrões do template). Salve o JSON em {f.as_posix()} e rode o comando de 'then'. Depois rode 'next'.",
                "then": f"{cf} curate briefing --job-dir {j} --from {arg(f)}",
                "next": again,
            }
            if not modelos.arquivo().is_file():
                out["perguntar_modelos"] = True
                out["gravar_modelos"] = f"{cf} modelos --perfil equilibrado"
            return out
        return curate_instructions(job, cf, j, again)
    if phase == "review":
        plan = load_plan(job) or {}
        clips = [c for c in plan.get("clips", []) if c.get("status") != "withdrawn"]
        role, need, notes = review_step(job, clips)
        if role in ("B", "C"):
            tasks = prompts.reviewers(job, role, need, notes)
            return {
                "step": f"revisão {role}",
                "clips": [c["id"] for c in need],
                "do": PARALLEL + "Rode 'then'. Depois rode 'next'.",
                "subagents": _tasks(tasks, "revisao", job),
                "then": f"{cf} curate review --job-dir {j} --role {role} {_files('--verdicts', tasks)}",
                "next": again, **more,
            }
        if not need:
            return {"step": "conferir", "do": "Nenhum corte pendente de revisão: rode 'validate' e corrija o que ele listar.",
                    "validate": f"{cf} next --job-dir {j} --validate", "next": again}
        tasks = prompts.creatives(job, need, notes)
        return {
            "step": "criativo",
            "clips": [c["id"] for c in need],
            "do": PARALLEL + "Rode 'then'. Se 'then' listar erros, rode 'next' de novo: o prompt novo já traz os erros "
                  "para o subagente corrigir.",
            "subagents": _tasks(tasks, "criativo", job),
            "then": f"{cf} curate creative --job-dir {j} {_files('--from', tasks)}",
            "next": again, **more,
        }
    if phase == "imagens":
        return {"step": "imagens e transições", "do": "Passo automático (opção do briefing): rode 'next' com --run.",
                "next": f"{again} --run", **more}
    if phase == "adjust":
        req = arg(prompts.curadoria_dir(job) / "ajustes.json")
        return {
            "step": "ajustes do painel",
            "do": "O usuário pediu ajustes no painel ('requests': nota e intervalo por corte). Para cada pedido de borda, "
                  "leia o trecho com 'window' e escreva em " + req + " uma lista "
                  '[{"id": "<corte>", "expected_version": <versão atual>, "start": <s>, "end": <s>}] '
                  "(só os lados que mudam). Rode 'apply' (a versão sobe e o pedido fecha). Pedido que não é de borda: "
                  "responda ao usuário no chat. Enquadramento (câmera na pessoa errada): diga para usar 'Avançado: "
                  "corrigir o enquadramento' > 'Quem aparece' embaixo do player; nunca escreva 'scenes' nem "
                  "'staticCameraX' no plano. Depois rode 'next'.",
            "clips": state["clips"],
            "window": f"{cf} evidence window --transcript {transcript_file} --start S --end E",
            "apply": f"{cf} evidence apply --plan {plan_file} --transcript {transcript_file} --request {req}",
            "next": again,
        }
    if phase == "approve":
        from clipforge import tema_central

        temas = tema_central.load(job)
        return {
            "step": "aprovação do usuário",
            "do": "O painel já está aberto: mande ao usuário o link de 'painel.url' (se 'painel' não veio ou deu erro, rode "
                  "'panel'). " + ("Junto, mostre as 3 sugestões de 'tema_central' para o título do vídeo principal. "
                                  if temas else "")
                  + "Ele ajusta, aprova e renderiza cada corte no painel. Espere ele voltar e então rode 'next'. "
                  "Não aprove nada por ele.",
            "panel": f"{cf} panel --job-dir {j}",
            **({"tema_central": temas} if temas else {}),
            "next": again, **more,
        }
    if phase == "produce":
        return {
            "step": "render",
            "do": "Há cortes aprovados sem render. O usuário renderiza no painel (botão Renderizar aprovados, com barra de "
                  "progresso e Cancelar). Só se ele pedir no chat, rode 'render' EM SEGUNDO PLANO (demora minutos por "
                  "corte) e depois 'next'.",
            "panel": f"{cf} panel --job-dir {j}",
            "render": f"{cf} next --job-dir {j} --run --render",
            "next": again,
        }
    if phase == "done":
        from clipforge import tema_central

        temas = tema_central.load(job)
        return {
            "step": "entregue",
            "do": "Lote pronto. Diga ao usuário a pasta 'entrega' (vídeos, capas e textos-para-postagem.txt). "
                  + ("Mostre também as 3 sugestões de 'tema_central' (título do vídeo principal; estão no topo do "
                     "textos-para-postagem.txt). " if temas else "")
                  + "Ofereça 'clean' para apagar os arquivos de trabalho (só com o OK dele).",
            "entrega": delivery(job).as_posix(),
            **({"tema_central": temas} if temas else {}),
            "clean": f"{cf} clean --job-dir {j}",
        }
    return {}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input", help="Vídeo local ou URL (job novo).")
    p.add_argument("--job-dir", type=Path)
    p.add_argument("--job-id")
    p.add_argument("--jobs-dir")
    p.add_argument("--run", action="store_true", help="Executa os passos automáticos até precisar da LLM/usuário.")
    p.add_argument("--render", action="store_true", help="Com --run, também renderiza os cortes aprovados.")
    p.add_argument("--ingest-args", default="", help="Argumentos extras para ingest_cli (ex.: \"--section 10:00-40:00\").")
    p.add_argument("--validate", action="store_true", help="Valida edit-plan.json (schema + pareceres A/B/C) e sai.")
    args = p.parse_args(argv)

    if args.validate:
        if not args.job_dir:
            p.error("--validate exige --job-dir.")
        result = validate(args.job_dir)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 0 if result["ok"] else 1

    if args.job_dir:
        job = args.job_dir
    elif args.input:
        job = jobs_root(args.jobs_dir) / (args.job_id or slug(Path(args.input).stem))
    else:
        p.error("Informe --input (job novo) ou --job-dir.")
    job = job.resolve()
    from clipforge.jobpaths import work
    log = work(job, "logs/next.log")
    done: list[str] = []

    while True:
        state = detect(job)
        if not (args.run and state["auto"]) or (state["phase"] == "produce" and not args.render):
            break
        phase = state["phase"]
        if phase == "ingest":
            source = args.input or (json.loads((job / "source.json").read_text(encoding="utf-8-sig")).get("path") if (job / "source.json").is_file() else None)
            if not source:
                raise SystemExit("Job sem transcrição e sem --input.")
            cmd = [PY, "-m", "clipforge.ingest_cli", "--input", source, "--jobs-dir", job.parent.as_posix(), "--job-id", job.name, "--json"]
            if (job / "ingestion-checkpoint.json").is_file():
                cmd.append("--resume")
            run(cmd + args.ingest_args.split(), log)
        elif phase == "dress":
            run([PY, "-m", "clipforge.clip_editor", "--job-dir", job.as_posix()], log)
        elif phase == "imagens":
            from clipforge import auto_media

            res = auto_media.apply(job)
            log.parent.mkdir(parents=True, exist_ok=True)
            with log.open("a", encoding="utf-8") as fh:
                fh.write("\n$ auto_media.apply\n" + json.dumps(res, ensure_ascii=False) + "\n")
            if detect(job)["phase"] == "imagens":  # nunca gira em falso: o que sobrou fica para o próximo next
                done.append(phase)
                state = {**detect(job), "auto": False}
                break
        elif phase == "triage":
            run([PY, "-m", "clipforge.triage", "--job-dir", job.as_posix(), "--json"], log)
        elif phase == "produce":
            run([PY, "-m", "clipforge.production", "produce-shortform", "--job-dir", job.as_posix(), "--workspace", str(Path(__file__).resolve().parent.parent)], log)
        done.append(phase)
        if phase == "produce" and detect(job)["phase"] == "produce":
            raise SystemExit(f"Produção não concluiu todos os cortes. Veja {log.as_posix()}")

    out = {"job": job.as_posix(), "ran": done, **state, **instructions(state, job)}
    if state["phase"] in ("approve", "produce", "adjust") and not os.environ.get("CLIPFORGE_NO_PANEL"):
        # Nessas fases o usuário trabalha no painel: se ele caiu (terminal fechado, PC reiniciado), sobe de novo.
        from clipforge.cli import ensure_panel
        try:
            out["painel"] = ensure_panel(job)
        except Exception as err:  # o painel é conveniência: o next nunca falha por causa dele
            out["painel"] = {"ok": False, "error": str(err)[:300]}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RuntimeError as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False))
        sys.exit(1)
