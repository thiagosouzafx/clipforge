<p align="center">
  <img src="docs/readme/hero.svg" alt="ClipForge: vídeo longo entra, cortes 9:16 prontos saem" width="100%">
</p>

<p align="center">
  <img alt="Roda local" src="https://img.shields.io/badge/roda-100%25%20local-34D399?style=flat-square">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white">
  <img alt="Node 18+" src="https://img.shields.io/badge/node-18%2B-339933?style=flat-square&logo=nodedotjs&logoColor=white">
  <img alt="Remotion" src="https://img.shields.io/badge/render-Remotion-0B84F3?style=flat-square">
  <img alt="Windows e macOS" src="https://img.shields.io/badge/Windows%20%C2%B7%20macOS-suportado-6B7280?style=flat-square">
</p>

<p align="center">
  <a href="#em-30-segundos">Em 30 segundos</a> ·
  <a href="#como-funciona">Como funciona</a> ·
  <a href="#onde-gasta-token-e-onde-não-gasta">Onde gasta token</a> ·
  <a href="#o-que-já-é-automático">O que é automático</a> ·
  <a href="#o-painel">Painel</a> ·
  <a href="#instalar">Instalar</a> ·
  <a href="#usar">Usar</a>
</p>

---

## Em 30 segundos

Você entrega um vídeo longo (culto, podcast, entrevista, palestra; arquivo ou link do YouTube). O ClipForge devolve
uma pasta com cortes verticais 9:16 prontos para Reels, TikTok e Shorts: hook na tela, legenda animada, zoom, capa e
o texto do post.

- **A IA só lê e decide o que vale virar corte.** Ela nunca encosta no vídeo.
- **Todo o resto é código rodando na sua máquina:** baixar, transcrever, mapear, cortar, enquadrar, legendar,
  renderizar, conferir a qualidade e entregar. Isso não gasta nenhum token.
- **Você manda.** Nada vai para as redes sem passar pelo painel, onde você ajusta e aprova cada corte.

```text
"processe o vídeo D:/cultos/2026-12-07.mp4 com o clipforge"
   → briefing rápido → curadoria → link do painel → você aprova → entrega/
```

## Como funciona

São 12 passos. A cor diz quem faz cada um: **você**, a **IA** (o único lugar que gasta token) ou um **script local**.

<p align="center">
  <img src="docs/readme/fluxo.svg" alt="Fluxo do ClipForge em 12 passos, separado entre você, IA e scripts locais" width="100%">
</p>

| # | Passo | Quem faz | O que acontece |
| --- | --- | --- | --- |
| 1 | Ingestão | script | Lê o arquivo ou baixa do YouTube (`yt-dlp`, aceita só um trecho), cria o proxy leve e extrai o áudio. |
| 2 | Transcrição | script | Parakeet v3 (ou faster-whisper), offline, com o tempo de cada palavra. |
| 3 | Mapa do vídeo | script | Divide em blocos de assunto, pula música e silêncio, anota sinais (pergunta, contraste, história). Vira o `map.md`. |
| 4 | Briefing | você + agente | Poucas perguntas: canal, tom, estilo visual, quantos cortes, que modelo usar. |
| 5 | Curador A | IA | Um subagente para cada ~20 min de fala, todos em paralelo. Piso de 20 cortes por hora; parte fraca ganha uma rodada extra. |
| 6 | Autores de destaque | IA | Três vozes (narrador, provocador, repórter), cada uma sem ver a outra, escolhem os momentos mais fortes. |
| 7 | Revisores B e C | IA | Dois revisores independentes conferem se cada corte abre, desenvolve e fecha a ideia. |
| 8 | Criativo | IA | Hook, palavras de ênfase, capa e texto do post. |
| 9 | Vestir os cortes | script | Tira pausas, faz J-cut nas emendas, enquadra o rosto em 9:16, monta legenda e zoom. |
| 10 | Painel | você | Assiste, ajusta, aprova e manda renderizar. |
| 11 | Render + qualidade | script | Remotion a partir da fonte original, áudio em −14 LUFS, checa sincronia, codec e resolução. |
| 12 | Entrega | script | `entrega/` com o MP4, a capa PNG e `textos-para-postagem.txt` (abre com 3 sugestões de tema central do vídeo, até 4 palavras, para o título do vídeo principal). |

Entre os passos 5 e 8 o código confere cada resposta da IA (limites dentro do vídeo, trecho que existe, id certo,
ênfase que aparece na fala). Se algo não bate, o erro volta para o mesmo subagente corrigir. Ninguém edita JSON à mão.

## Onde gasta token (e onde não gasta)

**Gasta token:** os subagentes dos passos 5 a 8, mais a conversa do briefing e, se você pedir, o botão
**Pedir ajuste à IA** no painel. O agente que orquestra (Claude Code, Codex…) gasta pouco: ele só lê o JSON curto que
o `next` imprime e repassa os prompts prontos.

