"""Busca e download de B-roll / imagens ilustrativas para ClipForge (Pexels, Wikimedia Commons e Google CSE)."""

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
    for key in ("PEXELS_API_KEY", "GOOGLE_API_KEY", "GOOGLE_CSE_ID"):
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
            "page": page,
            "credit": it.get("displayLink") or "Google Images",
            "license": rights or "verificar licença",
        })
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
        if len(pools) < count and env.get("GOOGLE_API_KEY") and env.get("GOOGLE_CSE_ID"):
            try:
                pools.extend(search_google(query, env["GOOGLE_API_KEY"], env["GOOGLE_CSE_ID"], count=count, rights=rights))
            except Exception:
                pass

    downloaded: list[dict[str, Any]] = []
    for item in pools:
        if len(downloaded) >= count:
            break
        url = item.get("url")
        if not url:
            continue
        try:
            r = requests.get(url, headers={**UA, "Accept": "image/*"}, timeout=45)
            r.raise_for_status()
            data = r.content
        except Exception:
            continue
        if not is_image_bytes(data):
            continue
        ext = _ext_from_bytes(data)
        idx = len(downloaded) + 1
        out_path = dest_root / f"{slug}-{item['source']}-{idx}{ext}"
        out_path.write_bytes(data)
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
    ap.add_argument("--source", choices=["auto", "pexels", "wikimedia", "google"], default="auto")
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
