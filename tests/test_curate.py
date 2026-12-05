import json
import shutil
from pathlib import Path

import pytest

from clipforge import curate

JOB = Path("E:/clipforge-jobs/2026-11-29-19-30-04")


@pytest.mark.skipif(not (JOB / "transcript.json").is_file(), reason="job real do culto ausente")
def test_curate_flow_reaches_dress(tmp_path):
    job = tmp_path / "job"
    job.mkdir()
    for name in ("transcript.json", "source.json", "map.md"):
        shutil.copy(JOB / name, job / name)
    res = curate.init(job, [{"title": "O machado emprestado", "start": 1417.6, "end": 1478.9,
                             "central_idea": "Dons emprestados.", "reviewer_id": "a1"}], snap=False)
    cid = res["created"][0]
    assert cid.startswith("clip-01-")
    curate.review(job, "B", "b1", [{"id": cid, "status": "passa", "note": "ok", "start": 1418.0}])
    curate.review(job, "C", "c1", [{"id": cid, "status": "passa", "note": "ok"}])
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    clip = plan["clips"][0]
    assert clip["version"] == 2 and clip["curation_status"] == "in_review"
    assert clip["reviews"][0]["continued_by"] == {"role": "B", "candidate_version": 2}
    copy = ["Há fases em que a gente sente que perdeu algo que antes fluía com facilidade: um dom, uma coragem, "
            "um fruto. O cansaço faz parecer que tudo estacionou de vez.",
            "Lembrar que o que fazemos não vem só de nós muda como vemos a queda e permite esperar uma nova estação"]
    out = curate.creative(job, [{"id": cid, "hook_lines": ["O MACHADO ERA", "EMPRESTADO"], "accent_line": 1,
                                 "emphasis": [{"word": "emprestado", "near": 1418.5}, {"word": "flutuar"}],
                                 "cover_at": 1.5, "social_copy": copy}])
    assert out["ok"], out
    plan = json.loads((job / "edit-plan.json").read_text(encoding="utf-8"))
    clip = plan["clips"][0]
    assert clip["curation_status"] == "passed"
    assert clip["presentation"]["coverFrame"] == 45
    assert clip["social_copy"][1].endswith(curate.CTA)
