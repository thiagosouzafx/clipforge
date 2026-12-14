"""Perfil de hardware do render: núcleos, RAM, GPU e encoder H.264 de hardware, com teste real e fallback.

O render se adapta à máquina (Windows/NVIDIA, Mac/VideoToolbox, Intel QSV, AMD AMF ou só CPU). Cada encoder de
hardware é testado de verdade (1 s de vídeo sintético) antes de ser adotado; o resultado fica em cache por
versão do ffmpeg + driver. Override: variáveis CLIPFORGE_ENCODER / CLIPFORGE_CONCURRENCY / CLIPFORGE_GL /
CLIPFORGE_REMOTION_GPU ou o
arquivo `clipforge.hardware.yaml` na raiz do workspace (chaves encoder, concurrency, gl, remotion_gpu).

    python -m clipforge.hardware        # diagnóstico
"""

from __future__ import annotations

import ctypes
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

GB_PER_INSTANCE = 1.5
CACHE = Path.home() / ".clipforge" / "hardware.json"
PRIORITY = {
    "Darwin": ["h264_videotoolbox", "libx264"],
    "Windows": ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"],
    "Linux": ["h264_nvenc", "h264_qsv", "h264_vaapi", "libx264"],
}


def _ram_gb() -> float:
    try:
        if os.name == "nt":
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 1024**3
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5).stdout
            return int(out.strip()) / 1024**3
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 1024**3
    except Exception:
        return 8.0


def _nvidia() -> dict[str, Any] | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=10).stdout.strip().splitlines()
        if not out:
            return None
        name, drv, mem = [x.strip() for x in out[0].split(",")[:3]]
        return {"vendor": "nvidia", "name": name, "driver": drv, "memory": mem}
    except Exception:
        return None


def _ffmpeg_version() -> str:
    try:
        line = subprocess.run(["ffmpeg", "-hide_banner", "-version"], capture_output=True, text=True, timeout=10).stdout
        return line.splitlines()[0] if line else "?"
    except Exception:
        return "?"


def _listed_encoders() -> set[str]:
    try:
        out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return set()
    return {m.group(1) for m in re.finditer(r"^\s*V\S*\s+(h264_\w+|libx264)\b", out, re.M)}


def encoder_args(encoder: str, quality: str = "master") -> list[str]:
    """Argumentos de vídeo para o encoder. quality: master (intermediário, quase sem perda) ou final."""
    # master = intermediário visualmente sem perda (libx264 CRF 12): a imagem ainda passa pelo Remotion, então
    # perda aqui somaria com a do encode final.
    q = {"master": 13, "final": 18}.get(quality, 18)
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(q), "-b:v", "0",
                "-profile:v", "high", "-pix_fmt", "yuv420p"]
    if encoder == "h264_videotoolbox":
        return ["-c:v", "h264_videotoolbox", "-q:v", str(80 - q), "-profile:v", "high", "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-global_quality", str(q), "-look_ahead", "0", "-pix_fmt", "nv12"]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "quality", "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q),
                "-pix_fmt", "yuv420p"]
    if encoder == "h264_vaapi":
        return ["-vaapi_device", "/dev/dri/renderD128", "-c:v", "h264_vaapi", "-qp", str(q)]
    return ["-c:v", "libx264", "-preset", "fast", "-crf", str(q - 1), "-pix_fmt", "yuv420p"]


def _test_encoder(encoder: str) -> tuple[bool, str]:
    """Teste real: 1 s 1080p sintético. Driver antigo/GPU sem NVENC falha aqui, não no meio do render."""
    cmd = ["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30", "-t", "1",
           *encoder_args(encoder), "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        lines = [ln.split("] ", 1)[-1] for ln in (r.stderr or "").splitlines() if ln.strip()]
        return r.returncode == 0 and not any("Error" in ln for ln in lines), " | ".join(lines[:2])
    except Exception as err:
        return False, str(err)


