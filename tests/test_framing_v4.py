"""Enquadramento motor 4: detector sempre achado, falha visível, olhar pelo rosto, voz + boca, culto sem pulos,
pontos com o rosto/olhar/plano aberto para a composição de duas câmeras."""

from __future__ import annotations

import numpy as np
import pytest

from clipforge import framing


@pytest.fixture(autouse=True)
def todas_as_etapas(monkeypatch):
    monkeypatch.setattr(framing, "ACTIVE", set(framing.DEFAULT))


def test_detector_tem_reserva_no_repositorio():
    assert framing.MODEL_PATHS[-1].parts[-3:] == ("vendor", "models", "yolov5n.onnx")
    assert framing.MODEL in framing.MODEL_PATHS


def _face(turn: int) -> np.ndarray:
    """Cabeça sintética: pele deslocada para o lado do olhar, cabelo escuro do outro."""
    img = np.full((200, 200, 3), 40, dtype=np.uint8)
    skin = np.array([200, 150, 120], dtype=np.uint8)
    x0 = 90 if turn > 0 else 30 if turn < 0 else 60
    img[20:110, x0:x0 + 80] = skin
    return img


def test_olhar_pelo_rosto():
    head = [0.0, 0.0, 1.0, 1.0]
    assert framing._face_turn(_face(1), head) > framing.TURN_MIN
    assert framing._face_turn(_face(-1), head) < -framing.TURN_MIN
    assert abs(framing._face_turn(_face(0), head)) < framing.TURN_MIN
    # Rosto no centro do quadro mas virado para a direita: vai para o terço esquerdo (antes ficava no centro).
    assert framing._gaze(0.5, [0.12, 0.14, 0.11]) == 1
    assert framing._gaze(0.5, [-0.2, -0.22]) == -1
    assert framing._gaze(0.35, []) == 1  # sem rosto legível: pelo espaço livre, como antes


def _det(x, h=0.8, lum=80.0, sharp=4.0, sig=None):
    return {"bx": x, "height": h, "top": 0.1, "head": None, "lum": lum, "sharp": sharp, "sig": sig}


def _sig(i):
    v = np.zeros(64, dtype=np.float32)
    v[i] = 1.0
    return v


def test_culto_letreiro_atras_nao_tira_o_pregador():
    # Pregador (bege) anda devagar; uma pessoa no fundo com letreiro claro atrás parece "mais nítida" e o filtro de
    # figurantes descartaria o pregador. A câmera continua nele.
    pregador, fundo = _sig(10), _sig(40)
    samples = [(i * 0.5, [_det(0.5 + 0.005 * i, h=0.85, lum=60, sharp=1.0, sig=pregador)]
                + ([_det(0.15, h=0.6, lum=200, sharp=9.0, sig=fundo)] if i >= 8 else [])) for i in range(30)]
    pts = framing._follow(samples)
    assert all(abs(x - (0.5 + 0.005 * i)) < 0.03 for i, (_, x, _, _) in enumerate(pts))


def test_culto_cantora_cruzando_nao_rouba_a_camera():
    pregador, cantora = _sig(10), _sig(40)
    samples = []
    for i in range(40):
        t = i * 0.5
        px = 0.45 - 0.01 * i               # pregador anda para a esquerda
        samples.append((t, [_det(px, h=0.84, sig=pregador), _det(0.2, h=0.6, sig=cantora)]))
    samples[20] = (10.0, [_det(0.2, h=0.6, sig=cantora)])  # uma amostra sem o pregador detectado
    pts = framing._follow(samples)
    xs = [x for _, x, _, _ in pts]
    assert min(xs) > 0.03 and all(abs(x - 0.2) > 0.02 or abs(x - (0.45 - 0.01 * i)) < 0.03 for i, x in enumerate(xs))
    assert sum(cut for *_, cut in pts) == 1


