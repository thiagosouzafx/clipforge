"""Edvid's copy of earshot 0.4.0 (MIT, Leon Lin: LICENSE in this folder; what was kept and changed: ORIGEM.md).

Only the parts that run without models:
    forge.bank / forge.sfx / forge.kit   the bank of 252 sounds made in code and the film kits built from it
    features                             measurements (BS.1770 loudness, true peak, envelope, spectrum)
    timeline / video                     events, loudness, beat grid, picture cuts and cue sync, all measured

Edvid's own entry point is helpers/sfx.py; import from here only inside the skill.
"""

__version__ = '0.4.0'
