"""Bateria de enquadramento: casos coerentes e placar certo (sem vídeo; o detector real roda pela linha de comando)."""

from clipforge import framing_bench as fb


def test_casos_da_bateria():
    cases = fb.load_cases()
    assert len(cases) == 17
    for c in cases:
        assert c["checks"] and c["ranges"] and c["pedido"]
        a, b = min(r[0] for r in c["ranges"]), max(r[1] for r in c["ranges"])
        assert all(a - 1e-3 <= ch[0] <= b + 1e-3 and 0 <= ch[1] <= 1 for ch in c["checks"])


def _track(points):
    out = []
    for t, cx in points:
        if out:
            out.append({"ts": t - 0.001, "cx": out[-1]["cx"], "cy": 0.4})
        out.append({"ts": t, "cx": cx, "cy": 0.4})
    return out


def test_placar_perfeito_e_trocas_erradas():
    case = {"ranges": [[0.0, 10.0]], "checks": [[t / 2, 0.2 if t < 10 else 0.8, 2] for t in range(21)]}
    perfeito = _track([(0.0, 0.2), (5.0, 0.8), (10.0, 0.8)])
    r = fb.score(case, perfeito)
    assert r["certo"] == 100.0 and r["aberto"] == 100.0 and r["trocas_erradas"] == 0
    ruim = _track([(0.0, 0.2), (2.0, 0.8), (5.0, 0.8), (10.0, 0.8)])  # pulou cedo para a outra pessoa
    r = fb.score(case, ruim)
    assert r["trocas_erradas"] == 1 and r["certo"] < 100


def test_terco_pelo_olhar():
    case = {"ranges": [[0.0, 2.0]], "checks": [[0.0, 0.4, 1]], "thirds": [[0.0, 0.4 + fb.THIRD], [2.0, 0.4 + fb.THIRD]]}
    assert fb.score(case, _track([(0.0, 0.4), (2.0, 0.4)]))["terco"] == 0.0
    assert fb.score(case, _track([(0.0, 0.4 + fb.THIRD), (2.0, 0.4 + fb.THIRD)]))["terco"] == 100.0
