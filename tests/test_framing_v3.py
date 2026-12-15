"""Enquadramento automático (motor 3): quem fala, anti-pulo, edição, figurantes, pessoa que anda e terço do olhar."""

from __future__ import annotations

import numpy as np
import pytest

from clipforge import framing


@pytest.fixture(autouse=True)
def todas_as_etapas(monkeypatch):
    monkeypatch.setattr(framing, "ACTIVE", set(framing.DEFAULT))


def _people(n=2):
    out = []
    for i in range(n):
        p = framing.Person(bx=[0.2 + 0.6 * i] * 3, cys=[0.3] * 3, height=0.8)
        p.head = [p.cx - 0.08, 0.1, p.cx + 0.08, 0.5]
        out.append(p)
    return out


def _fake(monkeypatch, talk, dur=20.0, fps=30, sync=True):
    """talk(t) -> índice de quem fala. Boca de quem fala oscila junto com a voz; a do outro, parada."""
    ts = np.arange(0, dur, 1 / fps)
    rng = np.random.default_rng(1)
    voice = np.abs(np.sin(ts * 2 * np.pi * 4)) + 0.05 * rng.random(len(ts))
    e = 0.2 + 0.05 * rng.random((len(ts), 2))
    for k, t in enumerate(ts):
        who = talk(t)
        if who is not None:
            e[k, who] += 2 * voice[k] if sync else 2 * rng.random()
    monkeypatch.setattr(framing, "_mouth_energy", lambda *a, **k: (ts, e))
    monkeypatch.setattr(framing, "_voice", lambda video, t: voice)
    return [(0.0, dur)]


def test_segue_quem_fala_e_troca_seco(monkeypatch):
    speech = _fake(monkeypatch, lambda t: 0 if t < 12 else 1)
    turns = framing._active_speaker(None, 0.0, 20.0, _people(), speech)
    assert [i for _, i in turns] == [0, 1]
    assert 11.5 <= turns[1][0] <= 13.0


def test_nao_pula_por_fala_curta(monkeypatch):
    # O outro solta um "sim" de 0,8 s no meio: menos que 1,2 s seguidos, não troca.
    speech = _fake(monkeypatch, lambda t: 1 if 8.0 <= t < 8.8 else 0)
    turns = framing._active_speaker(None, 0.0, 20.0, _people(), speech)
    assert [i for _, i in turns] == [0]


def test_trecho_cortado_na_edicao_nao_decide(monkeypatch):
    # Ele fala de 12 a 16 s, mas esse trecho saiu do corte: o enquadramento fica nela.
    speech = _fake(monkeypatch, lambda t: 1 if 12.0 <= t < 16.0 else 0)
    keep = [(0.0, 12.0), (16.0, 20.0)]
    assert [i for _, i in framing._active_speaker(None, 0.0, 20.0, _people(), speech, keep)] == [0]
    assert [i for _, i in framing._active_speaker(None, 0.0, 20.0, _people(), speech)] == [0, 1, 0]


def test_sync_mede_boca_junto_com_a_voz():
    t = np.arange(0, 3, 1 / 30)
    v = np.abs(np.sin(t * 2 * np.pi * 4))
    e = np.stack([v + 0.1, np.random.default_rng(3).random(len(t))], axis=1)
    c = framing._sync(e, v)
    assert c[0] > 0.9 and c[1] < 0.4


def _det(x, h=0.8, lum=80.0, sharp=4.0):
    return {"bx": x, "height": h, "top": 0.1, "head": None, "lum": lum, "sharp": sharp}


def test_segue_a_pessoa_principal_que_anda_e_ignora_o_fundo():
    # Pregador anda de 0,45 a 0,60; uma pessoa no escuro, desfocada, fica parada em 0,85.
    samples = [(i * 0.5, [_det(0.45 + 0.01 * i), _det(0.85, lum=30, sharp=1.0)]) for i in range(16)]
    pts = framing._follow(samples)
    assert all(abs(x - (0.45 + 0.01 * i)) < 0.02 for i, (_, x, _, _) in enumerate(pts))
    assert sum(cut for *_, cut in pts) == 1  # só o início


def test_figurante_some_na_deteccao(monkeypatch):
    dets = [{"box": [100, 50, 300, 500], "center_x": 200, "height": 450, "score": 0.9},
            {"box": [600, 50, 800, 500], "center_x": 700, "height": 450, "score": 0.9}]
    monkeypatch.setattr(framing, "detect_persons_in_frame", lambda *a, **k: dets)
    rgb = np.zeros((540, 960, 3), dtype=np.uint8)
    rgb[50:200, 100:300] = (np.arange(200) % 2 * 200)[None, :, None]  # rosto iluminado e nítido
    rgb[50:200, 600:800] = 20  # no escuro, sem detalhe
    ds = framing._people(rgb, refine=False)
    assert len(ds) == 2  # a detecção vê os dois; quem decide é o plano
    assert [round(d["bx"], 2) for d in framing._extras_out(ds)] == [0.21]


def test_rosto_no_terco_oposto_ao_olhar():
    assert framing._gaze(0.35) == 1 and framing._gaze(0.65) == -1 and framing._gaze(0.5) == 0
    assert framing.THIRD == pytest.approx((9 / 16) / (16 / 9) / 6)


def test_corte_aprovado_mantem_o_enquadramento_antigo(tmp_path, monkeypatch):
    from clipforge import clip_editor as ce
    from clipforge.runtime import read_json, write_json

    job = tmp_path
    (job / "_trabalho" / "proxies").mkdir(parents=True)
    pdir = ce.preview_dir(job, "c")
    pdir.mkdir(parents=True, exist_ok=True)
    old = {"engine": 2, "start": 9.0, "end": 21.0, "points": [{"ts": 9.0, "cx": 0.3, "cy": 0.4}]}
    write_json(pdir / "track-source.json", old)
    calls = []

    def fake(video, a, b, speech, keep=None):
        calls.append(keep)
        return {"engine": framing.ENGINE, "shots": [], "points": [{"t": a, "cx": 0.7, "cy": 0.4}]}

    monkeypatch.setattr(framing, "analyze", fake)
    monkeypatch.setattr(ce, "_transcript", lambda job, cid=None: {"segments": []})
    entry = {"proxy_filename": "c.mp4", "headroom_start": 5.0, "headroom_end": 25.0}
    ranges = [{"start": 10.0, "end": 14.0}, {"start": 16.0, "end": 20.0}]
    ce.ensure_source_track(job, "c", entry, 10.0, 20.0, ranges, refresh=False)
    assert read_json(pdir / "track-source.json") == old and not calls
    ce.ensure_source_track(job, "c", entry, 10.0, 20.0, ranges)
    new = read_json(pdir / "track-source.json")
    assert new["engine"] == framing.ENGINE and new["keep"] == [[10.0, 14.0], [16.0, 20.0]]
    assert calls == [[(5.0, 9.0), (11.0, 15.0)]]  # trechos do corte em tempo do proxy
