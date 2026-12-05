# Origem: earshot 0.4.0 (MIT)

Esta pasta é uma cópia **parcial e modificada** do [earshot](https://github.com/Leonxlnx/earshot)
de Leon Lin, versão 0.4.0 (commit `591fa3e`), sob a licença MIT (`LICENSE` nesta pasta). A MIT
exige que o aviso de copyright e a licença acompanhem toda cópia: **este `LICENSE` vai no pacote
dos alunos junto com a pasta e não pode ser apagado.** O código daqui continua MIT; a licença
proprietária da Edvid cobre o resto da skill.

A entrada da Edvid é `helpers/sfx.py`. Nada aqui é importado fora dele.

## O que veio

| Parte | Para quê |
|---|---|
| `forge/` (bank, sfx, kit, dsp, fx, polish, knobs, schema, tone, `recipes/`, `fit/`) e os dados `forge/bank/`, `forge/kits/`, `forge/seeds/` | o banco de 252 sons feitos em código e os 4 kits (calm, crisp, minimal, launch) |
| `features.py` | medições: LUFS (BS.1770), true peak, LRA, ruído de fundo, envelope, espectro |
| `timeline.py`, `video.py` | eventos, volume, grade de batida, cortes de imagem e sincronia com os cues |
| `audio.py`, `config.py`, `report.py`, `_callable.py` | base comum |

## O que ficou de fora

Tudo que precisa de modelo ou de rede: CLAP e AST (`models/`), `describe`, `match`, `search`
(`rank` / `find`), `compare` / `ab`, `realness`, `critique`, `profile`, o `llm` (Gemini), o laço de
busca do forge (`forge/__init__.py` original, `critic`, `search`, `viz`, `refsets`), `sheet`
(matplotlib) e a linha de comando do earshot. Dependências que **não** entram: torch,
transformers, huggingface_hub, librosa, matplotlib.

## O que mudou no código copiado

- `config.py` reescrito: só o cache (`EDVID_SOM_HOME`, padrão `~/.cache/edvid/som`). O cache de áudio
  decodificado fica desligado (`EDVID_SOM_CACHE_DECODED=1` liga).
- `__init__.py` e `forge/__init__.py` reduzidos a uma docstring.
- `timeline.py`: sem rótulos de CLAP / AST. As seções vêm só da novidade espectral (Foote) e do volume.
- `features.py`: sem librosa. Onsets e batida vêm dos detectores próprios do `timeline.py`. Saíram
  `harmonic_ratio`, `f0_hz` e `key`.
- `soxr` virou opcional (`audio.resample` cai no `scipy.signal.resample_poly`). A Edvid trabalha em
  48 kHz, então nenhum dos dois roda no caminho normal.
- Nomes de módulo fixos `earshot.forge.recipes.*` (em `schema.py`, `knobs.py`, `bank.py` e nos
  `SimpleNamespace` de `mallet`, `typing` e `pop`) passaram a seguir o pacote onde estão. Sem isso,
  `knobs.recipe_defaults` engolia o `ImportError` e o som saía **diferente sem avisar**.
- Removidas as funções que só serviam aos modelos ou à CLI: `add_cli` / `main` de cada módulo,
  `quality.clap_*` / `describe_pair` / `pair_png`, `spectral.fit_report` / `pair_png`,
  `schema.check_final`, `fit.run_fit` / `run_morph`. As opções `clap=` / `describe=` que restaram
  levantam `NotImplementedError`.

## Conferido (06/11/2026)

- Os 252 sons renderizados por esta cópia, num ambiente **sem** o earshot instalado, são idênticos
  amostra por amostra aos do earshot 0.4.0 (diferença máxima 0,0).
- Os 4 kits renderizam com todos os takes limpos (`kit check`).
- `tests/test_sfx.py` refaz parte disso a cada commit.

## Atualizar a partir do earshot

1. Copiar de novo os mesmos arquivos da versão nova (lista acima).
2. Reaplicar as mudanças desta página (rodar `tests/test_sfx.py`: o teste estático aponta qualquer
   import para um módulo que não veio e qualquer nome `earshot.` fixo).
3. Conferir a paridade: renderizar o banco no earshot e aqui, e comparar amostra por amostra.
