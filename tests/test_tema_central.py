"""Tema central do vídeo: 3 sugestões de até 4 palavras na mesma chamada do criativo, aviso em vez de erro."""

import json
from pathlib import Path

from clipforge import curate, next as nxt, prompts, tema_central
from clipforge.delivery import organize_delivery
from clipforge.publication import CTA
from clipforge.runtime import write_json
from tests.test_next_steps import make_job

COPY = ["Tem dias em que parece que tudo o que você construiu escorregou das mãos e afundou num rio fundo, "
        "longe de qualquer chance de voltar.",
        "Obedecer mesmo sem entender pode ser o gesto que faz o que parecia perdido subir de novo à "
        "superfície. Assista ao episodio completo no Youtube (link na bio)"]


def _job_no_criativo(tmp_path: Path, n: int = 1) -> tuple[Path, list[str]]:
    job = make_job(tmp_path)
    curate.briefing(job, {"objetivo": "reels", "publico": "igreja", "quantidade": None, "duracao": {"modo": "natural"},
                          "edicao": "natural", "modelo_hook": "minimal", "rotulo": ""})
    cands = [{"title": f"Esperança {i}", "start": 10.0 + i * 60, "end": 60.0 + i * 60, "central_idea": f"ideia {i}",
              "reviewer_id": "a"} for i in range(n)]
    ids = curate.init(job, cands, snap=False)["created"]
    curate.review(job, "B", "b", [{"id": c, "status": "passa"} for c in ids])
    curate.review(job, "C", "c", [{"id": c, "status": "passa"} for c in ids])
    return job, ids


def _item(cid: str) -> dict:
    return {"id": cid, "hook_lines": ["A ESPERANÇA", "VOLTA"], "accent_line": 1, "cover_at": 1.0,
            "emphasis": [{"word": "esperança", "near": 12}, {"word": "desistiu", "near": 13}], "social_copy": COPY}


def test_clean_regras():
    assert tema_central.clean(["Cura nos relacionamentos", "Laços que curam", "Ninguém se cura sozinho"]) == (
        ["Cura nos relacionamentos", "Laços que curam", "Ninguém se cura sozinho"], [])
    temas, avisos = tema_central.clean(["Um tema com cinco palavras", "Fé.", "fé", "  Esperança  viva "])
    assert temas == ["Fé", "Esperança viva"]
    assert any("5 palavras" in a for a in avisos) and any("2 sugestões" in a for a in avisos)
    temas, avisos = tema_central.clean(["a", "b", "c", "d"])
    assert temas == ["a", "b", "c"] and avisos
    assert tema_central.clean(None)[0] == []


def test_prompt_pede_tema_so_no_primeiro_lote_e_so_uma_vez(tmp_path, monkeypatch):
    monkeypatch.setattr(prompts, "CREATIVE_BATCH", 1)
    job, ids = _job_no_criativo(tmp_path, n=2)
    out = nxt.instructions(nxt.detect(job), job)
    assert out["step"] == "criativo" and len(out["subagents"]) == 2
    first, second = (Path(s["prompt"]).read_text(encoding="utf-8") for s in out["subagents"])
    assert '"_video"' in first and "MÁXIMO 4 palavras" in first and "Esperança 1 · ideia 1" in first
    assert "${" not in first and "_video" not in second and "${" not in second
    tema_central.save(job, ["Esperança que volta", "O machado flutua", "Obedecer sem entender"])
    out = nxt.instructions(nxt.detect(job), job)
    assert all("_video" not in Path(s["prompt"]).read_text(encoding="utf-8") for s in out["subagents"])


def test_creative_grava_tema_e_aviso_nao_derruba_o_lote(tmp_path):
    job, (cid,) = _job_no_criativo(tmp_path)
    res = curate.creative(job, [_item(cid), {"id": "_video", "temas_video": [
        "Esperança que volta", "Um tema longo demais de verdade"]}])
    assert res["ok"], res
    assert res["tema_central"] == ["Esperança que volta"] and res["avisos_tema"]
    assert json.loads((job / "tema-central.json").read_text(encoding="utf-8"))["temas"] == ["Esperança que volta"]
    assert tema_central.needed(job)
    assert nxt.detect(job)["phase"] == "dress"  # tema incompleto não segura o lote no criativo


def test_resposta_antiga_sem_tema_continua_valendo(tmp_path):
    job, (cid,) = _job_no_criativo(tmp_path)
    res = curate.creative(job, [_item(cid)])
    assert res["ok"], res
    assert "tema_central" not in res and not (job / "tema-central.json").exists()


def test_entrega_abre_com_o_tema_central(tmp_path):
    render = tmp_path / "render.mp4"
    render.write_bytes(b"video")
    para = " ".join(["palavra"] * 25)
    plan = tmp_path / "edit-plan.json"
    write_json(plan, {"clips": [{
        "id": "clip-01", "version": 1, "title": "Título", "render_status": "passed", "human_decision": "approved",
        "curation_status": "passed", "render_path": str(render),
        "presentation": {"openingHook": {"lines": ["HOOK"]}},
        "social_copy": [para, " ".join(["palavra"] * 16 + [CTA])]}]})
    tema_central.save(tmp_path, ["Cura nos relacionamentos", "Laços que curam", "Ninguém se cura sozinho"])
    organize_delivery(plan, tmp_path / "entrega", include_all_texts=True)
    for name in ("textos-para-postagem.txt", "textos-para-postagem-todos.txt"):
        text = (tmp_path / "entrega" / name).read_text(encoding="utf-8")
        assert text.startswith("Tema central do vídeo (sugestões para o título do vídeo principal):\n"
                               "1. Cura nos relacionamentos\n2. Laços que curam\n3. Ninguém se cura sozinho")
        assert text.index("Tema central") < text.index("Arquivo: ")
    state = {"phase": "done", "auto": False, "clips": ["clip-01"]}
    assert nxt.instructions(state, tmp_path)["tema_central"][0] == "Cura nos relacionamentos"
