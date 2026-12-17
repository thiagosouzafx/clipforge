"""Biblioteca de trilhas sonoras (escolha manual no painel; a IA não põe trilha).

Onde ficam as trilhas, em cada computador (as duas pastas valem juntas):
- `~/.clipforge/trilhas` (Windows: C:\\Users\\<você>\\.clipforge\\trilhas; macOS: /Users/<você>/.clipforge/trilhas),
  criada sozinha na primeira vez;
- `<pasta do ClipForge>/trilhas`: as trilhas da Meta Sound Collection que vêm com o ClipForge (só os .m4a dessa
  pasta vão no git);
- e, se quiser outra, a variável CLIPFORGE_TRILHAS_DIR.
Mesmo nome em mais de uma pasta: aparece uma vez e vale a da pasta do usuário.
Formatos: mp3, wav, m4a, ogg, aac e mp4 só de áudio (como a Meta Sound Collection entrega; mp4 com vídeo fica
de fora). Trilhas do usuário e as cópias nos jobs não vão para o git.
Um .mp4 escolhido entra no job remuxado para .m4a (mesmo áudio, sem recodificar): a prévia e o render leem o .m4a.

Ao escolher uma trilha num corte, ela é copiada para `<job>/_trabalho/trilhas/`: a prévia e o render leem dali, e o
job continua funcionando em outro PC mesmo sem a trilha na biblioteca dele.

presentation.soundtrack = {"track": "<arquivo>", "file": "_trabalho/trilhas/<arquivo>", "enabled": bool,
                           "offset": s da TRILHA onde o corte começa, "volume": 0-100, "fadeIn": s, "fadeOut": s,
                           "duration": s da trilha}
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .jobpaths import work

EXTS = (".mp3", ".wav", ".m4a", ".ogg", ".aac", ".mp4")
MIME = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".aac": "audio/aac",
        ".mp4": "audio/mp4"}
REPO = Path(__file__).resolve().parent.parent
DEFAULT_VOLUME = 12
FADE_IN = 0.8
FADE_OUT = 1.2


def home_dir() -> Path:
    return Path(os.environ.get("CLIPFORGE_HOME_DIR") or (Path.home() / ".clipforge"))


def library_dirs(create: bool = True) -> list[Path]:
    own = home_dir() / "trilhas"
    if create:
        try:
            own.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    dirs = [own, REPO / "trilhas"]
    extra = os.environ.get("CLIPFORGE_TRILHAS_DIR")
    if extra:
        dirs.append(Path(extra))
    out: list[Path] = []
    for d in dirs:
        if d.is_dir() and d.resolve() not in [x.resolve() for x in out]:
            out.append(d)
    return out


def _cache_dir() -> Path:
    d = home_dir() / "cache" / "trilhas"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(p: Path) -> str:
    st = p.stat()
    return hashlib.sha1(f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8")).hexdigest()[:16]


def duration(p: Path) -> float:
    f = _cache_dir() / f"{_key(p)}.dur"
    if f.is_file():
        try:
            return float(f.read_text(encoding="utf-8"))
        except ValueError:
            pass
    from .nle_session import probe_duration

    d = float(probe_duration(p) or 0.0)
    if d <= 0 and p.suffix.lower() == ".wav":  # sem ffprobe: o WAV se mede com a biblioteca padrão
        import wave

        try:
            with wave.open(str(p), "rb") as w:
                d = w.getnframes() / float(w.getframerate() or 1)
        except (wave.Error, EOFError):
            d = 0.0
    if d > 0:
        f.write_text(str(round(d, 3)), encoding="utf-8")
    return round(d, 3)


def audio_only(p: Path) -> bool:
    """Um .mp4 só entra na biblioteca se não tiver vídeo (sem ffprobe, entra: quem pôs na pasta quis a trilha)."""
    if p.suffix.lower() != ".mp4":
        return True
    f = _cache_dir() / f"{_key(p)}.kind"
    if f.is_file():
        return f.read_text(encoding="utf-8").strip() == "audio"
    try:
        res = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(p)],
                             capture_output=True, text=True, check=False)
    except OSError:
        return True
    kinds = {k.strip() for k in (res.stdout or "").splitlines() if k.strip()}
    if res.returncode != 0 or not kinds:
        return True
    ok = "audio" in kinds and "video" not in kinds
    f.write_text("audio" if ok else "video", encoding="utf-8")
    return ok


def staged_name(track_id: str) -> str:
    """Nome da cópia no job: o .mp4 vira .m4a (Glow.mp4 → Glow.mp4.m4a, sem colidir com um Glow.m4a)."""
    name = Path(str(track_id)).name
    return f"{name}.m4a" if name.lower().endswith(".mp4") else name


def _copy_track(src: Path, dest: Path) -> None:
    if src.suffix.lower() != ".mp4":
        shutil.copy2(src, dest)
        return
    tmp = dest.with_name(dest.stem + ".tmp.m4a")
    try:
        res = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:a:0", "-vn", "-c", "copy",
                              str(tmp)], capture_output=True, check=False)
    except OSError as e:
        raise ValueError("Para usar uma trilha .mp4 é preciso o ffmpeg instalado.") from e
    if res.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"Não deu para ler o áudio de {src.name}.")
    os.replace(tmp, dest)


def list_tracks() -> list[dict[str, Any]]:
    """Trilhas da biblioteca: [{id, name, duration, file, folder}]; id = nome do arquivo (único entre as pastas)."""
    seen: set[str] = set()
    out = []
    for d in library_dirs():
        for p in sorted(d.iterdir(), key=lambda x: x.name.lower()):
            if not p.is_file() or p.suffix.lower() not in EXTS or p.name.startswith(".") or p.name in seen:
                continue
            try:
                if not audio_only(p):
                    continue
                dur = duration(p)
            except OSError:
                dur = 0.0
            seen.add(p.name)
            out.append({"id": p.name, "name": p.stem.replace("_", " "), "duration": dur, "file": p.name,
                        "folder": d.as_posix()})
    return out


def resolve(track_id: str) -> Path:
    name = Path(str(track_id or "")).name
    if not name or name != str(track_id) or Path(name).suffix.lower() not in EXTS:
        raise ValueError("Trilha inválida.")
    for d in library_dirs():
        p = d / name
        if p.is_file():
            return p
    raise ValueError(f"Trilha não encontrada na biblioteca: {name}")


def waveform(track: Path) -> dict[str, Any]:
    """Picos da trilha (20 por segundo), em cache por máquina."""
    from .nle_session import gen_waveform

    f = _cache_dir() / f"{_key(track)}.wave.json"
    if not f.is_file():
        gen_waveform(track, f, bins_per_sec=20)
    data = json.loads(f.read_text(encoding="utf-8"))
    return {"peaksPerSec": data.get("peaksPerSec", 20), "max": data.get("max") or [], "start": 0.0,
            "duration": float(data.get("duration") or 0.0)}


def job_waveform(job: Path, rel: str) -> dict[str, Any]:
    p = _job_file(job, rel)
    return waveform(p)


def _job_file(job: Path, rel: str) -> Path:
    root = work(job, "trilhas").resolve()
    p = (Path(job) / rel).resolve()
    if root not in p.parents or not p.is_file():
        raise ValueError("Trilha do corte não encontrada.")
    return p


def stage(job: Path, track_id: str) -> tuple[str, float]:
    """Copia a trilha para o job (se ainda não está lá) e devolve (caminho relativo ao job, duração)."""
    dest_dir = work(job, "trilhas")
    dest = dest_dir / staged_name(track_id)
    try:
        src = resolve(track_id)
    except ValueError:
        if dest.is_file():  # job vindo de outro PC: a cópia do job basta
            return dest.relative_to(job).as_posix(), duration(dest)
        raise
    remux = src.suffix.lower() == ".mp4"
    stale = not dest.is_file() or (dest.stat().st_mtime < src.stat().st_mtime if remux
                                   else dest.stat().st_size != src.stat().st_size)
    if stale:
        dest_dir.mkdir(parents=True, exist_ok=True)
        _copy_track(src, dest)
    return dest.relative_to(job).as_posix(), duration(dest)


def config(job: Path, cur: dict[str, Any] | None, patch: dict[str, Any]) -> dict[str, Any]:
    """Aplica um ajuste do painel (track, enabled, offset, volume) à trilha do corte, validando cada campo."""
    out = dict(cur or {})
    if patch.get("track"):
        rel, dur = stage(job, str(patch["track"]))
        if out.get("track") != Path(str(patch["track"])).name:
            out["offset"] = 0.0
        out.update(track=Path(str(patch["track"])).name, file=rel, duration=dur)
        out.setdefault("volume", DEFAULT_VOLUME)
        out.setdefault("fadeIn", FADE_IN)
        out.setdefault("fadeOut", FADE_OUT)
        out["enabled"] = True if "enabled" not in patch else bool(patch["enabled"])
    elif "enabled" in patch:
        if patch["enabled"] and not out.get("file"):
            raise ValueError("Escolha uma trilha.")
        out["enabled"] = bool(patch["enabled"])
    if not out.get("file"):
        raise ValueError("Escolha uma trilha.")
    if patch.get("volume") is not None:
        out["volume"] = int(max(0, min(100, float(patch["volume"]))))
    if patch.get("offset") is not None:
        dur = float(out.get("duration") or 0.0)
        hi = max(0.0, dur - 1.0) if dur > 0 else 36000.0
        out["offset"] = round(max(0.0, min(hi, float(patch["offset"]))), 3)
    out.setdefault("offset", 0.0)
    out.setdefault("volume", DEFAULT_VOLUME)
    return out


def edit_prop(pres: dict[str, Any]) -> dict[str, Any] | None:
    """presentation.soundtrack → editData.soundtrack (o que a composição lê). None: o corte nunca teve trilha."""
    st = pres.get("soundtrack")
    if not isinstance(st, dict):
        return None
    if not st.get("enabled") or not st.get("file"):
        return {"enabled": False}
    return {"enabled": True, "file": st["file"], "volume": round(float(st.get("volume", DEFAULT_VOLUME)) / 100.0, 3),
            "offset": float(st.get("offset") or 0.0), "duration": float(st.get("duration") or 0.0),
            "fadeIn": float(st.get("fadeIn", FADE_IN)), "fadeOut": float(st.get("fadeOut", FADE_OUT))}
