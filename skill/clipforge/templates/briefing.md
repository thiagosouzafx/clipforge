# Briefing (fase curate, step briefing)

Pergunte ao usuário numa única mensagem, curta, com os padrões entre parênteses. Se ele já disse algo no pedido,
não pergunte de novo. Se ele disser "pode seguir", "padrão" ou não quiser responder, use os padrões.

1. Para que são os cortes e onde vão ser postados? (padrão: "cortes para Reels, TikTok e Shorts")
2. Quem é o público? (padrão: "público do canal")
3. Quantos cortes? (padrão: sem número fixo, ~10 por hora de vídeo; sempre +3 destaques)
4. Duração? natural / entre X e Y segundos / perto de X segundos (padrão: natural)
5. Edição: natural, dinâmica ou mista? (padrão: natural) — ver references/visual.md
6. Modelo de hook: minimal, podcast, impacto ou editorial? (padrão: minimal) — ver references/visual.md
7. Rótulo acima do hook, ex.: nome do pregador/convidado? (padrão: nenhum)
8. Preset visual do canal? (padrão: o único em presets/, hoje `ivp-culto`; liste os arquivos de `presets/` se houver mais)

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
  "observacoes": ""
}
```

- `quantidade`: número inteiro ou `null`.
- `duracao.modo`: `natural` | `bounded` (entre min e max, rígido) | `preferred` (perto de `alvo`).
- `edicao`: `natural` | `dinamico` | `misto` (sem acento).
- `modelo_hook`: `minimal` | `podcast` | `impacto` | `editorial`.
- `observacoes`: qualquer pedido extra do usuário em 1 frase (vai para o curador A).
