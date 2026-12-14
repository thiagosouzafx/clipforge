"""Modelo por tarefa (perfis, ajustes, nomes por IDE) e instalação do subagente em cada IDE."""

import json
import sys
from pathlib import Path

import pytest

from clipforge import curate, modelos, next as nxt
from tests.test_descoberta import BRIEFING
from tests.test_next_steps import make_job


@pytest.fixture
def home(tmp_path, monkeypatch):
    import os
    for k in [k for k in os.environ if k == "CLAUDECODE" or k.startswith(("CODEX_", "CURSOR_", "ANTIGRAVITY_"))]:
        monkeypatch.delenv(k)
    monkeypatch.delenv("CLIPFORGE_FERRAMENTA", raising=False)
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setattr(Path, "home", lambda: h)
    return h


def levels(briefing=None):
    return {k: v["nivel"] for k, v in modelos.resolve(briefing).items()}


def test_default_profile_and_unreadable_file(home):
    assert levels() == modelos.PERFIS["equilibrado"]
    modelos.arquivo().parent.mkdir()
    modelos.arquivo().write_text("{quebrado", encoding="utf-8")
    assert levels() == modelos.PERFIS["equilibrado"]


def test_profile_role_and_briefing_precedence(home, capsys):
    assert modelos.main(["--perfil", "Econômico"]) == 0
    assert levels() == modelos.PERFIS["economico"]
    assert modelos.main(["--papel", "descoberta=forte"]) == 0
    assert levels() == {**modelos.PERFIS["economico"], "descoberta": "forte"}
    assert levels({"modelos": {"criativo": "medio"}})["criativo"] == "medio"
    assert levels({"modelos": {"perfil": "maximo"}}) == modelos.PERFIS["maximo"]
    assert modelos.main(["--perfil", "maximo"]) == 0  # trocar o perfil zera os ajustes por tarefa
    assert levels() == modelos.PERFIS["maximo"]


def test_invalid_choices_save_nothing(home, capsys):
    for args in (["--perfil", "barato"], ["--papel", "x=forte"], ["--papel", "autores=opus"], ["--papel", "autores"],
                 ["--nome", "forte=x"], ["--nome", "forte=x", "--ferramenta", "vim"]):
        assert modelos.main(args) == 1
    assert not modelos.arquivo().exists()


def test_names_per_tool(home, monkeypatch, capsys):
    assert "nome" not in modelos.resolve()["descoberta"]
    monkeypatch.setenv("CLAUDECODE", "1")
    assert modelos.resolve()["descoberta"] == {"nivel": "medio", "nome": "sonnet"}
    assert modelos.main(["--nome", "medio=modelo-x", "--ferramenta", "codex"]) == 0
    assert modelos.resolve()["descoberta"]["nome"] == "sonnet"  # o nome de uma IDE não vaza para outra
    monkeypatch.setenv("CLIPFORGE_FERRAMENTA", "codex")
    assert modelos.resolve()["descoberta"]["nome"] == "modelo-x"
    monkeypatch.setenv("CLIPFORGE_FERRAMENTA", "antigravity")
    assert modelos.resolve({"modelos": {"descoberta": "forte"}})["descoberta"]["nome"] == "pro"


def test_next_asks_once_and_items_carry_the_model(home, tmp_path, capsys):
    job = make_job(tmp_path)
    out = nxt.instructions(nxt.detect(job), job)
    assert out["perguntar_modelos"] is True and "modelos --perfil" in out["gravar_modelos"]
    modelos.main(["--perfil", "economico"])
    assert "perguntar_modelos" not in nxt.instructions(nxt.detect(job), job)
    assert curate.briefing(job, {**BRIEFING, "modelos": {"descoberta": "forte"}})["ok"]
    item = nxt.instructions(nxt.detect(job), job)["subagents"][0]
    assert item["modelo"] == {"nivel": "forte"}
    assert not curate.briefing(job, {**BRIEFING, "modelos": {"descoberta": "gpt"}})["ok"]


def test_install_writes_one_valid_agent_per_tool(home, monkeypatch, capsys):
    root = Path(__file__).resolve().parent.parent
    monkeypatch.syspath_prepend(str(root))
    sys.modules.pop("install", None)
    import install
    for d in (".codex", ".gemini"):
        (home / d).mkdir()
    install.install_skill()

    def front(*parts):
        text = home.joinpath(*parts).read_text(encoding="utf-8")
        head = text.split("---\n")[1]
        assert "Siga o prompt ao pé da letra" in text
        return dict(line.split(": ", 1) for line in head.strip().splitlines())

    assert front(".claude", "agents", "clipforge-curator.md")["model"] == "sonnet"
    assert "tools" in front(".claude", "agents", "clipforge-curator.md")
    cursor = front(".cursor", "agents", "clipforge-curator.md")
    assert cursor["model"] == "inherit" and "tools" not in cursor
    assert front(".gemini", "config", "agents", "clipforge-curator.md")["model"] == "flash"
    strong = front(".gemini", "config", "agents", "clipforge-curator-forte.md")
    assert strong["model"] == "pro" and strong["name"] == "clipforge-curator-forte"
    import tomllib
    toml = tomllib.loads((home / ".codex" / "agents" / "clipforge-curator.toml").read_text(encoding="utf-8"))
    assert toml["name"] == "clipforge-curator" and "model" not in toml
    skill = (home / ".claude" / "skills" / "clipforge" / "SKILL.md").read_text(encoding="utf-8")
    assert "{{" not in skill and "clipforge-curator-forte" in skill
    assert json.dumps(skill)
