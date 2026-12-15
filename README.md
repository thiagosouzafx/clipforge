# ClipForge

Transforma um vídeo longo (culto, podcast, entrevista, palestra; arquivo ou URL do YouTube) em cortes verticais 9:16
prontos para Reels, TikTok e Shorts: bordas limpas, hook na tela, legenda, zoom, capa e o texto da postagem.
Tudo roda local. A IA faz a curadoria; você revisa e aprova num painel web; o render sai na pasta `entrega/` do job.

## Instalar

Peça ao seu agente (Claude Code, Codex, Antigravity…):

> Instale o ClipForge seguindo https://github.com/thiagosouzafx/clipforge/blob/main/docs/INSTALL-AGENT.md

Ou à mão (Git, Python 3.11+, Node 18+ e ffmpeg instalados):

```
git clone https://github.com/thiagosouzafx/clipforge.git C:/clipforge
cd C:/clipforge
python install.py
```

Fontes do Google Fonts são baixadas sozinhas (busca no painel, ou `clipforge.cmd fonts buscar <nome>`). Opcional: a
fonte comercial Widescreen Ex do preset IVP (não vem no git): `Widescreen-Ex-SemiBold.ttf` → `public/fonts/`,
`Widescreen-Ex-Black.ttf` → `public/fonts/ivpcast/`; sem ela o render usa a substituta Unbounded. Confira com `clipforge.cmd doctor` (macOS/Linux: `./clipforge.sh doctor`).

Atualizar: `python install.py --update`.

Gastar menos ou usar um modelo de IA melhor na curadoria: `clipforge.cmd modelos --perfil economico` (ou `equilibrado`, `maximo`).

## Usar

No agente: **"processe o vídeo D:/cultos/2026-12-07.mp4 com o clipforge"**.
O agente segue a skill: briefing rápido com você → curadoria por subagentes → link do painel. No painel você ajusta,
aprova e renderiza. Os vídeos saem em `<job>/entrega/`. Para liberar espaço depois: botão **Limpar arquivos de
trabalho** no painel.

## Organização

| Pasta | O que é |
| --- | --- |
| `skill/clipforge/` | A skill (SKILL.md, referências, template de briefing, subagente curador). O `install.py` copia para os harnesses. |
| `clipforge/` | Motor em Python: `next` (orquestrador), `curate`, ingestão, transcrição, tracking, painel, render, QC. |
| `clipforge/prompt_templates/` | Prompts dos curadores A, autores, B, C e criativo (o `next` preenche e entrega prontos). |
| `panel/` → `assets/panel/` | Painel de revisão (React). O build vai no git; `npm run panel:build` refaz. |
| `remotion/` | Composições de vídeo (9:16 e 16:9), legendas, hooks, estilos. |
| `presets/` | Visual de cada canal (legenda, hook, zoom). |
| `public/` | Fontes livres e sons usados no render. |
| `vendor/models/` | Modelo pequeno de tracking (o resto o `setup-models` baixa). |
| `docs/` | Design, instalação por agente, telas. |
| `tests/` | `.venv/Scripts/python -m pytest` (macOS/Linux: `.venv/bin/python -m pytest`). |

Fica fora do git: `.venv`, `node_modules`, `models/`, `weights/`, jobs, renders, `clipforge.local.json`,
`clipforge.hardware.yaml` e a fonte comercial.

## Comandos

`clipforge.cmd <comando>` (Windows) ou `./clipforge.sh <comando>`: `next`, `curate`, `panel`, `doctor`, `clean`,
`hardware`, `setup-models`, `migrate`. Detalhes em `skill/clipforge/references/tecnico.md`.
