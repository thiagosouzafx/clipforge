# Técnico (consulte só quando o usuário perguntar ou algo falhar)

## Pastas de um job
```
<job>/                 estado: source.json, transcript.json, map.md, briefing.json, edit-plan.json, dress.json,
                       tema-central.json (3 sugestões de título do vídeo principal, até 4 palavras cada)…
<job>/entrega/         o que se publica: "03 - Título.mp4", a capa .png e textos-para-postagem.txt (abre com o tema central)
<job>/_trabalho/       tudo que pode ser apagado e refeito: proxies, prévias, masters, renders técnicos,
                       curadoria (prompts e respostas dos subagentes), logs, backups, histórico, áudio extraído
```
- Uma entrega nova move a anterior para `_trabalho/entregas-antigas/`.
- Limpar: `CF clean --job-dir <job>` (mostra o tamanho e pede confirmação; `--yes` para não perguntar,
  `--keep-history` para manter o desfazer). Ou o botão no painel. Só com o OK do usuário.
- Job do formato antigo (pastas soltas na raiz): `CF migrate --job-dir <job>` (só move, não apaga).
- Onde ficam os jobs: `clipforge.local.json` → `jobs_dir` na pasta do ClipForge (`python install.py --jobs-dir D:/jobs` muda).

## Qualidade do render
- O render nunca usa o proxy. O master sai da fonte original em resolução nativa (CRF 12) e o QC reprova se a
  mídia não for esse master. Final: H.264 na GPU pelo ffmpeg do Remotion (16 Mb/s) quando a calibração confirma que
  funciona; senão x264 veryfast CRF 16 (mesma qualidade medida do antigo medium CRF 17, mais rápido). Frames JPEG 95,
  AAC 192k, BT.709, 1080×1920 30 fps.
- Fonte 1080p vira 9:16 recortando ~608×1080 e ampliando ~1,78×: fica um pouco mais macio que o original. Fonte 4K
  resolve. Isso não é proxy.
- QC automático: codecs, resolução, 30 fps, −14 LUFS ±1, pico ≤ −1 dBTP, sincronia A/V no início/meio/fim.

## J/L-cut (emendas)

`clipforge/joins.py`: o J/L desloca só o corte de IMAGEM; o áudio fica onde a remoção de pausas deixou e a duração não muda. `video_ranges(ranges, joins)` é a única fonte das faixas de imagem (prévia do painel, render em `production.py`, transições, enquadramento). Limite: 2 s (`MAX_MS`). Extensão segura: `save_clip` grava em `presentation.joins.room` o espaço sem fala de cada emenda (`speech_room`, pelo miolo das palavras da transcrição, folga `SPEECH_MARGIN`); `plan()` aplica `min(pedido, espaço sem fala, bloco − MIN_VISIBLE)` e diz o motivo (`fala`, `curto`, `bloco`, `antigo`). Plano sem `room` usa a regra antiga (25% do trecho, até 400 ms). Emenda sem trecho cortado (divisão manual) não tem limite de fala. O painel recebe o resumo em `clip-words.joins`.

## Hardware
- `CF hardware` mostra o perfil. No 1º render da máquina o ClipForge mede quantas instâncias do Remotion rendem mais
  (calibração, uma vez, ~3 min, com aquecimento antes) e se o encoder de GPU do Remotion funciona; guarda em
  `~/.clipforge/hardware.json`.
- `clipforge.hardware.yaml` (opcional, na pasta do ClipForge, não vai pro git): `concurrency: N` fixa;
  `concurrency_fallback: N` vale até a calibração; `encoder:`, `gl:`; `remotion_gpu: false` força o x264.
- O gargalo é a CPU (o Chromium monta cada quadro). Com a codificação na GPU sobra CPU para o Chromium. O master
  (ffmpeg do sistema) só usa NVENC com driver NVIDIA recente; o ffmpeg do Remotion funciona com drivers mais antigos.

## Comandos avançados (só se o usuário pedir)
| Pedido | Comando |
| --- | --- |
| Só um trecho de um vídeo do YouTube | `CF next --input "<url>" --run --ingest-args="--section 12:00-40:00"` |
| Copiar a entrega para outra pasta | `CF delivery --plan <job>/edit-plan.json --output-dir "<destino>"` |
| Ver o estado da curadoria | `CF curate status --job-dir <job>` |
| Validar a curadoria | `CF next --job-dir <job> --validate` |
| Texto literal de um trecho | `CF evidence window --transcript <job>/transcript.json --start S --end E [--words]` |
| Achar uma frase | `CF evidence find --transcript <job>/transcript.json --phrase "..."` |
| Pôr uma imagem (tela dividida) num corte | `CF clip-editor --job-dir <job> --imagem <n> --busca "<o que mostrar>" --em <s> [--dur 3] [--posicao top\|bottom\|full] [--fontes wikimedia,openverse,archive]` (usa a 1ª imagem; o usuário troca no painel) |
| Reaplicar imagens/transições automáticas (briefing com `imagens`/`transicoes` = `auto`) | O `next --run` faz sozinho depois do dress (passo `imagens`). À mão: `CF auto-media --job-dir <job>`; o que já foi tentado não repete (`_trabalho/imagens-auto.json`), as propostas ficam em `_trabalho/curadoria/imagens-propostas.json` |
| Onde ficam as trilhas sonoras (cada PC) | `~/.clipforge/trilhas` (Windows: `C:\Users\<você>\.clipforge\trilhas`; macOS: `/Users/<você>/.clipforge/trilhas`; criada sozinha ao abrir o painel), ou `<pasta do ClipForge>/trilhas`, ou a pasta da variável `CLIPFORGE_TRILHAS_DIR`. Formatos MP3, WAV, M4A, OGG, AAC e MP4 só de áudio (como a Meta Sound Collection entrega; no job vira .m4a sem recodificar). `<pasta do ClipForge>/trilhas` traz 9 trilhas da Meta Sound Collection (isentas de royalties) que vêm no git: todo PC as vê depois do `git pull`. As trilhas do usuário não vão para o git; mesmo nome nas duas pastas aparece uma vez e vale a do usuário. Ao escolher no painel a trilha é copiada para o job, então o job funciona em outro PC |
| Ligar transições com som num corte | `CF clip-editor --job-dir <job> --transicoes <n> --efeito flash\|whip\|zoom\|glitch\|fade [--onde images,cameras,cuts] [--som auto]` |
| Desligar a separação de vozes (máquina fraca) | variável `CLIPFORGE_DIARIZACAO=0` antes do `CF next` |
| Baixar/verificar modelos | `CF setup-models` / `CF setup-models --check` |
| Verificar a instalação | `CF doctor` |

Logs: `<job>/_trabalho/logs/next.log` (pipeline), `_trabalho/logs/review_panel.err.log` (painel),
`_trabalho/render/render-approved.log` (render). Leia só o final.
