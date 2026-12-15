"""Bateria do enquadramento automático: mede o detector nos cortes que o usuário corrigiu à mão, sem render.

Cada caso (tests/fixtures/framing/*.json) guarda, a cada 0,5 s do corte editado (tempo da fonte), onde está a pessoa
que deveria aparecer, tirado do pedido de ajuste e da correção manual ("Quem aparece", framingLocks). A posição
de referência é medida uma vez, na criação do caso, e fica congelada: mudar o detector não muda o gabarito.

    python -m clipforge.framing_bench build --jobs E:/clipforge/jobs     # (re)cria os casos a partir do _spec.json
    python -m clipforge.framing_bench run --jobs E:/clipforge/jobs       # roda o detector atual e mostra a tabela

Métricas por corte:
  certo %       tempo com a pessoa certa no quadro 9:16 (centro do recorte a até 0,10 da largura dela)
  plano aberto %  o mesmo, só nos instantes com duas ou mais pessoas no plano (onde o detector decide)
  trocas erradas  trocas secas do detector (fora de corte de câmera certo) que caem na pessoa errada
  terço %       (só onde o pedido fala de olhar) rosto no terço oposto ao olhar
"""

from __future__ import annotations

import argparse
import inspect
import json
import sys
import time
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "framing"
SPEC = FIXTURES / "_spec.json"
STEP = 0.5
TOL = 0.10
CROP_W = (9 / 16) / (16 / 9)  # largura do recorte 9:16 numa fonte 16:9 (fração da largura)
THIRD = CROP_W / 6            # centro do recorte → terço: deslocamento do rosto
THIRD_TOL = 0.03
JUMP = 0.12


def _clamp(x: float) -> float:
    return min(1 - CROP_W / 2, max(CROP_W / 2, x))


def _side_at(rules: list[list[Any]], t: float) -> str | None:
    side = None
    for frm, s in rules:
        if float(frm) <= t + 1e-3:
            side = s
    return side


def _ref_people(proxy: Path, times: list[float]) -> dict[float, list[float]]:
    """Centro da cabeça das pessoas grandes em cada instante (tempo do proxy). Uma passada só pelo arquivo."""
    import av

    from .framing import _people

    out: dict[float, list[float]] = {}
    pending = sorted(times)
    with av.open(str(proxy)) as c:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        tb = float(s.time_base)
        c.seek(int(max(0.0, pending[0] - 1.0) / tb), stream=s)
        for f in c.decode(s):
            if not pending:
                break
            if f.pts is None or float(f.pts * tb) < pending[0]:
                continue
            rgb = f.to_ndarray(format="rgb24")
            ppl = _people(rgb, refine=True)
            xs = sorted(round(((d["head"][0] + d["head"][2]) / 2) if d["head"] else d["bx"], 4) for d in ppl)
            t = float(f.pts * tb)
            while pending and pending[0] <= t + 1e-6:
                out[pending.pop(0)] = xs
    return out


def _job_clip(jobs: Path, job: str, cid: str) -> tuple[Path, dict[str, Any]]:
    from .runtime import read_json

    jd = jobs / job
    plan = read_json(jd / "edit-plan.json")
    clip = next(c for c in plan["clips"] if c["id"] == cid or c["id"].startswith(cid + "-"))
    return jd, clip


