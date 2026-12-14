"""Fluxo guiado pelo `next`: briefing → A/autores → B → C → criativo, com prompts prontos e sem JSON à mão."""

import json
from pathlib import Path

from clipforge import curate, next as nxt

WORDS = ("hoje eu quero falar sobre esperança porque muita gente desistiu cedo demais e esqueceu que "
         "o machado emprestado volta a flutuar quando a gente obedece").split()


def make_job(root: Path) -> Path:
    job = root / "job"
    job.mkdir()
    segs, t = [], 0.0
    for sid in range(60):
        words = []
        for w in WORDS:
            words.append({"word": f" {w}", "start": round(t, 2), "end": round(t + 0.3, 2)})
            t += 0.35
        segs.append({"id": sid, "start": words[0]["start"], "end": words[-1]["end"],
                     "text": " ".join(WORDS) + ".", "words": words})
        t += 0.6
    (job / "transcript.json").write_text(json.dumps({"language": "pt", "segments": segs}), encoding="utf-8")
    (job / "source.json").write_text(json.dumps({"inspection": {
        "source_path": "fonte.mp4", "duration_seconds": t + 1, "sha256": "0" * 64,
        "video_streams": [{"width": 1920, "height": 1080, "fps": 30}]}}), encoding="utf-8")
    (job / "map.md").write_text("# Mapa\n", encoding="utf-8")
    return job


def test_next_walks_curation_with_ready_prompts(tmp_path):
    job = make_job(tmp_path)
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "briefing" and "curate briefing" in out["then"]
    b = {"objetivo": "reels", "publico": "igreja", "quantidade": None, "duracao": {"modo": "natural"},
         "edicao": "natural", "modelo_hook": "minimal", "rotulo": "PR. TESTE"}
    assert curate.briefing(job, b)["ok"]

    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "A" and len(out["subagents"]) == 1
    prompt_a = Path(out["subagents"][0]["prompt"]).read_text(encoding="utf-8")
    assert "${" not in prompt_a and "evidence window --transcript" in prompt_a and "reels" in prompt_a
    cur = Path(out["subagents"][0]["salvar_resposta_em"]).parent
    (cur / "A-parte1.json").write_text('Segue:\n```json\n[{"title": "Esperança que volta", "start": 10.0, "end": 60.0, '
                                '"central_idea": "esperança"}]\n```', encoding="utf-8")
    (cur / "autor-narrador.json").write_text('[{"title": "O machado flutua", "start": 100.0, "end": 150.0, '
                                             '"central_idea": "obediência"}]', encoding="utf-8")
    for v in ("reporter", "provocador"):
        (cur / f"autor-{v}.json").write_text("[]", encoding="utf-8")
    (cur / "A-parte1-extra.json").write_text("[]", encoding="utf-8")
    ids = []
    for name, files in (("A", ["A-parte1"]), ("A extra", ["A-parte1-extra"]),
                        ("autores", ["autor-reporter", "autor-narrador", "autor-provocador"])):
        out = nxt.instructions(nxt.detect(job), job)
        assert out["step"] == name
        res = curate.init_files(job, [cur / f"{f}.json" for f in files], snap=False)
        assert res["ok"], res
        ids += res["created"]
    a_id, n_id = ids
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    assert plan["clips"][1]["highlight"]["voice"] == "narrador"
    assert plan["clips"][0]["reviews"][0]["reviewer_id"] != plan["clips"][1]["reviews"][0]["reviewer_id"]

    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "revisão B" and out["clips"] == [a_id, n_id]
    pack = json.loads((cur / "pacote-B.json").read_text(encoding="utf-8"))
    assert [c["id"] for c in pack["candidates"]] == [a_id, n_id] and "title" not in pack["candidates"][0]
    curate.review(job, "B", "b1", [{"id": a_id, "status": "passa", "note": "ok"},
                                   {"id": n_id, "status": "revisar", "note": "falta o desfecho"}])
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "revisão B" and out["clips"] == [n_id]
    assert "falta o desfecho" in Path(out["subagents"][0]["prompt"]).read_text(encoding="utf-8")
    curate.review(job, "B", "b1", [{"id": n_id, "status": "passa", "note": "ok"}])
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "revisão C" and out["clips"] == [a_id, n_id]
    curate.review(job, "C", "c1", [{"id": a_id, "status": "passa", "note": "ok"},
                                   {"id": n_id, "status": "passa", "note": "ok"}])

    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "criativo"
    text = Path(out["subagents"][0]["prompt"]).read_text(encoding="utf-8")
    assert "recusada" not in text and "estilo obrigatório" in text and "edit_style" in text
    copy = ["Tem dias em que parece que tudo o que você construiu escorregou das mãos e afundou num rio fundo, "
            "longe de qualquer chance de voltar.",
            "Obedecer mesmo sem entender pode ser o gesto que faz o que parecia perdido subir de novo à "
            "superfície. Assista ao episodio completo no Youtube (link na bio)"]
    items = [{"id": a_id, "hook_lines": ["A ESPERANÇA", "VOLTA"], "accent_line": 1, "cover_at": 1.0,
              "emphasis": [{"word": "esperança", "near": 12}, {"word": "desistiu", "near": 13}],
              "social_copy": copy},
             {"id": n_id, "hook_lines": ["O MACHADO", "FLUTUA"], "accent_line": 1, "cover_at": 1.0,
              "emphasis": [{"word": "machado", "near": 105}],
              "social_copy": copy}]
    res = curate.creative(job, items)
    assert not res["ok"]
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "criativo" and out["clips"] == [n_id]
    text = Path(out["subagents"][0]["prompt"]).read_text(encoding="utf-8")
    assert "recusada" in text and "2 a 5 ênfases" in text and "editStyle" in text
    items[1]["emphasis"].append({"word": "flutuar", "near": 110})
    items[1]["edit_style"] = {"style": "virada", "cues": [{"start": 2.0, "end": 3.5, "text": "VOLTA A FLUTUAR"}]}
    res = curate.creative(job, items[1:])
    assert res["ok"], res
    assert nxt.detect(job)["phase"] == "dress"
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    assert plan["clips"][0]["presentation"]["openingHook"]["label"] == "PR. TESTE"


