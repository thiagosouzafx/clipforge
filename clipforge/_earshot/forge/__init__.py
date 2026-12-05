"""earshot forge, as Edvid carries it: the shipped sound bank and its renderers only.

Upstream, `earshot forge` is a search loop that writes synthesis recipes and scores them with CLAP / AST critics.
Edvid keeps what that loop produced, not the loop: the recipes (recipes/), the fitted models (fit/), the bank files
that pin each sound's parameters (bank/*.json, seeds/*.json) and the model-free renderers and checks (bank.py,
sfx.py, kit.py, dsp.py, fx.py, polish.py, knobs.py, schema.py, tone.py). Every sample is computed; no recording
ships here. The search, its critic and its reports stay in earshot itself.
"""
