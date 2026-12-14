# Instalação e atualização

## Instalar numa máquina nova (o harness pode fazer sozinho)
1. Pré-requisitos: Git, Python 3.11+, Node 18+, ffmpeg.
   - Windows: `winget install Git.Git Python.Python.3.12 OpenJS.NodeJS.LTS Gyan.FFmpeg` (depois abra um terminal novo)
   - macOS: `brew install git python@3.12 node ffmpeg`
   - Linux: `sudo apt install git python3.12 python3.12-venv nodejs npm ffmpeg`
2. `git clone https://github.com/thiagosouzafx/clipforge.git <pasta SEM espaços, ex.: C:/clipforge>` (se pedir login: `gh auth login` e `gh repo clone thiagosouzafx/clipforge <pasta>`)
3. `cd <pasta>` e `python install.py` (no macOS/Linux: `python3 install.py`). Leva 5 a 20 min na 1ª vez
   (pacotes, Chromium do Remotion, modelos). Pode rodar de novo sem medo: ele pula o que já está pronto.
4. Copie a fonte comercial (não vem no git): `Widescreen-Ex-SemiBold.ttf` para `public/fonts/` e
   `Widescreen-Ex-Black.ttf` para `public/fonts/ivpcast/`.
5. `CF doctor` deve terminar com "Tudo pronto." Reinicie o harness para ele carregar a skill.

Opções: `--jobs-dir D:/clipforge-jobs` (onde os jobs ficam), `--skip-models` (sem internet), `--skill-only`.

## Atualizar
`python install.py --update` (git pull + reinstala o que mudou + recopia a skill).

## Onde a skill é instalada
- Claude Code: `~/.claude/skills/clipforge/` e o subagente `~/.claude/agents/clipforge-curator.md`.
- Codex: `~/.agents/skills/clipforge/` e `~/.codex/skills/clipforge/` (versões antigas), e o subagente `~/.codex/agents/clipforge-curator.toml` (se `~/.codex` existir).
- Antigravity: `~/.gemini/config/skills/clipforge/` e os subagentes `clipforge-curator.md` (modelo flash) e `clipforge-curator-forte.md` (modelo pro) em `~/.gemini/config/agents/` (se `~/.gemini` existir).
- Cursor: skill pessoal no user Agent Store (`skills/clipforge/`) e o subagente `~/.cursor/agents/clipforge-curator.md` (`model: inherit`: usa o modelo pedido ao disparar ou, sem pedido, o da conversa).
- Outro harness: aponte para `skill/clipforge/SKILL.md` do repositório e troque o marcador CLIPFORGE (entre chaves duplas) pelo caminho do launcher `clipforge.cmd` (Windows) ou `clipforge.sh`.

## Modelo de IA por tarefa
`CF modelos` mostra e `CF modelos --perfil economico|equilibrado|maximo` troca. Fica em `~/.clipforge/modelos.json`
(um por máquina, igual no Windows e no macOS). Por tarefa: `--papel descoberta=forte`. Para fixar o modelo exato de uma
IDE: `--nome medio=<modelo> --ferramenta codex` (`claude-code`, `codex`, `cursor`, `antigravity`, `outra`). No
Antigravity só existem flash e pro, definidos nos dois subagentes.
O `model: sonnet` do subagente do Claude Code é só o padrão: o campo `modelo` de cada item do `next` vale mais.
