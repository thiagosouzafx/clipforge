"""Imagens e transições escolhidas pela IA, ligadas por execução no briefing e aplicadas sem LLM (auto_media)."""

import json
from pathlib import Path
from unittest import mock

from clipforge import auto_media, curate, media_search, next as nxt, prompts
from clipforge import clip_editor as ce
from clipforge.runtime import read_json, write_json
from tests import test_review_and_contact_sheets as panel_tests
from tests.test_imagens_transicoes import _png
from tests.test_next_steps import make_job

BRIEFING = {"objetivo": "reels", "publico": "igreja", "quantidade": None, "duracao": {"modo": "natural"},
            "edicao": "natural", "modelo_hook": "minimal", "rotulo": ""}
# Fala do corte (fonte 10–18 s): "Eu não desisto. Quando cheguei em Jerusalém, a cidade antiga brilhava."
SPOKEN = [("Eu", 10.0), ("não", 10.4), ("desisto.", 10.9), ("Quando", 12.0), ("cheguei", 12.4), ("em", 12.9),
          ("Jerusalém,", 13.1), ("a", 13.8), ("cidade", 14.0), ("antiga", 14.5), ("brilhava.", 15.0)]
ITEM = {"source": "openverse", "url": "https://img.example/jerusalem.jpg", "thumb": "", "page": "https://p",
        "credit": "Fulano", "license": "CC BY", "width": 1600, "height": 900}


def _job(tmp: Path, *, imagens: str = "auto", transicoes: str = "nao", props: list | None = None) -> Path:
    job = panel_tests.TestReviewPanelB2._build_fixture_job(None, tmp)  # type: ignore[arg-type]
    words = [{"word": w, "start": t, "end": t + 0.35, "source_start": t, "source_end": t + 0.35} for w, t in SPOKEN]
    write_json(job / "transcript.json", {"language": "pt", "duration_seconds": 60.0, "segments": [
        {"id": 0, "start": 10.0, "end": 15.4, "source_start": 10.0, "source_end": 15.4,
         "text": " ".join(w for w, _ in SPOKEN), "words": words}]})
    write_json(job / "briefing.json", {**BRIEFING, "imagens": imagens, "transicoes": transicoes})
    f = auto_media.proposals_file(job)
    f.parent.mkdir(parents=True, exist_ok=True)
    write_json(f, {"clip-01": props if props is not None else [
        {"frase": "quando cheguei em JERUSALEM", "busca": ["Jerusalem old city"], "posicao": "top", "dur": 3}]})
    return job


def _fake_download(item, dest, **kw):
    out = Path(dest).with_suffix(".png")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(_png())
    return out


def _clip(job: Path) -> dict:
    return next(c for c in read_json(job / "edit-plan.json")["clips"] if c["id"] == "clip-01")


def _set_edl(job: Path, ranges: list[dict]) -> None:
    d = ce.preview_dir(job, "clip-01")
    d.mkdir(parents=True, exist_ok=True)
    write_json(d / "edl.json", {"fps": 30, "ranges": ranges,
                                "total_duration_s": sum(r["end"] - r["start"] for r in ranges)})


def test_acha_frase_sem_ligar_para_acento_pontuacao_e_maiusculas():
    tr = {"segments": [{"words": [{"word": w, "start": t} for w, t in SPOKEN]}]}
    assert auto_media.find_phrase(tr, 10.0, 18.0, "QUANDO cheguei em jerusalem!") == 12.0
    assert auto_media.find_phrase(tr, 10.0, 18.0, "a cidade antiga brilhava") == 13.8
    assert auto_media.find_phrase(tr, 13.0, 18.0, "quando cheguei em jerusalém") is None  # começa antes do corte
    assert auto_media.find_phrase(tr, 10.0, 18.0, "cheguei em Roma") is None


def test_aplica_imagem_no_tempo_da_frase_sem_mexer_na_aprovacao(tmp_path):
    job = _job(tmp_path)
    with mock.patch.object(media_search, "search_candidates", return_value={"items": [ITEM], "errors": {}}) as sc, \
            mock.patch.object(media_search, "download_image", side_effect=_fake_download):
        res = auto_media.apply(job)
    assert res["avisos"] == [] and res["imagens"] == [{"clip": "clip-01", "frase": "quando cheguei em JERUSALEM"}]
    assert sc.call_args.args[0] == "Jerusalem old city"
    clip = _clip(job)
    (seg,) = clip["presentation"]["imageSegments"]
    assert seg["id"].startswith("auto-") and seg["layout"] == "top" and seg["credit"] == "Fulano"
    assert abs(seg["sourceStart"] - 11.9) < 0.01 and abs(seg["sourceEnd"] - 14.9) < 0.01
    assert (job / seg["src"]).is_file()
    assert clip["human_decision"] == "pending" and "edited_at" not in ce.load_meta(job, "clip-01")
    assert ce.player_props(job, "clip-01")["editData"]["images"][0]["layout"] == "top"