def build_case(jobs: Path, item: dict[str, Any]) -> dict[str, Any]:
    from .clip_editor import _transcript, load_edl
    from .studio import load_proxy_manifest

    jd, clip = _job_clip(jobs, item["job"], item["clip"])
    cid = clip["id"]
    entry = {m["clip_id"]: m for m in load_proxy_manifest(jd)}[cid]
    h0, h1 = float(entry["headroom_start"]), float(entry["headroom_end"])
    ranges = [[round(float(r["start"]), 3), round(float(r["end"]), 3)] for r in load_edl(jd, clip)["ranges"]]
    rules = item.get("rules")
    origin = "pedido"
    if rules == "locks":
        rules = [[float(k["from"]), k["side"]] for k in (clip.get("presentation") or {}).get("framingLocks") or []]
        origin = "correção manual (Quem aparece)"
    times = [round(a + i * STEP, 3) for a, b in ranges for i in range(int((b - a) / STEP) + 1) if a + i * STEP <= b]
    ref = _ref_people(Path(jd / "_trabalho" / "proxies" / entry["proxy_filename"]), [t - h0 for t in times])
    checks, thirds = [], []
    for t in times:
        xs = ref.get(round(t - h0, 3)) or ref.get(t - h0) or []
        side = _side_at(rules, t)
        if not xs or side in (None, "auto"):
            continue
        if len(xs) == 1:
            cx = xs[0]
        elif side == "left":
            cx = xs[0]
        elif side == "right":
            cx = xs[-1]
        else:
            cx = min(xs, key=lambda x: abs(x - 0.5))
        checks.append([t, cx, len(xs)])
        if item.get("gaze") and len(xs) == 1:
            thirds.append([t, round(cx + (THIRD if item["gaze"] == "right" else -THIRD), 4)])
    a, b = min(r[0] for r in ranges), max(r[1] for r in ranges)
    speech = [[round(float(w.get("source_start", w["start"])), 3), round(float(w.get("source_end", w["end"])), 3)]
              for seg in _transcript(jd).get("segments", []) for w in seg.get("words") or []
              if float(w.get("source_end", w["end"])) >= a - 1 and float(w.get("source_start", w["start"])) <= b + 1]
    return {"job": item["job"], "clip": cid, "pedido": item.get("pedido") or "", "origem": origin, "rules": rules,
            "gaze": item.get("gaze"), "proxy": entry["proxy_filename"], "headroom": [h0, h1], "ranges": ranges,
            "speech": speech, "checks": checks, "thirds": thirds}


def load_cases() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(FIXTURES.glob("*.json")) if not p.name.startswith("_")]


def detect(case: dict[str, Any], jobs: Path) -> list[dict[str, float]]:
    """Roda o detector atual como o ensure_source_track roda; devolve pontos em tempo de fonte."""
    from . import framing

    h0, h1 = case["headroom"]
    a = max(min(r[0] for r in case["ranges"]) - 1.0, h0)
    b = min(max(r[1] for r in case["ranges"]) + 1.0, h1)
    proxy = jobs / case["job"] / "_trabalho" / "proxies" / case["proxy"]
    speech = [(s - h0, e - h0) for s, e in case["speech"]]
    kw: dict[str, Any] = {}
    if "keep" in inspect.signature(framing.analyze).parameters:
        kw["keep"] = [(s - h0, e - h0) for s, e in case["ranges"]]
    res = framing.analyze(proxy, a - h0, b - h0, speech, **kw)
    return [{"ts": p["t"] + h0, "cx": p["cx"], "cy": p["cy"]} for p in res["points"]]


def score(case: dict[str, Any], points: list[dict[str, float]]) -> dict[str, Any]:
    from .framing import track_at

    def on(t: float, cx: float, tol: float = TOL) -> bool:
        return abs(_clamp(track_at(points, t)) - _clamp(cx)) <= tol

    hits = [on(c[0], c[1]) for c in case["checks"]]
    wide = [h for h, c in zip(hits, case["checks"]) if len(c) > 2 and c[2] >= 2]
    jumps = [q["ts"] for p, q in zip(points, points[1:])
             if q["ts"] - p["ts"] <= 0.01 and abs(q["cx"] - p["cx"]) > JUMP
             and any(a <= q["ts"] <= b for a, b in case["ranges"])]
    wrong = 0
    for tj in jumps:
        nxt = next(((c[0], c[1]) for c in case["checks"] if c[0] >= tj + 0.3), None)
        if nxt and nxt[0] - tj <= 1.5 and not on(*nxt):
            wrong += 1
    out = {"certo": round(100 * sum(hits) / max(1, len(hits)), 1), "trocas_erradas": wrong,
           "aberto": round(100 * sum(wide) / max(1, len(wide)), 1), "amostras_aberto": len(wide),
           "trocas": len(jumps), "amostras": len(hits)}
    if case.get("thirds"):
        th = [on(t, cx, THIRD_TOL) for t, cx in case["thirds"]]
        out["terco"] = round(100 * sum(th) / max(1, len(th)), 1)
    return out