def _overrides(workspace: Path | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if workspace is not None and (workspace / "clipforge.hardware.yaml").is_file():
        try:
            import yaml
            out.update(yaml.safe_load((workspace / "clipforge.hardware.yaml").read_text(encoding="utf-8")) or {})
        except Exception:
            pass
    for key in ("encoder", "concurrency", "concurrency_fallback", "gl", "remotion_gpu"):
        v = os.environ.get(f"CLIPFORGE_{key.upper()}")
        if v:
            out[key] = v
    return out


@lru_cache(maxsize=4)
def _profile(workspace_key: str) -> dict[str, Any]:
    workspace = Path(workspace_key) if workspace_key else None
    system = platform.system()
    cores = os.cpu_count() or 2
    ram = round(_ram_gb(), 1)
    gpu = _nvidia()
    ffv = _ffmpeg_version()
    listed = _listed_encoders()
    cache_key = f"{ffv}|{(gpu or {}).get('driver')}|{system}"
    cache: dict[str, Any] = {}
    try:
        cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.is_file() else {}
    except Exception:
        cache = {}
    tests: dict[str, Any] = dict(cache.get("tests", {})) if cache.get("key") == cache_key else {}
    ov = _overrides(workspace)
    chosen = "libx264"
    for enc in ([str(ov["encoder"])] if ov.get("encoder") else PRIORITY.get(system, ["libx264"])):
        if enc == "libx264":
            chosen = enc
            break
        if enc not in listed:
            continue
        if enc not in tests:
            ok, err = _test_encoder(enc)
            tests[enc] = {"ok": ok, "error": "" if ok else err}
        if tests[enc]["ok"]:
            chosen = enc
            break
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({**cache, "key": cache_key, "tests": tests}, indent=2), encoding="utf-8")
    except Exception:
        pass
    # Remotion: uma instância do Chromium por núcleo livre, limitada pela RAM (~1,5 GB cada).
    auto_conc = max(1, min(cores - 1, int(ram // GB_PER_INSTANCE), 8))
    conc = int(ov.get("concurrency") or auto_conc)
    gl = str(ov.get("gl") or ("angle" if system == "Windows" else "swangle" if system == "Linux" and not gpu else "default"))
    return {
        "system": system,
        "machine": platform.machine(),
        "cpu": platform.processor() or platform.machine(),
        "cores": cores,
        "ram_gb": ram,
        "gpu": gpu,
        "ffmpeg": ffv,
        "encoders_listed": sorted(listed),
        "encoder_tests": tests,
        "encoder": chosen,
        "remotion_concurrency": conc,
        "remotion_gl": gl,
        # Encoder de GPU do Remotion (NVENC, VideoToolbox...): testado na calibração (remotion_gpu_encode).
        "remotion_hw": None,
        "overrides": ov,
    }


def profile(workspace: Path | str | None = None) -> dict[str, Any]:
    return _profile(str(workspace or ""))


def _machine_key(p: dict[str, Any]) -> str:
    return f"{p['system']}|{p['cpu']}|{p['cores']}|{p['ram_gb']}"


CALIBRATION_VERSION = 2  # v2: aquecimento antes de medir + teste do encoder de GPU do próprio Remotion


def _calibration(workspace: Path | str | None = None) -> dict[str, Any]:
    p = profile(workspace)
    try:
        cal = json.loads(CACHE.read_text(encoding="utf-8")).get("calibration") or {}
    except Exception:
        return {}
    if cal.get("machine") != _machine_key(p) or cal.get("version") != CALIBRATION_VERSION:
        return {}
    return cal


def calibrated_concurrency(workspace: Path | str | None = None) -> int | None:
    """Concurrency medida nesta máquina (benchmark real), se houver. Lida do cache a cada chamada."""
    cal = _calibration(workspace)
    return int(cal["best"]) if cal.get("best") else None


def remotion_gpu_encode(workspace: Path | str | None = None) -> bool:
    """O ffmpeg do próprio Remotion codifica na GPU nesta máquina (testado na calibração)?

    É outro ffmpeg que o do sistema: com NVIDIA, ele funciona mesmo com driver antigo demais para o ffmpeg do sistema.
    Override: CLIPFORGE_REMOTION_GPU=0/1 ou remotion_gpu no clipforge.hardware.yaml.
    """
    ov = profile(workspace)["overrides"]
    if ov.get("remotion_gpu") is not None:
        return str(ov["remotion_gpu"]).lower() in ("1", "true", "yes", "sim")
    return bool(_calibration(workspace).get("gpu_encode"))  # medido mais rápido que o x264 veryfast


def calibrate(workspace: Path | str | None, base_cmd: list[str], out_dir: Path, *, frames: int = 120,
              candidates: list[int] | None = None, cwd: Path | str | None = None) -> dict[str, Any]:
    """Benchmark real do Remotion: renderiza `frames` frames com cada concurrency candidata e guarda a mais rápida.

    "Núcleos − 1" estoura em CPUs antigas (instâncias do Chromium disputando os mesmos núcleos físicos) e
    desperdiça em CPUs novas; medir é o único jeito confiável de render bem em qualquer PC/Mac.
    Antes de medir: um render curto de aquecimento (a 1ª rodada pagava o arranque frio e saía injustamente lenta)
    e, se o encoder de GPU do Remotion funciona aqui, uma corrida GPU × x264 veryfast; as medições de concurrency já
    usam o encoder vencedor.
    `base_cmd` não traz flags de encoder: elas vêm de video_encoder_flags.
    """
    import time
    p = profile(workspace)
    cores = p["cores"]
    cands = candidates or sorted({c for c in (2, max(2, cores // 4), max(2, cores // 2), max(2, (3 * cores) // 4),
                                               p["remotion_concurrency"]) if 1 <= c <= max(1, cores)})
    out_dir.mkdir(parents=True, exist_ok=True)

    def run(flags: list[str], n: int, conc: int) -> tuple[bool, float]:
        out = out_dir / f"bench-{conc}.mp4"
        t0 = time.perf_counter()
        r = subprocess.run([*base_cmd, str(out), f"--frames=0-{n - 1}", f"--concurrency={conc}", "--overwrite", *flags],
                           cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=1800)
        dt = time.perf_counter() - t0
        out.unlink(missing_ok=True)
        return r.returncode == 0, dt

    warm = max(2, p["remotion_concurrency"] // 2)
    run(CPU_ENCODE_FLAGS, 30, warm)  # aquecimento (bundle, cache de disco, Chromium)
    gpu_ok, _ = run(GPU_ENCODE_FLAGS, 10, warm)  # o encoder de GPU do Remotion funciona aqui?
    gpu = False
    if gpu_ok:
        # Os dois encoders têm qualidade igual ou melhor que o antigo x264 medium; fica o mais rápido nesta máquina.
        _, t_cpu = run(CPU_ENCODE_FLAGS, frames, warm)
        ok, t_gpu = run(GPU_ENCODE_FLAGS, frames, warm)
        gpu = ok and t_gpu < t_cpu
    flags = GPU_ENCODE_FLAGS if gpu else CPU_ENCODE_FLAGS
    results: dict[str, float] = {}
    for c in cands:
        ok, dt = run(flags, frames, c)
        if ok:
            results[str(c)] = round(dt, 2)
    if not results:
        return {"best": None, "results": results, "gpu_encode": gpu}
    best = int(min(results, key=lambda k: results[k]))
    try:
        data = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.is_file() else {}
    except Exception:
        data = {}
    data["calibration"] = {"machine": _machine_key(p), "version": CALIBRATION_VERSION, "best": best,
                           "results": results, "frames": frames, "gpu_encode": gpu}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return {"best": best, "results": results, "gpu_encode": gpu}


def master_gpu_ffmpeg(workspace: Path | str | None = None) -> str | None:
    """ffmpeg do Remotion para codificar o master na NVIDIA quando o NVENC do ffmpeg do sistema não funciona.

    Caso típico: driver antigo (placas GTX 10xx param na série 58x) e ffmpeg novo exigindo driver mais recente.
    """
    p = profile(workspace)
    if workspace is None or not p["gpu"] or p["encoder"] != "libx264" or p["overrides"].get("encoder"):
        return None
    if not remotion_gpu_encode(workspace):
        return None
    found = sorted(Path(workspace).glob("node_modules/@remotion/compositor-*/ffmpeg*"))
    return str(found[0]) if found else None


def master_video_args(workspace: Path | str | None = None) -> list[str]:
    return encoder_args(profile(workspace)["encoder"], "master")


def remotion_flags(workspace: Path | str | None = None, safer: int = 0) -> list[str]:
    """Flags de execução do Remotion. safer>0 (nova tentativa após falha intermitente): menos instâncias,
    cache de quadros limitado e prazo maior por quadro."""
    p = profile(workspace)
    # Ordem: override fixo > medida (calibração) > padrão provisório da máquina > estimativa por núcleos/RAM.
    conc = p["remotion_concurrency"] if p["overrides"].get("concurrency") else (
        calibrated_concurrency(workspace) or int(p["overrides"].get("concurrency_fallback") or p["remotion_concurrency"]))
    if safer:
        conc = max(1, conc - safer)
    # Cache de quadros do extrator limitado: o padrão (metade da RAM livre) fazia o processo passar de 4 GB num corte
    # de 1 min e disputar memória com o painel e o navegador.
    flags = [f"--concurrency={conc}", f"--offthreadvideo-cache-size-in-bytes={1_000_000_000 if safer else 2_000_000_000}"]
    if p["remotion_gl"] != "default":
        flags.append(f"--gl={p['remotion_gl']}")
    if safer:
        flags.append("--timeout=90000")
    return flags


# Encode final do Remotion. Medido num corte real (i7-2700K + GTX 1060, 300 frames, SSIM contra referência quase
# sem perda): x264 medium CRF 17 = 0,9902; x264 veryfast CRF 16 = 0,9904 em ~25% menos tempo; NVENC pelo ffmpeg do
# Remotion a 16 Mb/s = 0,9923 (melhor que o medium) e o mais rápido, liberando a CPU para o Chromium.
# Frames capturados do Chromium em JPEG 95 (o padrão do Remotion, 80, tem perda visível em rosto e texto).
REMOTION_QUALITY = ["--codec=h264", "--jpeg-quality=95", "--pixel-format=yuv420p", "--audio-bitrate=192k"]
GPU_ENCODE_FLAGS = ["--hardware-acceleration=required", "--video-bitrate=16M"]
CPU_ENCODE_FLAGS = ["--crf=16", "--x264-preset=veryfast"]


def video_encoder_flags(workspace: Path | str | None = None) -> list[str]:
    return list(GPU_ENCODE_FLAGS if remotion_gpu_encode(workspace) else CPU_ENCODE_FLAGS)


def remotion_quality_flags(workspace: Path | str | None = None, *, encoder: bool = True) -> list[str]:
    """Flags de qualidade do render; com encoder=True inclui as do encoder escolhido (GPU testada ou x264)."""
    return [*REMOTION_QUALITY, *(video_encoder_flags(workspace) if encoder else [])]


def export_signature(workspace: Path | str | None = None) -> str:
    """Entra na chave de cache do render: trocar de encoder refaz o corte."""
    return "h264-" + ("gpu16M" if remotion_gpu_encode(workspace) else "x264vf-crf16") + "-jpeg95-master-crf12-aac192k-bt709-v4"


def summary(workspace: Path | str | None = None) -> str:
    p = profile(workspace)
    gpu = p["gpu"]["name"] + f" (driver {p['gpu']['driver']})" if p["gpu"] else "sem GPU NVIDIA"
    conc = next((f.split("=")[1] for f in remotion_flags(workspace) if f.startswith("--concurrency=")), "?")
    cal = "medida" if calibrated_concurrency(workspace) and not p["overrides"].get("concurrency") else "estimada"
    enc = "GPU" if remotion_gpu_encode(workspace) else "x264 veryfast"
    return (f"{p['system']} · {p['cores']} threads · {p['ram_gb']} GB · {gpu} · encoder {p['encoder']} · "
            f"Remotion concurrency {conc} ({cal}), gl {p['remotion_gl']}, vídeo {enc}")


def main() -> int:
    ws = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    p = profile(ws)
    print(summary(ws))
    print(json.dumps(p, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