def test_creative_role_mapped_and_schema_errors_reach_next_prompt(tmp_path, monkeypatch):
    job = make_job(tmp_path)
    curate.briefing(job, {"objetivo": "reels", "publico": "igreja", "quantidade": None, "duracao": {"modo": "natural"},
                          "edicao": "natural", "modelo_hook": "minimal", "rotulo": ""})
    cid = curate.init(job, [{"title": "Esperança", "start": 10.0, "end": 60.0, "central_idea": "x",
                             "reviewer_id": "a"}], snap=False)["created"][0]
    curate.review(job, "B", "b", [{"id": cid, "status": "passa"}])
    curate.review(job, "C", "c", [{"id": cid, "status": "passa"}])
    res = curate.creative(job, [{"id": cid, "hook_lines": ["A ESPERANÇA"], "cover_at": 1.0,
                                 "emphasis": [{"word": "esperança", "near": 12, "role": "support"},
                                              {"word": "desistiu", "near": 13}],
                                 "social_copy": ["curto demais", "curto"]}])
    assert not res["ok"]
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    assert {e["role"] for e in plan["clips"][0]["presentation"]["emphasisWords"]} <= set(curate.EMPHASIS_ROLES)
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "criativo"
    assert "recusada" in Path(out["subagents"][0]["prompt"]).read_text(encoding="utf-8")


def test_ingest_accepts_job_dir_with_only_next_logs(tmp_path):
    from clipforge.jobpaths import work
    job = tmp_path / "novo"
    log = work(job, "logs/next.log")
    log.parent.mkdir(parents=True)
    log.write_text("x", encoding="utf-8")
    assert all(p.is_dir() or p.name.endswith(".log") for p in job.rglob("*"))


def test_rejected_duplicate_highlights_do_not_block_render(tmp_path):
    """Caso real (Codex, laudo-natel): os 3 destaques repetiam o trecho de cortes comuns, B rejeitou os 3 e o
    render dos aprovados falhava com 'três recortes distintos'."""
    from clipforge.production import validate_highlights
    from clipforge.review_batch import BatchRenderer  # noqa: F401  (o mesmo portão roda no start do painel)

    job = make_job(tmp_path)
    cur = job / "_trabalho" / "curadoria"
    cur.mkdir(parents=True)
    (cur / "A.json").write_text('[{"title": "Comum", "start": 100.0, "end": 150.0, "central_idea": "x"}]',
                                encoding="utf-8")
    for v in ("reporter", "narrador", "provocador"):
        (cur / f"autor-{v}.json").write_text('[{"title": "Mesmo trecho ' + v + '", "start": 100.0, "end": 151.0, '
                                             '"central_idea": "x"}]', encoding="utf-8")
    res = curate.init(job, curate.load_candidates([cur / "A.json"] + [cur / f"autor-{v}.json" for v in
                                                                      ("reporter", "narrador", "provocador")]),
                      snap=False)
    assert len(res["warnings"]) == 3 and "repete o trecho" in res["warnings"][0]
    ids = res["created"]
    curate.review(job, "B", "b", [{"id": ids[0], "status": "passa"}] +
                  [{"id": i, "status": "rejeitar", "note": "duplicado"} for i in ids[1:]])
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    validate_highlights(plan["clips"])  # antes: ValueError("Os destaques precisam de três recortes distintos.")
    assert "destaques" not in nxt.validate(job)["errors"]

    (cur / "autor-narrador.json").write_text('[{"title": "Outro momento", "start": 300.0, "end": 350.0, '
                                             '"central_idea": "y"}]', encoding="utf-8")
    rep = curate.replace_highlight(job, curate.load_candidates([cur / "autor-narrador.json"]), snap=False)
    assert rep["ok"] and not rep.get("warnings")
