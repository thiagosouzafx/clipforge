"""Fontes: Google Fonts baixadas sob demanda para um cache local, e substituta para fonte local que faltar.

Toda fonte é um arquivo em public/fonts, referenciado pelo caminho relativo (é o que o painel, o preset e o render
usam). Fontes do Google ficam em public/fonts/google/<familia>/<Familia>-<peso>[Italic].ttf: o caminho diz qual
fonte é, então outro PC que não tem o arquivo baixa sozinho na primeira vez que precisar (depois funciona offline).

Fonte local (comercial, de branding, ex.: Widescreen Ex) continua como antes: o arquivo vai à mão para public/fonts.
Se faltar, o render usa uma substituta do Google gravada em public/fonts/substituta/<mesmo caminho>, em vez de falhar
(os componentes pedem o arquivo original e, se não existir, o da substituta).

    python -m clipforge.fonts buscar unbounded
    python -m clipforge.fonts baixar "Inter" 700 --italico
    python -m clipforge.fonts verificar          # baixa o que os presets pedem e as substitutas que faltam
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parent.parent
FONTS = REPO / "public" / "fonts"
GOOGLE = "google"
SUBST = "substituta"
CSS_API = "https://fonts.googleapis.com/css2"
CATALOG_URL = "https://fonts.google.com/metadata/fonts"
CATALOG_MAX_AGE = 30 * 24 * 3600
FONT_EXTS = {".ttf", ".otf", ".woff", ".woff2"}
# Sem cabeçalho de navegador moderno, a API CSS2 do Google devolve TrueType (o que o Chromium do render e o
# FontFace do painel carregam do disco sem conversão).
UA = "Mozilla/5.0"
TIMEOUT = 30

# Substituta padrão das fontes comerciais conhecidas: Unbounded é a família larga e pesada do Google mais próxima
# da Widescreen Ex (sans geométrica estendida). O preset pode trocar em `fontes.substitutas`.
DEFAULT_SUBST: dict[str, str] = {
    "Widescreen-Ex-SemiBold.ttf": "Unbounded:600",
    "ivpcast/Widescreen-Ex-Black.ttf": "Unbounded:900",
}

_GOOGLE_PATH = re.compile(r"^google/[a-z0-9-]+/(?P<file>[A-Za-z0-9]+)-(?P<w>[1-9]00)(?P<i>Italic)?\.ttf$")


def slug(family: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", family.lower()).strip("-")


def google_path(family: str, weight: int = 400, italic: bool = False) -> str:
    """Caminho (relativo a public/fonts) da fonte do Google no cache."""
    stem = re.sub(r"[^A-Za-z0-9]", "", family)
    return f"{GOOGLE}/{slug(family)}/{stem}-{int(weight)}{'Italic' if italic else ''}.ttf"


def parse_spec(spec: str) -> tuple[str, int, bool]:
    """"Inter:700", "Inter:700i", "Inter" → (família, peso, itálico)."""
    family, _, w = spec.partition(":")
    w = w.strip().lower()
    italic = w.endswith(("i", "italic"))
    w = re.sub(r"[^0-9]", "", w) or "400"
    return family.strip(), int(w), italic


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def _write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(target)


def download(family: str, weight: int = 400, italic: bool = False, *, root: Path | None = None) -> str:
    """Baixa (uma vez) a fonte do Google Fonts para o cache e devolve o caminho relativo a public/fonts."""
    root = root or FONTS
    rel = google_path(family, weight, italic)
    target = root / rel
    if target.is_file() and target.stat().st_size > 0:
        return rel
    axis = f"ital,wght@{int(italic)},{int(weight)}" if italic else f"wght@{int(weight)}"
    css = _get(f"{CSS_API}?family={urllib.parse.quote(family)}:{axis}").decode("utf-8", "replace")
    urls = re.findall(r"src:\s*url\((https://[^)]+)\)", css)
    if not urls:
        raise ValueError(f"Google Fonts não tem '{family}' no peso {weight}{' itálico' if italic else ''}.")
    _write(target, _get(urls[-1]))  # o último bloco é o subconjunto latino (ou a fonte inteira)
    return rel


def family_of_path(rel: str, root: Path | None = None) -> tuple[str, int, bool] | None:
    """Caminho de cache do Google → (família, peso, itálico). Usa o catálogo para recuperar espaços no nome."""
    m = _GOOGLE_PATH.match(rel.replace("\\", "/"))
    if not m:
        return None
    stem = m.group("file")
    family = next((f["family"] for f in catalog(root=root, offline=True)
                   if re.sub(r"[^A-Za-z0-9]", "", f["family"]) == stem), None)
    if family is None:  # sem catálogo: "PlayfairDisplay" → "Playfair Display"
        family = re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", stem)
    return family, int(m.group("w")), bool(m.group("i"))


def ensure(rel: str | None, *, root: Path | None = None) -> bool:
    """Garante que a fonte do caminho exista; baixa do Google se for do cache. False: arquivo local ausente."""
    if not rel:
        return True
    root = root or FONTS
    if (root / rel).is_file():
        return True
    g = family_of_path(rel, root)
    if g is None:
        return False
    try:
        return download(*g, root=root) == rel or (root / rel).is_file()
    except Exception as err:  # sem internet: o render usa a fonte padrão do estilo, e o doctor avisa
        print(f"[fontes] não consegui baixar {rel}: {err}", file=sys.stderr)
        return False


def substitutes(preset: dict[str, Any] | None = None) -> dict[str, str]:
    """Fonte local → substituta do Google ("Família:peso"); o preset pode acrescentar ou trocar."""
    out = dict(DEFAULT_SUBST)
    out.update(((preset or {}).get("fontes") or {}).get("substitutas") or {})
    return out


def ensure_substitute(rel: str, spec: str | None = None, *, root: Path | None = None,
                      preset: dict[str, Any] | None = None) -> str | None:
    """Fonte local ausente: grava a substituta em public/fonts/substituta/<rel>. Devolve o caminho usado."""
    root = root or FONTS
    if (root / rel).is_file():
        return rel
    spec = spec or substitutes(preset).get(rel)
    if not spec:
        return None
    dst = root / SUBST / rel
    if not dst.is_file():
        src = root / download(*parse_spec(spec), root=root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    return f"{SUBST}/{rel}"


def look_fonts(obj: Any) -> set[str]:
    """Todos os caminhos de fonte (font, emphFont, labelFont) num preset, textStyle ou props."""
    out: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in {"font", "emphFont", "labelFont"} and isinstance(v, str) and Path(v).suffix.lower() in FONT_EXTS:
                out.add(v)
            else:
                out |= look_fonts(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= look_fonts(v)
    return out


def prepare(paths: Iterable[str], *, preset: dict[str, Any] | None = None, root: Path | None = None) -> list[str]:
    """Antes de mostrar ou renderizar: baixa as do Google e põe substituta nas locais que faltam.

    Devolve as fontes que continuam ausentes (local sem substituta, ou sem internet)."""
    root = root or FONTS
    missing = []
    wanted = set(paths) | set(DEFAULT_SUBST)
    for rel in sorted(wanted):
        if ensure(rel, root=root):
            continue
        try:
            if ensure_substitute(rel, root=root, preset=preset):
                continue
        except Exception as err:
            print(f"[fontes] substituta de {rel} indisponível: {err}", file=sys.stderr)
        if rel in set(paths):
            missing.append(rel)
    return missing


def catalog(*, root: Path | None = None, refresh: bool = False, offline: bool = False) -> list[dict[str, Any]]:
    """Famílias do Google Fonts (nome, categoria, pesos), guardadas em public/fonts/google/_catalogo.json."""
    root = root or FONTS
    f = root / GOOGLE / "_catalogo.json"
    fresh = f.is_file() and time.time() - f.stat().st_mtime < CATALOG_MAX_AGE
    if f.is_file() and (offline or (fresh and not refresh)):
        return json.loads(f.read_text(encoding="utf-8"))
    if offline:
        return []
    try:
        raw = _get(CATALOG_URL).decode("utf-8")
        data = json.loads(raw[raw.index("{"):])
    except Exception as err:
        print(f"[fontes] catálogo do Google indisponível: {err}", file=sys.stderr)
        return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else []
    fams = []
    for x in data.get("familyMetadataList", []):
        styles = list((x.get("fonts") or {}).keys())
        weights = sorted({int(s.rstrip("i")) for s in styles if s.rstrip("i").isdigit()})
        fams.append({"family": x["family"], "category": x.get("category", ""), "weights": weights,
                     "italic": any(s.endswith("i") for s in styles), "popularity": x.get("popularity", 9999)})
    fams.sort(key=lambda z: z["popularity"])
    _write(f, json.dumps(fams, ensure_ascii=False).encode("utf-8"))
    return fams


def search(query: str, limit: int = 40, *, root: Path | None = None) -> list[dict[str, Any]]:
    q = query.strip().lower()
    fams = catalog(root=root)
    hits = [f for f in fams if q in f["family"].lower()] if q else fams
    hits.sort(key=lambda f: (not f["family"].lower().startswith(q), f["popularity"]))
    return hits[:limit]


def local_missing(root: Path | None = None) -> list[str]:
    """Fontes comerciais conhecidas que não estão em public/fonts (vão à mão)."""
    root = root or FONTS
    return [rel for rel in DEFAULT_SUBST if not (root / rel).is_file()]


def main(argv: list[str] | None = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    ap = argparse.ArgumentParser(prog="clipforge.fonts", description="Fontes do Google Fonts e substitutas.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("buscar")
    b.add_argument("termo", nargs="?", default="")
    d = sub.add_parser("baixar")
    d.add_argument("familia")
    d.add_argument("peso", nargs="?", type=int, default=400)
    d.add_argument("--italico", action="store_true")
    sub.add_parser("verificar")
    a = ap.parse_args(argv)
    if a.cmd == "buscar":
        for f in search(a.termo):
            print(f"{f['family']:32s} {f['category']:12s} pesos {','.join(map(str, f['weights']))}")
    elif a.cmd == "baixar":
        print(download(a.familia, a.peso, a.italico))
    else:
        from .clip_editor import PRESETS_DIR
        import yaml

        paths: set[str] = set()
        for p in sorted(PRESETS_DIR.glob("*.yaml")):
            paths |= look_fonts(yaml.safe_load(p.read_text(encoding="utf-8")) or {})
        missing = prepare(paths)
        for rel in local_missing():
            print(f"fonte local ausente: {rel} → usando substituta em public/fonts/{SUBST}/{rel}")
        print(json.dumps({"fontes_dos_presets": len(paths), "ausentes": missing}, ensure_ascii=False))
        return 1 if missing else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