def test_idempotente_nao_repete_nem_busca_de_novo(tmp_path):
    job = _job(tmp_path)
    with mock.patch.object(media_search, "search_candidates", return_value={"items": [ITEM], "errors": {}}) as sc, \
            mock.patch.object(media_search, "download_image", side_effect=_fake_download):
        auto_media.apply(job)
        assert auto_media.pending(job) == {}
        again = auto_media.apply(job)
    assert sc.call_count == 1 and again["imagens"] == []
    assert len(_clip(job)["presentation"]["imageSegments"]) == 1


def test_frase_em_trecho_cortado_e_pulada_com_aviso(tmp_path):
    job = _job(tmp_path)
    _set_edl(job, [{"start": 10.0, "end": 11.8}, {"start": 14.0, "end": 18.0}])  # "quando cheguei..." saiu
    with mock.patch.object(media_search, "search_candidates") as sc:
        res = auto_media.apply(job)
    sc.assert_not_called()
    assert "trecho cortado" in res["avisos"][0]
    assert not _clip(job)["presentation"].get("imageSegments")
    assert auto_media.pending(job) == {}  # tentada: não volta a girar


def test_falha_de_busca_vira_aviso_e_nao_derruba(tmp_path):
    job = _job(tmp_path)
    with mock.patch.object(media_search, "search_candidates", side_effect=OSError("sem internet")):
        res = auto_media.apply(job)
    assert res["ok"] and "sem internet" in res["avisos"][0]
    assert auto_media.warnings(job) == res["avisos"]
    with mock.patch.object(media_search, "search_candidates", return_value={"items": [], "errors": {}}):
        job2 = _job(tmp_path / "b")
        res2 = auto_media.apply(job2)
    assert "nenhuma imagem boa" in res2["avisos"][0]


def test_nao_cobre_imagem_posta_pelo_usuario(tmp_path):
    job = _job(tmp_path)
    ce.save_clip(job, "clip-01", presentation={"imageSegments": [
        {"id": "img-1", "sourceStart": 12.5, "sourceEnd": 14.0, "src": "x.png", "layout": "bottom"}]})
    with mock.patch.object(media_search, "search_candidates") as sc:
        res = auto_media.apply(job)
    sc.assert_not_called()
    assert "já há uma imagem" in res["avisos"][0]
    assert [s["id"] for s in _clip(job)["presentation"]["imageSegments"]] == ["img-1"]


def test_opcao_desligada_nao_aplica(tmp_path):
    job = _job(tmp_path, imagens="nao")
    assert auto_media.pending(job) == {}
    (job / "briefing.json").unlink()  # briefing antigo/ausente: desligado
    assert auto_media.pending(job) == {}


def test_transicoes_auto_nao_sobrescreve_escolha_do_usuario(tmp_path):
    job = _job(tmp_path / "a", imagens="nao", transicoes="auto", props=[])
    assert auto_media.pending(job) == {"transicoes": ["clip-01"]}
    auto_media.apply(job)
    t = _clip(job)["presentation"]["transitions"]
    assert t["effect"] == "flash" and t["sound"] == "auto" and t["volume"] == 35
    assert t["at"] == {"images": True, "cameras": True, "cuts": False}
    assert auto_media.pending(job) == {}

    job2 = _job(tmp_path / "b", imagens="nao", transicoes="auto", props=[])
    ce.set_transitions(job2, "clip-01", {"effect": "whip", "at": {"images": False}})
    auto_media.apply(job2)
    t2 = _clip(job2)["presentation"]["transitions"]
    assert t2["effect"] == "whip" and t2["at"]["images"] is False


def test_next_roda_o_passo_imagens_depois_do_dress(tmp_path):
    job = _job(tmp_path, transicoes="auto")
    (job / "map.md").write_text("# Mapa\n", encoding="utf-8")
    import os
    t = (job / "transcript.json").stat().st_mtime + 5
    os.utime(job / "map.md", (t, t))
    with mock.patch.object(ce, "is_dressed", return_value=True), \
            mock.patch("clipforge.descoberta.step", return_value=None):
        assert nxt.detect(job)["phase"] == "imagens"
        with mock.patch.object(media_search, "search_candidates", side_effect=OSError("off")):
            auto_media.apply(job)
        assert nxt.detect(job)["phase"] == "approve"
        out = nxt.instructions(nxt.detect(job), job)
    assert any("off" in a for a in out.get("avisos", []))