**Não gasta token:** download, transcrição, mapa, validação, pausas, enquadramento, legenda, render, controle de
qualidade, entrega e limpeza. Tudo isso é Python, ffmpeg, modelos ONNX locais e Remotion.

### Por que gasta pouco

A IA nunca lê a transcrição inteira. Ela lê um mapa compacto e puxa o texto literal só dos trechos que escolheu
(`evidence window`). Números reais de um job:

<p align="center">
  <img src="docs/readme/economia-de-token.svg" alt="Um vídeo de 95 minutos: transcript.json tem 3,7 MB, o texto corrido 78 KB e o mapa que a IA lê 10 KB" width="100%">
</p>

Outros cuidados que seguram o gasto:

- **Prompts prontos.** O `next` monta cada prompt com só o que aquele papel precisa. O subagente não sai explorando o
  projeto.
- **Subagente limpo.** Cada papel começa sem o histórico da conversa, então não paga por contexto que não usa.
- **Rodada extra só onde falta.** Se uma parte do vídeo ficou abaixo do piso, só ela é lida de novo, uma vez.
- **Modelo por tarefa.** Achar os cortes (que lê mais) pode ir no modelo forte; revisar e escrever, no médio ou leve.

### Escolha quanto gastar

```powershell
clipforge.cmd modelos --perfil economico     # ou equilibrado (padrão), maximo
clipforge.cmd modelos                        # mostra o que está valendo
```

| Tarefa | Econômico | Equilibrado (padrão) | Máximo |
| --- | --- | --- | --- |
| Achar os cortes (A) | médio | médio | forte |
| Destaques (autores) | médio | médio | forte |
| Revisão (B e C) | leve | médio | médio |
| Criativo | leve | médio | médio |

No Claude Code, forte, médio e leve viram `opus`, `sonnet` e `haiku`. No Antigravity, `pro` e `flash`. No Codex e no
Cursor o agente escolhe pelo nível, ou usa o nome que você gravar (`--nome forte=<modelo>`). A escolha vale para a
máquina; o briefing de um job pode trocar só naquele vídeo.

## O que já é automático

<table>
<tr>
<td width="50%" valign="top">

**Entrada e leitura**
- Arquivo local ou link do YouTube, inteiro ou um trecho.
- Transcrição local palavra a palavra, na GPU quando tem.
- Mapa por assunto que ignora louvor, música e silêncio.
- Partes equilibradas de ~20 min de fala para a curadoria.

**Edição de cada corte**
- Pausas removidas pela energia do áudio do próprio corte
  (funciona em igreja com eco, onde o limiar fixo falha).
- Emendas J-cut e L-cut, com o zoom trocando no mesmo quadro.
- Legenda dinâmica com ênfase, frase em destaque e hook animado.
- Fontes do Google Fonts baixadas sozinhas, com substituta se faltar.

</td>
<td width="50%" valign="top">

**Enquadramento 9:16**
- Acha as trocas de câmera no quadro exato.
- Centraliza o rosto em cada plano.
- No plano aberto, enquadra quem está falando (pela boca, não
  pelo rosto) e segue a pessoa principal.
- Bateria de 17 cortes corrigidos à mão vira placar sem render:
  86,5% certo no plano aberto (era 77,8%).

**Render e entrega**
- Master da fonte original em resolução nativa, nunca do proxy.
- Encoder de GPU quando a calibração da máquina confirma.
- Cache por corte: só renderiza de novo o que mudou.
- Controle de qualidade: 1080×1920, 30 fps, −14 LUFS, pico ≤ −1 dBTP,
  sincronia no início, meio e fim.

</td>
</tr>
</table>

## O painel

Onde você decide. Abre no navegador em `http://127.0.0.1:8765/`.

<p align="center">
  <img src="docs/screens/painel-v4.png" alt="Painel de revisão do ClipForge: lista de cortes, prévia 9:16, timeline com pausas e inspector" width="100%">
</p>

- **Esquerda:** todos os cortes e o status de cada um. Os que a curadoria rejeitou continuam lá para você assistir e
  trazer de volta, se quiser.
- **Centro:** a prévia 9:16 como vai ser publicada, a timeline com as pausas cortadas e a transcrição clicável.
- **Direita:** hook, legenda, zoom, capa, estilo e os pareceres dos revisores A, B e C.

Atalhos mais usados: **A** aprova e vai para o próximo, **X** descarta, **E** ênfase na legenda, **Z** zoom de
ênfase, **F** frase em destaque, **H** esconde uma palavra da legenda, **N** pede ajuste à IA, **Ctrl+Z** desfaz.
**Exportar / importar ajustes** leva o visual e as edições para outro computador num código de texto.

## Instalar

Peça ao seu agente (Claude Code, Codex, Cursor, Antigravity):

> Instale o ClipForge seguindo https://github.com/thiagosouzafx/clipforge/blob/main/docs/INSTALL-AGENT.md

