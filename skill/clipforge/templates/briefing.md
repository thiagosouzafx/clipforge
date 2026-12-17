# Briefing (fase curate, step briefing)

Pergunte ao usuário numa única mensagem, curta, com os padrões entre parênteses. Se ele já disse algo no pedido,
não pergunte de novo. Se ele disser "pode seguir", "padrão" ou não quiser responder, use os padrões.

1. Para que são os cortes e onde vão ser postados? (padrão: "cortes para Reels, TikTok e Shorts")
2. Quem é o público? (padrão: "público do canal")
3. Quantos cortes no mínimo? (padrão: o máximo de cortes bons, piso de 20 por hora; sempre +3 destaques)
4. Duração? natural / entre X e Y segundos / perto de X segundos (padrão: natural)
5. Edição: natural, dinâmica ou mista? (padrão: natural) — ver references/visual.md
6. Modelo de hook: minimal, podcast, impacto ou editorial? (padrão: minimal) — ver references/visual.md
7. Rótulo acima do hook, ex.: nome do pregador/convidado? (padrão: nenhum)
8. Preset visual do canal? (padrão: o único em presets/, hoje `ivp-culto`; liste os arquivos de `presets/` se houver mais)
9. Nesta execução a IA coloca imagens na tela dividida onde a fala pedir? E transições com som? (padrão: não e não)
   Vale só para este vídeo. Com "sim", o redator criativo escolhe de 0 a 3 momentos por corte e o ClipForge busca,
   baixa e põe as imagens sozinho; as transições entram como flash com som nas imagens e trocas de câmera. O usuário
   troca ou tira tudo no painel (abas Imagens e Movimento).

Só se a saída do `next` trouxer `"perguntar_modelos": true`, acrescente esta pergunta (vale para todos os próximos
vídeos nesta máquina, então ela não volta a aparecer):

10. Seu plano de IA é limitado ou folgado? (padrão: equilibrado)
   - **econômico**: modelo intermediário para achar os cortes e o mais leve para revisar e escrever. Gasta menos.
   - **equilibrado**: modelo intermediário em tudo.
   - **máximo**: o modelo mais forte para achar os cortes e os destaques. Gasta bem mais.
   Se quiser, ele também pode escolher por tarefa: achar os cortes, destaques, revisão, textos.

Grave a resposta com o comando de `gravar_modelos`, trocando o perfil (`economico`, `equilibrado` ou `maximo`). Uma
tarefa diferente do perfil: acrescente `--papel descoberta=forte` (tarefas: `descoberta`, `autores`, `revisao`,
`criativo`; níveis: `forte`, `medio`, `leve`). Se ele não responder, grave `equilibrado`.

Grave exatamente neste formato (JSON) no caminho que o `next` indicou e rode o comando `then`:

```json
{
  "objetivo": "cortes da pregação para Reels, TikTok e Shorts",
  "publico": "membros e visitantes da igreja",
  "quantidade": null,
  "duracao": {"modo": "natural", "min": 20, "max": 90, "alvo": 50},
  "edicao": "natural",
  "modelo_hook": "minimal",
  "rotulo": "",
  "preset": "ivp-culto",
  "imagens": "nao",
  "transicoes": "nao",
  "observacoes": ""
}
```

- `quantidade`: o mínimo de cortes. `null` (piso de 20 por hora), um inteiro ou `{"min": 15}`. Nunca é um limite: "uns
  15" e "15" viram `{"min": 15}`. Se o usuário quiser um teto de verdade, escreva isso em `observacoes`.
- `modelos` (opcional): muda o modelo só neste vídeo, ex.: `{"perfil": "maximo"}` ou `{"descoberta": "forte"}`.
- `duracao.modo`: `natural` | `bounded` (entre min e max, rígido) | `preferred` (perto de `alvo`).
- `edicao`: `natural` | `dinamico` | `misto` (sem acento).
- `modelo_hook`: `minimal` | `podcast` | `impacto` | `editorial`.
- `imagens`: `nao` | `auto` (a IA escolhe as imagens da tela dividida nesta execução). `transicoes`: `nao` | `auto`
  (transições com som em todos os cortes nesta execução). "sim" do usuário vira `auto`. Sem a chave, vale `nao`.
- `observacoes`: qualquer pedido extra do usuário em 1 frase (vai para o curador A).