def test_voz_decide_quando_e_boca_decide_de_quem():
    fps = 30
    ts = np.arange(0, 20, 1 / fps)
    rng = np.random.default_rng(0)
    e = 0.2 + 0.05 * rng.random((len(ts), 2))
    # Voz 7 = pessoa da direita (índice 1) de 0 a 9 s; voz 3 = esquerda de 9 a 9,9 s (pergunta curta) e de 10 a 20 s.
    voices = [(0.0, 9.0, 7), (9.0, 9.9, 3), (10.0, 20.0, 3)]
    for a, b, v in voices:
        m = (ts >= a) & (ts < b)
        e[m, 1 if v == 7 else 0] += 1.0 + rng.random(m.sum())
    owner = framing._voice_owner(e, ts, voices, np.ones(len(ts), dtype=bool))
    assert owner == {7: 1, 3: 0}
    turns = framing._turns_by_voice(0.0, 20.0, voices, owner, None, 1)
    assert [w for _, w in turns] == [1, 0]
    assert 8.8 <= turns[1][0] <= 9.0  # corta já na pergunta curta (0,9 s), não 1,2 s depois


def test_voz_sem_dono_claro_volta_para_a_boca(monkeypatch):
    ts = np.arange(0, 10, 1 / 30)
    e = np.full((len(ts), 2), 0.3)
    monkeypatch.setattr(framing, "_mouth_energy", lambda *a, **k: (ts, e))
    called = []
    monkeypatch.setattr(framing, "_active_speaker_mouth", lambda *a, **k: called.append(1) or [(0.0, 0)])
    people = [framing.Person(bx=[0.2] * 3, height=0.8), framing.Person(bx=[0.8] * 3, height=0.8)]
    assert framing._active_speaker(None, 0.0, 10.0, people, [(0.0, 10.0)], None, [(0.0, 10.0, 1)]) == [(0.0, 0)]
    assert called


def test_track_at_aceita_motor_antigo_sem_fx():
    old = [{"ts": 0.0, "cx": 0.3, "cy": 0.4}, {"ts": 2.0, "cx": 0.5, "cy": 0.4}]
    assert framing.track_at(old, 1.0, "fx") == pytest.approx(0.4)
    assert framing.track_hold(old, 1.0, "wide", 0) == 0
    new = [{"ts": 0.0, "cx": 0.3, "wide": 1, "gz": 1}, {"ts": 1.999, "cx": 0.3, "wide": 1, "gz": 1},
           {"ts": 2.0, "cx": 0.5, "wide": 0, "gz": -1}]
    assert framing.track_hold(new, 1.5, "wide") == 1 and framing.track_hold(new, 2.5, "gz") == -1


def test_falha_do_enquadramento_aparece_no_painel(tmp_path):
    from clipforge import clip_editor as ce

    pdir = ce.preview_dir(tmp_path, "c")
    pdir.mkdir(parents=True, exist_ok=True)
    assert ce.framing_warning(tmp_path, "c") is None
    ce.framing_failed(tmp_path, "c", FileNotFoundError("Modelo ONNX de detecção não encontrado em: x"))
    w = ce.framing_warning(tmp_path, "c")
    assert w and "doctor" in w and "câmera no centro" in w


def test_remap_leva_plano_aberto_e_olhar(tmp_path, monkeypatch):
    from clipforge import clip_editor as ce
    from clipforge.runtime import write_json

    pdir = ce.preview_dir(tmp_path, "c")
    pdir.mkdir(parents=True, exist_ok=True)
    write_json(pdir / "track-source.json", {"engine": framing.ENGINE, "shots": [], "points": [
        {"ts": 10.0, "cx": 0.21, "cy": 0.36, "fx": 0.16, "gz": 1, "wide": 1},
        {"ts": 14.999, "cx": 0.21, "cy": 0.36, "fx": 0.16, "gz": 1, "wide": 1},
        {"ts": 15.0, "cx": 0.47, "cy": 0.2, "fx": 0.42, "gz": 1, "wide": 0},
        {"ts": 20.0, "cx": 0.47, "cy": 0.2, "fx": 0.42, "gz": 1, "wide": 0}]})
    monkeypatch.setattr(ce, "_plan_path", lambda job: tmp_path / "nao-existe.json")
    out = ce._remap_track(tmp_path, "c", [{"start": 12.0, "end": 18.0}])
    assert out[0]["wide"] == 1 and out[0]["fx"] == pytest.approx(0.16)
    late = [p for p in out if p["t"] > 3.5]
    assert late and all(p["wide"] == 0 for p in late)