Ou à mão, com Git, Python 3.11+, Node 18+ e ffmpeg instalados:

```powershell
git clone https://github.com/thiagosouzafx/clipforge.git C:/clipforge
cd C:/clipforge
python install.py
```

O instalador cria o ambiente Python, instala o Remotion, baixa os modelos locais e copia a skill para os agentes que
encontrar. Pode rodar de novo quando quiser. Confira com `clipforge.cmd doctor` (macOS/Linux: `./clipforge.sh doctor`).
Atualizar: `python install.py --update`.

Fontes do Google Fonts são baixadas sozinhas (busca no painel, ou `clipforge.cmd fonts buscar <nome>`). Opcional: a
fonte comercial Widescreen Ex do preset IVP não vem no git: `Widescreen-Ex-SemiBold.ttf` vai em `public/fonts/` e
`Widescreen-Ex-Black.ttf` em `public/fonts/ivpcast/`. Sem ela, o render usa a substituta Unbounded.

## Usar

No agente:

> **processe o vídeo D:/cultos/2026-12-07.mp4 com o clipforge**

O agente segue a skill: briefing rápido com você, curadoria pelos subagentes e o link do painel. No painel você
ajusta, aprova e renderiza. Os vídeos saem em `<job>/entrega/`. Para liberar espaço depois: botão
**Limpar arquivos de trabalho** no painel.

<details>
<summary><b>Por dentro: como o agente conversa com o ClipForge</b></summary>

<br>

Um comando decide tudo: `next`. Ele olha o estado do job e devolve um JSON com a fase, o que fazer e o comando
seguinte. O agente não improvisa: executa o que o `next` mandou e roda o `next` de novo.

```mermaid
sequenceDiagram
    autonumber
    actor V as Você
    participant A as Agente<br/>(Claude Code, Codex…)
    participant N as clipforge next
    participant S as Subagentes<br/>curadores

    V->>A: "processe o vídeo com o clipforge"
    A->>N: next --input video.mp4 --run
    Note over N: ingestão, transcrição e mapa<br/>(scripts, zero token)
    N-->>A: fase curate · briefing
    A->>V: perguntas do briefing
    V-->>A: respostas
    A->>N: then (salva o briefing)
    N-->>A: subagents: prompts prontos + modelo
    par em paralelo
        A->>S: curador A, autores, B, C, criativo
        S-->>A: JSON
    end
    A->>N: then (curate init / review / creative)
    N-->>A: ok, ou erros que voltam ao subagente
    Note over N: vestir os cortes<br/>(scripts, zero token)
    N-->>A: fase approve · link do painel
    A->>V: link do painel
    V->>V: ajusta, aprova e renderiza
```

</details>

## Comandos

`clipforge.cmd <comando>` no Windows ou `./clipforge.sh <comando>` no macOS e Linux.

| Comando | Para quê |
| --- | --- |
| `next` | Orquestra o job: diz a fase e o próximo passo. |
| `panel` | Abre o painel de revisão. |
| `modelos` | Mostra ou muda o modelo de IA de cada tarefa. |
| `doctor` | Confere a instalação e diz como consertar o que estiver vermelho. |
| `clean` | Apaga os arquivos de trabalho de um job (pede confirmação). |
| `hardware` | Mostra o perfil de render da máquina. |
| `setup-models` | Baixa ou verifica os modelos locais. |
| `curate`, `migrate` | Curadoria avançada e migração de jobs antigos. |

Detalhes em [`skill/clipforge/references/tecnico.md`](skill/clipforge/references/tecnico.md).

## Organização

| Pasta | O que é |
| --- | --- |
| `skill/clipforge/` | A skill (SKILL.md, referências, template de briefing, subagente curador). O `install.py` copia para os agentes. |
| `clipforge/` | Motor em Python: `next` (orquestrador), `curate`, ingestão, transcrição, enquadramento, painel, render, QC. |
| `clipforge/prompt_templates/` | Prompts dos curadores A, autores, B, C e criativo (o `next` preenche e entrega prontos). |
| `panel/` → `assets/panel/` | Painel de revisão (React). O build vai no git; `npm run panel:build` refaz. |
| `remotion/` | Composições de vídeo (9:16 e 16:9), legendas, hooks, estilos. |
| `presets/` | Visual de cada canal (legenda, hook, zoom). |
| `public/` | Fontes livres e sons usados no render. |
| `vendor/models/` | Modelo pequeno de detecção de pessoas (o resto o `setup-models` baixa). |
| `docs/` | Design, instalação por agente, telas e as ilustrações deste README. |
| `tests/` | `.venv/Scripts/python -m pytest` (macOS/Linux: `.venv/bin/python -m pytest`). |

Fica fora do git: `.venv`, `node_modules`, `models/`, `weights/`, jobs, renders, `clipforge.local.json`,
`clipforge.hardware.yaml` e a fonte comercial.
