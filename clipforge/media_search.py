"""Busca e download de B-roll / imagens ilustrativas para o ClipForge.

Fontes sem chave: Wikimedia Commons, Openverse (CC, inclui Flickr) e Internet Archive (archive.org).
Com chave no .env: Unsplash (UNSPLASH_ACCESS_KEY), Pexels (PEXELS_API_KEY) e Google CSE (GOOGLE_API_KEY + GOOGLE_CSE_ID).
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
from typing import Any

import requests

UA = {"User-Agent": "ClipForge/2.0 (video editor; local workflow)"}
PEXELS_SEARCH_URL = "https://api.pexels.com/v1/search"
WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
GOOGLE_CSE_URL = "https://www.googleapis.com/customsearch/v1"
OPENVERSE_URL = "https://api.openverse.org/v1/images/"
ARCHIVE_SEARCH_URL = "https://archive.org/advancedsearch.php"
ARCHIVE_META_URL = "https://archive.org/metadata/"
UNSPLASH_SEARCH_URL = "https://api.unsplash.com/search/photos"
# Ordem do "auto": primeiro as que não pedem chave, depois as que pedem (só se a chave existir).
SOURCES = ("wikimedia", "openverse", "archive", "unsplash", "pexels", "google")
SOURCE_LABEL = {"wikimedia": "Wikimedia Commons", "openverse": "Openverse", "archive": "Internet Archive",
                "unsplash": "Unsplash", "pexels": "Pexels", "google": "Google Imagens"}
NEEDS_KEY = {"unsplash": ("UNSPLASH_ACCESS_KEY",), "pexels": ("PEXELS_API_KEY",),
             "google": ("GOOGLE_API_KEY", "GOOGLE_CSE_ID")}
GOOGLE_RIGHTS = {
    "cc": "cc_publicdomain|cc_attribute|cc_sharealike",
    "commercial": "cc_publicdomain|cc_attribute|cc_sharealike|cc_noncommercial",
}


def slugify(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")[:40] or "media"


def _load_env_vars(workspace: Path | str | None = None) -> dict[str, str]:
    vals: dict[str, str] = {}
    candidates = [
        Path(workspace or ".").resolve() / ".env",
        Path(__file__).resolve().parent.parent / ".env",
        Path(".env").resolve(),
    ]
    for env_path in candidates:
        if not env_path.is_file():
            continue
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            clean = line.strip()
            if not clean or clean.startswith("#") or "=" not in clean:
                continue
            k, v = clean.split("=", 1)
            k = k.strip()
            if k not in vals:
                vals[k] = v.strip().strip('"').strip("'")
    for key in ("PEXELS_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CSE_ID", "UNSPLASH_ACCESS_KEY"):
        if os.environ.get(key):
            vals[key] = os.environ[key]
    return vals


def is_image_bytes(data: bytes) -> bool:
    if len(data) < 12:
        return False
    return (
        data[:3] == b"\xff\xd8\xff"
        or data[:8] == b"\x89PNG\r\n\x1a\n"
        or data[:4] == b"GIF8"
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
    )


def _ext_from_bytes(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:4] == b"GIF8":
        return ".gif"
    return ".jpg"


def search_pexels(
    query: str,
    api_key: str,
    *,
    count: int = 3,
    orientation: str | None = None,
    size: str = "large2x",
) -> list[dict[str, Any]]:
    params: dict[str, str | int] = {"query": query, "per_page": max(1, min(count * 2, 40))}
    if orientation in {"landscape", "portrait", "square"}:
        params["orientation"] = orientation
    resp = requests.get(PEXELS_SEARCH_URL, headers={"Authorization": api_key}, params=params, timeout=30)
    resp.raise_for_status()
    out: list[dict[str, Any]] = []
    for p in resp.json().get("photos", []):
        src = p.get("src", {})
        url = src.get(size) or src.get("large") or src.get("original")
        if not url:
            continue
        out.append({
            "source": "pexels",
            "url": url,
            "thumb": src.get("medium") or src.get("small") or url,
            "page": p.get("url", ""),
            "credit": f"Pexels · {p.get('photographer', '?')}",
            "license": "Pexels License",
        })
    return out


def search_wikimedia(query: str, *, count: int = 3, width: int = 1200) -> list[dict[str, Any]]:
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": "6",
        "gsrlimit": str(max(1, min(count * 4, 30))),
        "prop": "imageinfo",
        "iiprop": "url|extmetadata|mime",
        "iiurlwidth": str(width),
    }
    resp = requests.get(WIKIMEDIA_API_URL, params=params, headers=UA, timeout=30)
    resp.raise_for_status()
    pages = (resp.json().get("query", {}) or {}).get("pages", {})
    out: list[dict[str, Any]] = []
    for p in pages.values():
        ii = (p.get("imageinfo") or [{}])[0]
        mime = ii.get("mime", "")
        if not mime.startswith("image/") or mime == "image/svg+xml":
            continue
        meta = ii.get("extmetadata", {}) or {}
        artist = re.sub(r"<[^>]+>", "", (meta.get("Artist", {}) or {}).get("value", "?")).strip()[:48]
        out.append({
            "source": "wikimedia",
            "url": ii.get("thumburl") or ii.get("url"),
            "thumb": ii.get("thumburl") or ii.get("url"),
            "page": ii.get("descriptionurl", ""),
            "credit": artist or "Wikimedia Commons",
            "license": (meta.get("LicenseShortName", {}) or {}).get("value", "CC"),
        })
    return out


def search_google(
    query: str,
    api_key: str,
    cse_id: str,
    *,
    count: int = 3,
    rights: str | None = None,
    img_size: str = "large",
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {
        "key": api_key,
        "cx": cse_id,
        "q": query,
        "searchType": "image",
        "num": max(1, min(count * 2, 10)),
        "imgSize": img_size,
        "safe": "active",
    }
    if rights and rights in GOOGLE_RIGHTS:
        params["rights"] = GOOGLE_RIGHTS[rights]
    resp = requests.get(GOOGLE_CSE_URL, params=params, timeout=30)
    resp.raise_for_status()
    out: list[dict[str, Any]] = []
    for it in resp.json().get("items", []):
        link = it.get("link")
        if not link:
            continue
        page = (it.get("image", {}) or {}).get("contextLink", "")
        out.append({
            "source": "google",
            "url": link,
            "thumb": (it.get("image", {}) or {}).get("thumbnailLink") or link,
            "page": page,
            "credit": it.get("displayLink") or "Google Images",
            "license": rights or "verificar licença",
        })
    return out


def search_openverse(query: str, *, count: int = 6) -> list[dict[str, Any]]:
    """Openverse (api.openverse.org): imagens com licença aberta (Flickr, Wikimedia, museus). Sem chave."""
    params = {"q": query, "page_size": max(1, min(count * 2, 20)), "mature": "false"}
    resp = requests.get(OPENVERSE_URL, params=params, headers=UA, timeout=30)
    resp.raise_for_status()
    out: list[dict[str, Any]] = []
    for it in resp.json().get("results", []) or []:
        url = it.get("url")
        if not url or str(url).lower().endswith(".svg"):
            continue
        lic = " ".join(x for x in (str(it.get("license") or "").upper(), str(it.get("license_version") or "")) if x)
        lic = lic if lic.startswith(("CC0", "PDM")) or not lic else f"CC {lic}"
        out.append({
            "source": "openverse",
            "url": url,
            "thumb": it.get("thumbnail") or url,
            "page": it.get("foreign_landing_url") or "",
            "credit": str(it.get("creator") or it.get("provider") or "Openverse")[:48],
            "license": lic or "CC",
            "width": it.get("width"),
            "height": it.get("height"),
        })
    return out


def search_archive(query: str, *, count: int = 6) -> list[dict[str, Any]]:
    """Internet Archive (archive.org): fotos históricas e de domínio público. Sem chave.

    A busca devolve itens; o arquivo de imagem de cada item é escolhido na hora de baixar (archive_image_url)."""
    params = {
        "q": f"({query}) AND mediatype:(image)",
        "fl[]": ["identifier", "title", "creator", "licenseurl"],
        "rows": max(1, min(count * 2, 30)),
        "output": "json",
    }
    resp = requests.get(ARCHIVE_SEARCH_URL, params=params, headers=UA, timeout=30)
    resp.raise_for_status()
    out: list[dict[str, Any]] = []
    for doc in ((resp.json().get("response") or {}).get("docs") or []):
        ident = doc.get("identifier")
        if not ident:
            continue
        creator = doc.get("creator")
        if isinstance(creator, list):
            creator = creator[0] if creator else ""
        lic = str(doc.get("licenseurl") or "")
        out.append({
            "source": "archive",
            "url": f"archive:{ident}",
            "thumb": f"https://archive.org/services/img/{ident}",
            "page": f"https://archive.org/details/{ident}",
            "credit": str(creator or "Internet Archive")[:48],
            "license": "domínio público" if "publicdomain" in lic else ("CC" if "creativecommons" in lic else "verificar licença"),
        })
    return out


def archive_image_url(ident: str) -> str | None:
    """Maior JPG/PNG original de um item do archive.org (pula miniaturas e derivados)."""
    resp = requests.get(ARCHIVE_META_URL + ident, headers=UA, timeout=30)
    resp.raise_for_status()
    best, best_size = None, 0
    for f in resp.json().get("files", []) or []:
        name = str(f.get("name") or "")
        if not name.lower().endswith((".jpg", ".jpeg", ".png")) or "thumb" in name.lower():
            continue
        size = int(float(f.get("size") or 0))
        if 0 < size <= 15_000_000 and size > best_size:
            best, best_size = name, size
    return f"https://archive.org/download/{ident}/{requests.utils.quote(best)}" if best else None


def search_unsplash(query: str, access_key: str, *, count: int = 6, orientation: str | None = None) -> list[dict[str, Any]]:
    """Unsplash (precisa de UNSPLASH_ACCESS_KEY grátis em unsplash.com/developers)."""
    params: dict[str, Any] = {"query": query, "per_page": max(1, min(count * 2, 30)), "content_filter": "high"}
    if orientation in {"landscape", "portrait", "squarish"}:
        params["orientation"] = orientation
    resp = requests.get(UNSPLASH_SEARCH_URL, params=params,
                        headers={**UA, "Authorization": f"Client-ID {access_key}", "Accept-Version": "v1"}, timeout=30)
    resp.raise_for_status()
    out: list[dict[str, Any]] = []
    for it in resp.json().get("results", []) or []:
        urls = it.get("urls") or {}
        if not urls.get("regular"):
            continue
        out.append({
            "source": "unsplash",
            "url": urls["regular"],
            "thumb": urls.get("small") or urls.get("thumb") or urls["regular"],
            "page": (it.get("links") or {}).get("html", ""),
            "credit": f"{(it.get('user') or {}).get('name', '?')} / Unsplash",
            "license": "Unsplash License",
            "track": (it.get("links") or {}).get("download_location"),
            "width": it.get("width"),
            "height": it.get("height"),
        })
    return out


def available_sources(workspace: Path | str | None = None) -> list[dict[str, Any]]:
    """Fontes de imagem e se cada uma está pronta (as que pedem chave só entram com a chave no .env)."""
    env = _load_env_vars(workspace)
    return [{"id": s, "name": SOURCE_LABEL[s], "ready": all(env.get(k) for k in NEEDS_KEY.get(s, ())),
             "needs": list(NEEDS_KEY.get(s, ()))} for s in SOURCES]


def search_candidates(
    query: str,
    *,
    sources: list[str] | None = None,
    count: int = 6,
    orientation: str | None = None,
    workspace: Path | str | None = None,
) -> dict[str, Any]:
    """Busca sem baixar: devolve miniaturas para escolher no painel. Uma fonte fora do ar não derruba as outras."""
    env = _load_env_vars(workspace)
    wanted = [s for s in (sources or SOURCES) if s in SOURCES]
    items: list[dict[str, Any]] = []
    errors: dict[str, str] = {}
    for s in wanted:
        if not all(env.get(k) for k in NEEDS_KEY.get(s, ())):
            if sources:
                errors[s] = "falta " + " e ".join(NEEDS_KEY[s]) + " no .env"
            continue
        try:
            if s == "wikimedia":
                got = search_wikimedia(query, count=count)
            elif s == "openverse":
                got = search_openverse(query, count=count)
            elif s == "archive":
                got = search_archive(query, count=count)
            elif s == "unsplash":
                got = search_unsplash(query, env["UNSPLASH_ACCESS_KEY"], count=count, orientation=orientation)
            elif s == "pexels":
                got = search_pexels(query, env["PEXELS_API_KEY"], count=count, orientation=orientation)
            else:
                got = search_google(query, env["GOOGLE_API_KEY"], env["GOOGLE_CSE_ID"], count=count)
        except Exception as err:  # noqa: BLE001 - fonte fora do ar ou sem internet
            errors[s] = str(err)[:160]
            continue
        items.extend(got[:count])
    return {"items": items, "errors": errors}


def download_image(item: dict[str, Any], dest: Path | str, *, max_bytes: int = 15_000_000,
                   workspace: Path | str | None = None) -> Path:
    """Baixa a imagem escolhida para `dest` (sem extensão: ela vem do conteúdo). Recusa o que não for imagem."""
    url = str(item.get("url") or "")
    if url.startswith("archive:"):
        url = archive_image_url(url.removeprefix("archive:")) or ""
    if not url.startswith(("https://", "http://")):
        raise ValueError("Endereço de imagem inválido.")
    if item.get("source") == "unsplash" and item.get("track"):
        key = _load_env_vars(workspace).get("UNSPLASH_ACCESS_KEY")
        if key:  # diretriz da API do Unsplash: avisar o download
            try:
                requests.get(str(item["track"]), headers={**UA, "Authorization": f"Client-ID {key}"}, timeout=15)
            except Exception:
                pass
    r = requests.get(url, headers={**UA, "Accept": "image/*"}, timeout=60)
    r.raise_for_status()
    data = r.content
    if len(data) > max_bytes:
        raise ValueError("Imagem grande demais (máx. 15 MB).")
    if not is_image_bytes(data):
        raise ValueError("O endereço não devolveu uma imagem (JPG, PNG, WebP ou GIF).")
    out = Path(dest).with_suffix(_ext_from_bytes(data))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    return out


def search_and_download(
    query: str,
    out_dir: Path | str,
    *,
    source: str = "auto",
    count: int = 3,
    orientation: str | None = None,
    rights: str | None = None,
    workspace: Path | str | None = None,
) -> list[dict[str, Any]]:
    """Pesquisa e baixa imagens reais válidas de Pexels, Wikimedia Commons ou Google CSE."""
    env = _load_env_vars(workspace)
    dest_root = Path(out_dir).resolve()
    dest_root.mkdir(parents=True, exist_ok=True)
    slug = slugify(query)
    mode = (source or "auto").lower()

    pools: list[dict[str, Any]] = []
    if mode == "pexels":
        key = env.get("PEXELS_API_KEY")
        if not key:
            raise RuntimeError("PEXELS_API_KEY não configurada no .env ou ambiente.")
        pools = search_pexels(query, key, count=count, orientation=orientation)
    elif mode == "google":
        gkey, gcse = env.get("GOOGLE_API_KEY"), env.get("GOOGLE_CSE_ID")
        if not gkey or not gcse:
            raise RuntimeError("GOOGLE_API_KEY e/ou GOOGLE_CSE_ID ausentes.")
        pools = search_google(query, gkey, gcse, count=count, rights=rights)
    elif mode == "wikimedia":
        pools = search_wikimedia(query, count=count)
    elif mode in ("openverse", "archive", "unsplash"):
        res = search_candidates(query, sources=[mode], count=count, orientation=orientation, workspace=workspace)
        if not res["items"] and res["errors"]:
            raise RuntimeError(res["errors"].get(mode, "sem resultados"))
        pools = res["items"]
    else:
        if env.get("PEXELS_API_KEY"):
            try:
                pools.extend(search_pexels(query, env["PEXELS_API_KEY"], count=count, orientation=orientation))
            except Exception:
                pass
        if len(pools) < count:
            try:
                pools.extend(search_wikimedia(query, count=count))
            except Exception:
                pass
        if len(pools) < count:
            pools.extend(search_candidates(query, sources=["openverse", "archive", "unsplash"], count=count,
                                           orientation=orientation, workspace=workspace)["items"])
        if len(pools) < count and env.get("GOOGLE_API_KEY") and env.get("GOOGLE_CSE_ID"):
            try:
                pools.extend(search_google(query, env["GOOGLE_API_KEY"], env["GOOGLE_CSE_ID"], count=count, rights=rights))
            except Exception:
                pass

    downloaded: list[dict[str, Any]] = []
    for item in pools:
        if len(downloaded) >= count:
            break
        if not item.get("url"):
            continue
        idx = len(downloaded) + 1
        try:
            out_path = download_image(item, dest_root / f"{slug}-{item['source']}-{idx}", workspace=workspace)
        except Exception:
            continue
        downloaded.append({
            "path": str(out_path),
            "filename": out_path.name,
            "source": item["source"],
            "credit": item["credit"],
            "license": item["license"],
            "page": item["page"],
        })
    return downloaded


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Busca e baixa imagens/B-roll para o ClipForge.")
    ap.add_argument("query")
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--source", choices=["auto", *SOURCES], default="auto")
    ap.add_argument("--count", type=int, default=3)
    ap.add_argument("--orientation", choices=["landscape", "portrait", "square"], default=None)
    ap.add_argument("--rights", choices=["cc", "commercial"], default=None)
    args = ap.parse_args(argv)
    try:
        items = search_and_download(
            args.query,
            args.out_dir,
            source=args.source,
            count=args.count,
            orientation=args.orientation,
            rights=args.rights,
        )
        print(json.dumps({"status": "executed", "count": len(items), "items": items}, ensure_ascii=False, indent=2))
        return 0 if items else 1
    except Exception as err:
        print(json.dumps({"status": "failed", "error": str(err)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