def _one(case: dict[str, Any], jobs: Path, steps: str | None) -> dict[str, Any]:
    if steps is not None:
        from . import framing
        framing.ACTIVE = set(steps.split(",")) - {""}
    t0 = time.time()
    res = score(case, detect(case, jobs))
    return {"corte": f"{case['job'].split('-')[0]} {case['clip'][:7]}", **res, "s": round(time.time() - t0, 1)}


def run(jobs: Path, only: list[str] | None = None, steps: str | None = None, workers: int = 1,
        quiet: bool = False) -> list[dict[str, Any]]:
    """steps: etapas do detector ligadas (framing.STEPS, separadas por vírgula); None = como está em produção."""
    from concurrent.futures import ProcessPoolExecutor

    cases = [c for c in load_cases() if not only or any(o in c["job"] + c["clip"] for o in only)]
    if workers > 1:
        with ProcessPoolExecutor(workers) as ex:
            rows = list(ex.map(_one, cases, [jobs] * len(cases), [steps] * len(cases)))
    else:
        rows = [_one(c, jobs, steps) for c in cases]
    for res in rows:
        name = res["corte"]
        if quiet:
            continue
        print(f"{name:20s} certo {res['certo']:5.1f}%  plano aberto {res['aberto']:5.1f}%  trocas erradas {res['trocas_erradas']:2d}"
              + (f"  terço {res['terco']:5.1f}%" if "terco" in res else "") + f"  ({res['s']} s)", flush=True)
    if rows and not quiet:
        tot = sum(r["amostras"] for r in rows)
        avg = sum(r["certo"] * r["amostras"] for r in rows) / max(1, tot)
        tw = sum(r["amostras_aberto"] for r in rows)
        aw = sum(r["aberto"] * r["amostras_aberto"] for r in rows) / max(1, tw)
        print(f"{'TOTAL':20s} certo {avg:5.1f}%  plano aberto {aw:5.1f}%  trocas erradas {sum(r['trocas_erradas'] for r in rows):2d}")
    return rows


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    tot = sum(r["amostras"] for r in rows)
    tw = sum(r["amostras_aberto"] for r in rows)
    th = [r["terco"] for r in rows if "terco" in r]
    return {"certo": round(sum(r["certo"] * r["amostras"] for r in rows) / max(1, tot), 1),
            "aberto": round(sum(r["aberto"] * r["amostras_aberto"] for r in rows) / max(1, tw), 1),
            "trocas_erradas": sum(r["trocas_erradas"] for r in rows),
            "terco": round(sum(th) / len(th), 1) if th else 0.0}


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser(prog="clipforge.framing_bench")
    ap.add_argument("cmd", choices=["build", "run"])
    ap.add_argument("--jobs", required=True, type=Path)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--json", type=Path)
    ap.add_argument("--etapas", action="store_true", help="mede o detector etapa por etapa (cumulativo)")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        for item in json.loads(SPEC.read_text(encoding="utf-8"))["cases"]:
            if a.only and not any(o in item["job"] + item["clip"] for o in a.only):
                continue
            case = build_case(a.jobs, item)
            name = f"{item['job'].split('-')[0]}-{case['clip'][:7]}.json"
            (FIXTURES / name).write_text(json.dumps(case, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"{name}: {len(case['checks'])} amostras", flush=True)
        return 0
    if a.etapas:
        from .framing import STEPS
        table = []
        for i in range(len(STEPS) + 1):
            rows = run(a.jobs, a.only, ",".join(STEPS[:i]), a.workers, quiet=True)
            table.append({"etapa": STEPS[i - 1] if i else "antes", **summary(rows), "cortes": rows})
            t = table[-1]
            print(f"{t['etapa']:12s} certo {t['certo']:5.1f}%  plano aberto {t['aberto']:5.1f}%  "
                  f"trocas erradas {t['trocas_erradas']:2d}  terço {t['terco']:5.1f}%", flush=True)
        if a.json:
            a.json.write_text(json.dumps(table, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0
    rows = run(a.jobs, a.only, None, a.workers)
    if a.json:
        a.json.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
