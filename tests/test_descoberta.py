"""Curadoria por partes: divisão, piso, leitura medida, rodada extra, destaques depois do A e lotes de revisão."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from clipforge import curate, descoberta, next as nxt, prompts
from tests.test_next_steps import make_job

BRIEFING = {"objetivo": "reels", "publico": "igreja", "quantidade": None, "duracao": {"modo": "natural"},
            "edicao": "natural", "modelo_hook": "minimal", "rotulo": ""}


def blocks(*minutes, gap=0.0):
    out, t = [], 0.0
    for i, m in enumerate(minutes):
        out.append({"id": f"B{i + 1:02d}", "start": t, "end": t + m * 60})
        t += (m + gap) * 60
    return out


def big_job(tmp_path: Path, minutes: int = 60) -> Path:
    """Job com blocos de 5 min e transcrição mínima (uma frase a cada 10 s)."""
    job = tmp_path / "job com espaço"
    job.mkdir()
    segs = [{"id": i, "start": i * 10.0, "end": i * 10 + 9.5, "text": f"Frase {i}.",
             "words": [{"word": " Frase", "start": i * 10.0, "end": i * 10 + 4.0},
                       {"word": f" {i}.", "start": i * 10 + 5.0, "end": i * 10 + 9.5}]} for i in range(minutes * 6)]
    (job / "transcript.json").write_text(json.dumps({"language": "pt", "segments": segs}), encoding="utf-8")
    (job / "source.json").write_text(json.dumps({"inspection": {
        "source_path": "fonte.mp4", "duration_seconds": minutes * 60 + 1, "sha256": "0" * 64,
        "video_streams": [{"width": 1920, "height": 1080, "fps": 30}]}}), encoding="utf-8")
    (job / "map.md").write_text("# Mapa\n", encoding="utf-8")
    (job / "triage.json").write_text(json.dumps({"blocks": blocks(*[5] * (minutes // 5))}), encoding="utf-8")
    assert curate.briefing(job, BRIEFING)["ok"]
    return job


def answer(job: Path, name: str, starts, length=40.0) -> Path:
    f = prompts.curadoria_dir(job) / f"{name}.json"
    f.write_text(json.dumps([{"title": f"Corte {s:.0f}", "start": s, "end": s + length, "central_idea": f"ideia {s}"}
                             for s in starts]), encoding="utf-8")
    return f


def ask(job: Path) -> dict:
    return nxt.instructions(nxt.detect(job), job)


# ---------------------------------------------------------------- partes e piso

@pytest.mark.parametrize("minutes,parts", [([5] * 18, 4), ([5] * 3, 1), ([2], 1), ([5] * 5, 1), ([5] * 8, 2), ([50], 1), ([5] * 6, 2)])
def test_split_count(minutes, parts):
    assert len(descoberta.split(blocks(*minutes), {})) == parts


def test_split_cuts_only_between_blocks_and_ignores_silence():
    bl = blocks(*[5] * 12, gap=10)  # 60 min de fala espalhados em 3 h
    parts = descoberta.split(bl, {})
    assert len(parts) == 3 and [p["fala"] for p in parts] == [1200.0] * 3
    assert [b for p in parts for b in p["blocos"]] == [[b["start"], b["end"]] for b in bl]
    assert descoberta.split([], {}) == []


def test_floor_is_20_per_hour_and_requested_number_is_a_minimum():
    bl = blocks(*[5] * 12)
    assert [p["min"] for p in descoberta.split(bl, {})] == [7, 7, 7]  # 20 por hora, arredondado para cima
    assert [p["min"] for p in descoberta.split(bl, {"piso_por_hora": 30})] == [10, 10, 10]
    for q in (15, {"min": 15}):
        assert [p["min"] for p in descoberta.split(bl, {"quantidade": q})] == [5, 5, 5]
    assert descoberta.requested_min({"quantidade": None}) is None


def test_blocks_come_from_the_map_when_there_is_no_triage(tmp_path):
    (tmp_path / "map.md").write_text("# Mapa\n\nB01 01:00-03:30 (150s) ★★ x\nB02 1:02:00-1:04:00 (120s) ★ y\n",
                                     encoding="utf-8")
    got = descoberta.load_blocks(tmp_path)
    assert [(b["start"], b["end"]) for b in got] == [(60, 210), (3720, 3840)]


@pytest.mark.parametrize("q,good", [(None, True), (15, True), ({"min": 15}, True), (0, False), (True, False),
                                    ({"min": 5, "max": 9}, False), ({}, False), ("15", False)])
def test_briefing_quantity(tmp_path, q, good):
    assert curate.briefing(tmp_path, {**BRIEFING, "quantidade": q})["ok"] is good


# ---------------------------------------------------------------- leitura

def test_coverage_is_the_union_of_reads_inside_the_part():
    part = descoberta.split(blocks(5, 5, 5, 5), {})[0]
    assert descoberta.coverage(part, []) == 0
    assert descoberta.coverage(part, [(0, 300), (200, 600), (5000, 9000)]) == pytest.approx(0.5)
    assert descoberta.unread(part, [(0, 300), (590, 1200)]) == [(300, 590)]
    assert descoberta.unread(part, [(0, 595), (600, 1200)]) == []


def test_parallel_readers_do_not_lose_log_lines(tmp_path):
    job = big_job(tmp_path, 10)
    cmd = [sys.executable, "-m", "clipforge.evidence", "window", "--transcript", str(job / "transcript.json")]
    root = Path(__file__).resolve().parent.parent
    procs = [subprocess.Popen([*cmd, "--tag", f"A-parte{i}", "--start", "0", "--end", "60"], cwd=root,
                              stdout=subprocess.PIPE) for i in range(6)]
    for p in procs:
        out, _ = p.communicate()
        assert p.returncode == 0 and len(json.loads(out)["segments"]) == 6
    assert sorted(descoberta.reads(job)) == [f"A-parte{i}" for i in range(6)]
    folder = descoberta.folder(job)
    assert not (folder / "leituras.lock").exists()
    before = (folder / "leituras.jsonl").read_bytes()
    subprocess.run([*cmd, "--start", "0", "--end", "60"], cwd=root, check=True, capture_output=True)
    assert (folder / "leituras.jsonl").read_bytes() == before  # sem --tag, nada muda


def test_damaged_log_lines_are_ignored(tmp_path):
    descoberta.log_read(tmp_path / "transcript.json", "A-parte1", 0, 10)
    with (descoberta.folder(tmp_path) / "leituras.jsonl").open("a", encoding="utf-8") as f:
        f.write('{"tag": "A-par\n[1]\n')
    assert descoberta.reads(tmp_path) == {"A-parte1": [(0.0, 10.0)]}


# ---------------------------------------------------------------- fluxo

def test_weak_part_gets_one_extra_round_then_authors(tmp_path):
    job = big_job(tmp_path)
    out = ask(job)
    assert out["step"] == "A" and [t["papel"] for t in out["subagents"]] == ["A parte 1", "A parte 2", "A parte 3"]
    text = Path(out["subagents"][1]["prompt"]).read_text(encoding="utf-8")
    assert "${" not in text and "Esta parte vai de 1200 a 2400 s" in text and "Mínimo nesta parte: 7 cortes" in text
    assert "--tag A-parte2" in text and "Não há máximo" in text and "10 por hora" not in text
    assert f'"{(job / "transcript.json").as_posix()}"' in text and f'--job-dir "{job.as_posix()}"' in out["then"]

    tr = job / "transcript.json"
    descoberta.log_read(tr, "A-parte1", 0, 1200)
    descoberta.log_read(tr, "A-parte2", 1200, 1500)  # 25% lida
    descoberta.log_read(tr, "A-parte3", 2400, 3600)
    files = [answer(job, "A-parte1", range(0, 1120, 150)), answer(job, "A-parte2", range(1200, 2300, 150)),
             answer(job, "A-parte3", [2400, 2500])]  # bem lida, mas abaixo do mínimo
    res = curate.init_files(job, files, snap=False)
    assert res["ok"], res
    assert [p["lido_pct"] for p in res["descoberta"]["partes"]] == [100, 25, 100]
    assert res["descoberta"]["avisos"] == []  # a rodada extra ainda não aconteceu

    out = ask(job)
    assert out["phase" if "phase" in out else "step"] == "A extra"
    assert [t["papel"] for t in out["subagents"]] == ["A parte 2 (extra)", "A parte 3 (extra)"]
    p2, p3 = (Path(t["prompt"]).read_text(encoding="utf-8") for t in out["subagents"])
    assert "Ainda não lidos (segundos da fonte): 1500–2400" in p2 and "1200–1240" in p2 and "Traga só cortes novos" in p2
    assert "Mínimo nesta passada: 5 cortes novos" in p3 and "2400–2440, 2500–2540" in p3

    res = curate.init_files(job, [answer(job, "A-parte2-extra", []), answer(job, "A-parte3-extra", [2700])], snap=False)
    assert res["ok"] and len(res["created"]) == 1
    assert [a.split(" (")[0] for a in res["descoberta"]["avisos"]] == ["Parte 2", "Parte 3"]  # só uma rodada extra
    assert json.loads((descoberta.folder(job) / "resumo.json").read_text(encoding="utf-8"))["candidatos"] == 19

    out = ask(job)
    assert out["step"] == "autores" and len(out["subagents"]) == 3
    text = Path(out["subagents"][0]["prompt"]).read_text(encoding="utf-8")
    assert "${" not in text and "Não use estes trechos" in text and "2700–2740" in text
    voices = [answer(job, f"autor-{v}", [s], 60) for v, s in zip(descoberta.VOICES, (3000, 3100, 3200))]
    assert curate.init_files(job, voices, snap=False)["ok"]

    out = ask(job)
    assert out["step"] == "revisão B" and len(out["subagents"]) == 2 and out["then"].count("--verdicts") == 2
    assert len(out["avisos"]) == 2 and len(out["clips"]) == 22
    packs = [json.loads((descoberta.folder(job) / f"pacote-B-lote{i}.json").read_text(encoding="utf-8")) for i in (1, 2)]
    assert [len(p["candidates"]) for p in packs] == [11, 11]
    lots = [prompts.curadoria_dir(job) / f"B-lote{i}.json" for i in (1, 2)]
    lots[0].write_text(json.dumps([{"id": c["id"], "status": "passa"} for c in packs[0]["candidates"]]), encoding="utf-8")
    res = curate.review_files(job, "B", lots)  # o lote 2 não chegou: o 1 entra e o next pede só o resto
    assert not res["ok"] and len(res["passed"]) == 11
    assert ask(job)["clips"] == [c["id"] for c in packs[1]["candidates"]]


def test_no_read_log_at_all_does_not_force_an_extra_round(tmp_path):
    job = big_job(tmp_path, 20)
    ask(job)
    curate.init_files(job, [answer(job, "A-parte1", range(0, 1120, 150))], snap=False)
    assert ask(job)["step"] == "autores"


def test_repeating_init_does_not_duplicate_and_broken_file_is_asked_again(tmp_path):
    job = big_job(tmp_path, 40)
    ask(job)
    one, two = answer(job, "A-parte1", range(0, 1120, 150)), prompts.curadoria_dir(job) / "A-parte2.json"
    two.write_text("desculpe, não consegui", encoding="utf-8")
    res = curate.init_files(job, [one, two], snap=False)
    assert not res["ok"] and len(res["created"]) == 8 and "A-parte2.json" in res["errors"][0]
    assert [t["papel"] for t in ask(job)["subagents"]] == ["A parte 2"]
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    plan["clips"][0]["source_start_seconds"] += 6  # borda movida depois (snap)
    (job / "edit-plan.json").write_text(json.dumps(plan), encoding="utf-8")
    res = curate.init_files(job, [one, answer(job, "A-parte2", range(1200, 2300, 150))], snap=False)
    assert res["ok"] and len(res["created"]) == 8 and len(res["repeated"]) == 8


def test_near_equal_spans_are_merged_but_overlap_is_allowed(tmp_path):
    job = big_job(tmp_path, 20)
    cands = [{"title": t, "start": a, "end": b, "central_idea": "x", "reviewer_id": "a"}
             for t, a, b in (("Um", 100, 160), ("Quase igual", 102, 158), ("Sobrepõe", 120, 200))]
    res = curate.init(job, cands, snap=False)
    assert len(res["created"]) == 2 and "Quase igual" in res["repeated"][0]


def test_cut_starting_at_zero_is_valid_and_missing_start_is_an_error(tmp_path):
    job = big_job(tmp_path, 20)
    ok = {"title": "X", "start": 0, "end": 60, "central_idea": "x", "reviewer_id": "a"}
    res = curate.init(job, [ok, {k: v for k, v in ok.items() if k != "start"}], snap=False)
    assert len(res["created"]) == 1 and "faltam start" in res["errors"][0]


def test_no_candidates_ends_with_a_clear_step(tmp_path):
    job = big_job(tmp_path, 20)
    ask(job)
    assert curate.init_files(job, [answer(job, "A-parte1", [])], snap=False)["ok"]
    assert ask(job)["step"] == "A extra"
    curate.init_files(job, [answer(job, "A-parte1-extra", [])], snap=False)
    assert ask(job)["step"] == "sem cortes"


def test_old_jobs_keep_their_phase(tmp_path):
    job = make_job(tmp_path)
    curate.briefing(job, BRIEFING)
    curate.init(job, [{"title": "X", "start": 10.0, "end": 60.0, "central_idea": "x", "reviewer_id": "a"}], snap=False)
    assert nxt.detect(job)["phase"] == "review" and "descoberta" not in curate.status(job)


def test_second_revisar_becomes_a_restorable_rejection(tmp_path):
    job = big_job(tmp_path, 20)
    cid = curate.init(job, [{"title": "X", "start": 10.0, "end": 60.0, "central_idea": "x", "reviewer_id": "a"}],
                      snap=False)["created"][0]
    assert curate.review(job, "B", "b", [{"id": cid, "status": "revisar", "note": "falta o fim"}])["revise"] == [cid]
    res = curate.review(job, "B", "b", [{"id": cid, "status": "revisar", "note": "ainda falta"}])
    assert res["rejected"] == [cid] and not res["revise"]
    clip = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))["clips"][0]
    assert clip["reviews"][-1]["status"] == "rejeitar" and "revisar repetido" in clip["reviews"][-1]["notes"][0]


@pytest.mark.parametrize("words,good", [(22, False), (23, True), (32, True), (33, False)])
def test_copy_tolerance(words, good):
    from clipforge.publication import CTA, publication_blocks
    second = " ".join(["palavra"] * (27 - len(CTA.split()))) + " " + CTA
    item = {"filename": "a.mp4", "title": "T", "paragraphs": [" ".join(["palavra"] * words), second]}
    if good:
        publication_blocks([item], ["a.mp4"])
    else:
        with pytest.raises(ValueError):
            publication_blocks([item], ["a.mp4"])