def test_escolha_da_candidata():
    items = [{"url": "https://a/x.svg"}, {"url": "https://a/pequena.jpg", "width": 400, "height": 300},
             {"url": "https://a/retrato.jpg", "width": 900, "height": 1600},
             {"url": "https://a/sem-tamanho.jpg"}, {"url": "https://a/paisagem.jpg", "width": 1600, "height": 900}]
    top = [i["url"].rsplit("/", 1)[1] for i in auto_media.pick_candidate(items, "top")]
    assert top == ["paisagem.jpg", "sem-tamanho.jpg", "retrato.jpg"]
    full = [i["url"].rsplit("/", 1)[1] for i in auto_media.pick_candidate(items, "full")]
    assert full == ["retrato.jpg", "sem-tamanho.jpg", "paisagem.jpg"]


def test_valida_propostas_do_criativo():
    ok, probs = auto_media.clean_proposals([
        {"frase": "quando cheguei em Jerusalém", "busca": "Jerusalem", "posicao": "bottom", "dur": 4},
        {"frase": "curta", "busca": "x"},
        {"frase": "a cidade antiga brilhava", "busca": [], "dur": 9, "posicao": "lado"},
    ])
    assert ok == [{"frase": "quando cheguei em Jerusalém", "busca": ["Jerusalem"], "posicao": "bottom", "dur": 4.0}]
    assert any("frase" in p for p in probs) and any("busca" in p for p in probs) and any("dur" in p for p in probs)
    assert auto_media.clean_proposals(None) == ([], [])
    assert auto_media.clean_proposals([])[0] == []
    many, probs = auto_media.clean_proposals([{"frase": "um dois tres", "busca": "x"}] * 5)
    assert len(many) == 3 and probs


def test_briefing_valida_as_opcoes():
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        job = Path(tmp)
        assert curate.briefing(job, BRIEFING)["ok"]  # sem as chaves: vale "nao"
        assert auto_media.options(job) == {"imagens": "nao", "transicoes": "nao"}
        assert curate.briefing(job, {**BRIEFING, "imagens": "auto", "transicoes": "nao"})["ok"]
        assert auto_media.options(job) == {"imagens": "auto", "transicoes": "nao"}
        bad = curate.briefing(job, {**BRIEFING, "imagens": "sim", "transicoes": "talvez"})
        assert not bad["ok"] and len([e for e in bad["errors"] if "nao ou auto" in e]) == 2


def test_criativo_pede_imagens_so_com_a_opcao_e_grava_as_propostas(tmp_path):
    job = make_job(tmp_path)
    curate.briefing(job, {**BRIEFING, "imagens": "auto"})
    cid = curate.init(job, [{"title": "Esperança", "start": 10.0, "end": 60.0, "central_idea": "x",
                             "reviewer_id": "a"}], snap=False)["created"][0]
    plan = read_json(job / "edit-plan.json")
    text = Path(prompts.creative(job, plan["clips"], {})["prompt"]).read_text(encoding="utf-8")
    assert '"images"' in text and "nenhuma" in text and "${" not in text
    curate.briefing(job, BRIEFING)
    text = Path(prompts.creative(job, plan["clips"], {})["prompt"]).read_text(encoding="utf-8")
    assert '"images"' not in text and "${" not in text

    curate.review(job, "B", "b", [{"id": cid, "status": "passa"}])
    curate.review(job, "C", "c", [{"id": cid, "status": "passa"}])
    res = curate.creative(job, [{"id": cid, "hook_lines": ["A ESPERANÇA"], "cover_at": 1.0,
                                 "emphasis": [{"word": "esperança", "near": 12}, {"word": "desistiu", "near": 13}],
                                 "images": [{"frase": "o machado emprestado volta", "busca": "axe", "dur": 3},
                                            {"frase": "x", "busca": "y"}]}])
    assert "avisos_imagens" in res and not any("images" in e for e in res["errors"])
    saved = json.loads(auto_media.proposals_file(job).read_text(encoding="utf-8"))
    assert saved[cid] == [{"frase": "o machado emprestado volta", "busca": ["axe"], "posicao": "top", "dur": 3.0}]
    curate.creative(job, [{"id": cid, "cover_at": 1.0}])  # resposta sem o campo: mantém as propostas
    assert json.loads(auto_media.proposals_file(job).read_text(encoding="utf-8"))[cid] == saved[cid]
