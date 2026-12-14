# Instalação do ClipForge — instruções para o agente

Você (agente) vai instalar o ClipForge nesta máquina. Siga os passos na ordem. Não pule a verificação final.
Não instale nada além do que está aqui. Peça ao usuário só o que estiver marcado **[usuário]**.

## 1. Pré-requisitos
Rode e veja o que falta:
```
git --version
python --version        (macOS/Linux: python3 --version)   precisa 3.11 ou mais
node --version          precisa v18 ou mais
ffmpeg -version
```
Instale só o que faltar:
- Windows: `winget install --id Git.Git -e`, `winget install --id Python.Python.3.12 -e`,
  `winget install --id OpenJS.NodeJS.LTS -e`, `winget install --id Gyan.FFmpeg -e`.
  Depois **feche e abra o terminal** (o PATH muda) e confira de novo.
- macOS: `brew install git python@3.12 node ffmpeg`
- Ubuntu/Debian: `sudo apt update && sudo apt install -y git python3 python3-venv nodejs npm ffmpeg`
  (se o Node for menor que 18: instale o LTS de https://nodejs.org).

## 2. Baixar
Pasta sem espaços. Padrão: Windows `C:/clipforge`, macOS/Linux `~/clipforge`.
```
git clone https://github.com/thiagosouzafx/clipforge.git C:/clipforge
```
Se o clone pedir login (repositório privado): instale o GitHub CLI (`winget install --id GitHub.cli -e` /
`brew install gh`), rode `gh auth login` **[usuário]** e clone com
`gh repo clone thiagosouzafx/clipforge C:/clipforge`.
Se a pasta já existir com o ClipForge, não clone: vá para "Atualizar depois".

## 3. Instalar
```
cd C:/clipforge
python install.py
```
- Leva de 5 a 20 minutos na primeira vez (pacotes Python, Chromium do Remotion e ~650 MB de modelos).
  Rode em segundo plano se puder e espere terminar.
- Onde os jobs ficam: por padrão `<pasta>/jobs`. Se o usuário quiser outro lugar:
  `python install.py --jobs-dir D:/clipforge-jobs`.
- Se uma etapa falhar, ele mostra `XX` e uma linha `->` com a correção. Faça a correção e rode
  `python install.py` de novo (ele retoma de onde parou).

## 4. Fonte comercial **[usuário]**
A fonte Widescreen Ex é paga e não vem no git. Peça ao usuário para copiar:
- `Widescreen-Ex-SemiBold.ttf` → `<pasta>/public/fonts/`
- `Widescreen-Ex-Black.ttf` → `<pasta>/public/fonts/ivpcast/`

## 5. Verificar
```
C:/clipforge/clipforge.cmd doctor        (macOS/Linux: ~/clipforge/clipforge.sh doctor)
```
Precisa terminar com `Tudo pronto.` Itens `--` são opcionais. Para cada `XX`, rode a ação indicada em `->`.

## 6. Avisar o usuário
Diga: "ClipForge instalado em <pasta>. Reinicie o <harness> para carregar a skill e peça:
'processe o vídeo <arquivo ou URL> com o clipforge'."

## Atualizar depois
```
cd C:/clipforge
python install.py --update
```

## O que o install.py faz (para você explicar se perguntarem)
1. Confere Python, ffmpeg e Node. 2. Cria `.venv` e instala `requirements.lock`. 3. `npm ci`, Chromium do
Remotion, build do painel. 4. Baixa os modelos (transcrição Parakeet, recorte RVM; o tracking YOLO vem no repositório).
5. Grava `clipforge.local.json` (pasta dos jobs). 6. Copia a skill para `~/.claude/skills/clipforge` (+ subagente em
`~/.claude/agents/`), `~/.agents/skills/clipforge` + `~/.codex/skills/clipforge` (Codex, com o subagente em `~/.codex/agents/`), `~/.gemini/config/skills/clipforge` (com os subagentes em `~/.gemini/config/agents/`, quando existem) e o user Agent Store do Cursor (`skills/clipforge/`, com o subagente em `~/.cursor/agents/`), trocando o
marcador pelo caminho do launcher desta máquina. 7. Roda o `doctor`.
