"""Inspect, render and resume an explicitly approved Remotion batch."""

import argparse
from contextlib import contextmanager
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import time

from . import jobpaths
from .jobpaths import work
from .finishing import (
    _has_audio_stream,
    assemble_master_audio,
    build_timeline_map,
    classify_color_profile,
    mux_master_audio,
    remap_presentation_for_timeline,
    remap_subtitles_for_timeline,
    run_numeric_qc,
    social_sdr_color_filter,
    verify_sdr_color_output,
)
from .gatekeeper import Gatekeeper, calculate_approval_snapshot
from .matting import load_matting_overlays
from .publication import plan_publication, write_publication
from .hardware import (calibrate, calibrated_concurrency, encoder_args, master_gpu_ffmpeg, master_video_args,
                       profile as hardware_profile,
                       export_signature, remotion_flags, remotion_quality_flags, summary as hardware_summary)
from .joins import joins_of, video_ranges
from .runtime import digest, file_identity, file_sha256, operation_lock, read_json, write_json


# Versão da saída do render. Suba à mão SÓ quando uma mudança de código muda o vídeo de cortes que já existem
# (layout, legenda, cor, áudio). Refatorar, corrigir erro ou acelerar não muda: deixe como está e nada é refeito.
RENDER_VERSION = 1


def render_data(item):
    """Dados que definem o vídeo de um corte, sem caminhos de mídia (que mudam a cada execução)."""
    props = dict(item["props"])
    for key in ("videoSrc", "proxyHeadroomStart", "proxyHeadroomEnd", "showHud", "humanDecision", "sfxSrc", "mattingOverlays"):
        props.pop(key, None)
    return digest({"composition": item["composition"], "entry": item.get("entry", "remotion/index.ts"), "props": props})


def legacy_render(previous, trusted_path):
    """Render feito antes da chave por dados (sem render_version) que ainda vale: o corte estava renderizado e
    aprovado antes deste lote e o MP4 é o mesmo registrado. Assim, atualizar o código não refaz o que já saiu."""
    if previous.get("render_version") or previous.get("status") != "passed" or not trusted_path:
        return None
    artifact = Path(previous.get("artifact") or "")
    if not artifact.is_file() or Path(trusted_path).resolve() != artifact.resolve():
        return None
    return artifact if previous.get("sha256") == file_sha256(artifact) else None


@contextmanager
def job_temp(job_dir):
    """Temporários do Remotion e do Chromium numa pasta do job: dois lotes não disputam a mesma pasta e limpar o
    job limpa tudo."""
    folder = work(job_dir, "tmp")
    folder.mkdir(parents=True, exist_ok=True)
    saved = {k: os.environ.get(k) for k in ("TEMP", "TMP", "TMPDIR")}
    os.environ.update({k: str(folder) for k in saved})
    try:
        yield folder
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def probe(path):
    output = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                            capture_output=True, text=True, check=True)
    return json.loads(output.stdout)


def validate_video(path, duration, width, height):
    data = probe(path)
    video = next((s for s in data["streams"] if s["codec_type"] == "video"), {})
    audio = next((s for s in data["streams"] if s["codec_type"] == "audio"), {})
    if (video.get("width"), video.get("height")) != (width, height):
        raise ValueError("Resolução de mídia incompatível.")
    if video.get("codec_name") != "h264" or audio.get("codec_name") != "aac":
        raise ValueError("Saída exige H.264/AAC.")
    if abs(float(data["format"]["duration"]) - duration) > 0.15:
        raise ValueError("Duração de mídia incompatível com o corte.")
    if video.get("avg_frame_rate") != "30/1":
        raise ValueError("A saída deve ter 30 FPS.")
    return {"inspection": "automated", "duration": float(data["format"]["duration"]), "width": width, "height": height,
            "bitrate": int(data["format"].get("bit_rate", 0)), "size": Path(path).stat().st_size}


class RenderProgress:
    """Progresso real do lote em <job>/render-progress.json (lido pelo painel): corte n/total, etapa, %, frames,
    fps de render, ETA do corte e do lote e uma miniatura do trecho que está sendo renderizado."""

    WEIGHTS = {"preparando": (0, 8), "montando": (8, 14), "calibrando": (14, 14), "renderizando": (14, 86), "codificando": (86, 92),
               "áudio": (92, 95), "qc": (95, 99), "capa": (99, 100)}

    def __init__(self, job_dir, clip_ids, titles=None):
        self.path = work(job_dir, "render/render-progress.json")
        self.thumb = work(job_dir, "render/render-thumb.jpg")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.ids = list(clip_ids)
        self.titles = titles or {}
        self.t0 = time.time()
        self.clip_t0 = self.t0
        self.done: list[str] = []
        self.failed: list[str] = []
        self.durations: list[float] = []
        self.state = {}
        self.cur = None
        self.master = None
        self._last_thumb = 0.0
        self._write(stage="preparando", pct=0.0)

    def start_clip(self, cid, frames_total=0, master=None):
        self.cur, self.clip_t0, self.master = cid, time.time(), master
        self.state = {"frames_total": int(frames_total), "rendered": 0, "encoded": 0}
        self.render_t0 = None
        self.stage("montando")

    def stage(self, name, sub=0.0):
        a, b = self.WEIGHTS.get(name, (0, 100))
        self._write(stage=name, pct=a + (b - a) * max(0.0, min(1.0, sub)))

    def frames(self, rendered=None, encoded=None, total=None):
        if total:
            self.state["frames_total"] = int(total)
        if rendered is not None:
            if self.render_t0 is None:
                self.render_t0 = (time.time(), int(rendered))
            self.state["rendered"] = int(rendered)
        if encoded is not None:
            self.state["encoded"] = int(encoded)
        tot = max(1, self.state.get("frames_total") or 1)
        r, e = self.state["rendered"] / tot, self.state["encoded"] / tot
        if r < 1:
            self._write(stage="renderizando", pct=14 + 72 * r + 0 * e)
        else:
            self._write(stage="codificando", pct=86 + 6 * e)
        self._maybe_thumb(r)

    def end_clip(self, ok=True):
        if self.cur:
            (self.done if ok else self.failed).append(self.cur)
            self.durations.append(time.time() - self.clip_t0)
        self.cur = None
        self._write(stage="pronto" if ok else "falhou", pct=100.0)

    def finish(self, status, delivery=None):
        self._write(stage=status, pct=100.0, finished=True, delivery=delivery)

    def _maybe_thumb(self, r):
        # Miniatura a cada ~2 s: frame do master (a imagem do trecho, sem os gráficos) no ponto renderizado.
        now = time.time()
        if not self.master or now - self._last_thumb < 2.0:
            return
        self._last_thumb = now
        try:
            dur = self.state.get("frames_total", 0) / 30.0
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, r * dur - 0.05):.2f}", "-i", str(self.master),
                            "-frames:v", "1", "-vf", "crop=ih*9/16:ih,scale=216:-2", "-q:v", "5", str(self.thumb)],
                           capture_output=True, timeout=10)
        except Exception:
            pass

    def _write(self, *, stage, pct, finished=False, delivery=None):
        now = time.time()
        n = len(self.ids)
        idx = (self.ids.index(self.cur) + 1) if self.cur in self.ids else len(self.done) + len(self.failed)
        elapsed_clip = now - self.clip_t0
        eta_clip = (elapsed_clip * (100 - pct) / pct) if self.cur and pct > 3 else None
        rem = n - len(self.done) - len(self.failed) - (1 if self.cur else 0)
        avg = (sum(self.durations) / len(self.durations)) if self.durations else (
            (elapsed_clip * 100 / pct) if self.cur and pct > 3 else None)
        eta_batch = ((eta_clip or 0) + rem * avg) if avg else None
        # fps só do Remotion em si (sem a montagem do master nem o bundle), medido desde o 1º frame relatado.
        r0 = getattr(self, "render_t0", None)
        fps = ((self.state.get("rendered", 0) - r0[1]) / (now - r0[0])
               if stage == "renderizando" and r0 and now - r0[0] > 1 else None)
        batch_pct = 100.0 * (len(self.done) + len(self.failed) + (pct / 100 if self.cur else 0)) / max(1, n)
        data = {
            "updated_at": now, "started_at": self.t0, "total": n, "index": idx, "clip_id": self.cur,
            "title": self.titles.get(self.cur) if self.cur else None, "stage": stage, "pct": round(pct, 1),
            "batch_pct": round(min(100.0, batch_pct), 1),
            "frames_done": self.state.get("rendered", 0), "frames_total": self.state.get("frames_total", 0),
            "render_fps": round(fps, 1) if fps else None,
            "eta_clip_s": round(eta_clip) if eta_clip is not None else None,
            "eta_batch_s": round(eta_batch) if eta_batch is not None else None,
            "done": list(self.done), "failed": list(self.failed),
            "clip_seconds": [round(d, 1) for d in self.durations], "elapsed_s": round(now - self.t0),
            "thumb": self.thumb.is_file() and self.cur is not None, "finished": finished, "delivery": delivery,
        }
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except Exception:
            pass


_RENDERED = re.compile(r"Rendered (\d+)/(\d+)")
_ENCODED = re.compile(r"Encoded (\d+)/(\d+)")


def _dims(path):
    video = next((s for s in probe(path)["streams"] if s["codec_type"] == "video"), {})
    return video.get("width"), video.get("height")


def assert_render_source(source, master, props, public_dir):
    """Reprova o render se a mídia do Remotion não for o master da fonte original na resolução nativa."""
    src = str(props.get("videoSrc") or "")
    used = Path(public_dir) / src
    if not used.is_file() or file_sha256(used) != file_sha256(master):
        raise ValueError(f"Render não está lendo o master da fonte: {src}")
    if "proxy" in src.lower() or "proxies" in src.lower():
        raise ValueError(f"Render apontando para proxy: {src}")
    if _dims(master) != _dims(source):
        raise ValueError(f"Master {_dims(master)} difere da resolução nativa da fonte {_dims(source)}.")


def progress_run(command, workspace, log, progress=None):
    """logged_run com leitura linha a linha da saída do Remotion ("Rendered x/y", "Encoded x/y")."""
    if progress is None:
        return logged_run(command, workspace, log)
    with Path(log).open("a", encoding="utf-8") as output:
        proc = subprocess.Popen(command, cwd=workspace, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
        last = 0.0
        for line in proc.stdout:  # type: ignore[union-attr]
            output.write(line)
            m, e = _RENDERED.search(line), _ENCODED.search(line)
            if (m or e) and time.time() - last > 0.4:
                last = time.time()
                progress.frames(rendered=int(m.group(1)) if m else None, encoded=int(e.group(1)) if e else None,
                                total=int((m or e).group(2)))
        code = proc.wait()
    if code:
        tail = Path(log).read_text(encoding="utf-8", errors="replace")[-6000:]
        raise ValueError(f"{friendly_failure(tail)} (log: {log})")


_ANSI = re.compile(r"\x1b\[[0-9;]*m")
# Falha intermitente do extrator de quadros do Remotion (o processo "compositor" fecha no meio do render):
# não depende do corte; refazer costuma passar.
_TRANSIENT = ("Could not extract frame from compositor", "Request closed", "was called but not cleared after",
              "Target closed", "Session closed", "Compositor exited",
              "Timed out evaluating page function", "exceeded rendering the component",
              # O Chromium não abriu a tempo (o Remotion espera 25 s, fixo): PC ocupado ou antivírus.
              "while trying to connect to the browser", "Failed to launch the browser", "Browser closed")


def friendly_failure(tail: str) -> str:
    """Motivo de falha legível (sem cores ANSI nem pilha de código) para o painel e o log."""
    text = _ANSI.sub("", tail)
    frame = re.search(r"rendering frame (\d+)", text)
    if "connect to the browser" in text or "launch the browser" in text or "Browser closed" in text:
        return ("O navegador do render (Chromium) não abriu a tempo: o computador estava ocupado. Já tentei de novo "
                "sozinho; se persistir, feche programas pesados e renderize de novo.")
    if any(t in text for t in _TRANSIENT):
        at = f" no quadro {frame.group(1)}" if frame else ""
        return (f"O Remotion travou ao ler o vídeo{at} (falha intermitente do extrator de quadros, não do corte). "
                "Já tentei de novo sozinho; se persistir, feche outros programas pesados e renderize de novo.")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    err = next((ln for ln in reversed(lines) if re.search(r"\b(Error|Erro|error:)", ln)), lines[-1] if lines else "")
    return err[:300]


def is_transient_failure(error: Exception) -> bool:
    text = str(error)
    return "extrator de quadros" in text or "Chromium) não abriu" in text or any(t in text for t in _TRANSIENT)


def with_retries(run, log, progress=None, attempts=3):
    """Roda run(attempt) e repete falhas intermitentes (Chromium que não abre, extrator de quadros) com menos
    instâncias e prazo maior. Outras falhas sobem na hora."""
    for attempt in range(attempts):
        try:
            return run(attempt)
        except ValueError as err:
            if attempt == attempts - 1 or not is_transient_failure(err):
                raise
            with Path(log).open("a", encoding="utf-8") as fh:
                fh.write(f"[retry] tentativa {attempt + 2} após falha intermitente do Remotion" + chr(10))
            if progress:
                progress.stage(f"tentando de novo ({attempt + 2}/{attempts})")
            time.sleep(3 * (attempt + 1))


def archive_delivery(dest: Path, old: Path) -> None:
    """Só uma entrega visível: a anterior vai para _trabalho/entregas-antigas (nada é apagado).

    Move arquivo por arquivo e mantém a pasta entrega/: o Explorer aberto nela trava o rename da pasta no Windows,
    mas não o dos arquivos. Arquivo preso (aberto num player) é copiado para o arquivo antigo e fica onde está."""
    if not dest.is_dir() or not any(dest.iterdir()):
        return
    old.mkdir(parents=True, exist_ok=True)
    for item in list(dest.iterdir()):
        if item.name == jobpaths.VERSIONS_DIR:
            continue  # versões guardadas ao reabrir um corte ficam na entrega
        try:
            shutil.move(str(item), str(old / item.name))
        except OSError:
            if item.is_file() and not (old / item.name).exists():
                shutil.copy2(item, old / item.name)


def logged_run(command, workspace, log):
    with Path(log).open("a", encoding="utf-8") as output:
        result = subprocess.run(command, cwd=workspace, stdout=output, stderr=subprocess.STDOUT)
    if result.returncode:
        tail = Path(log).read_text(encoding="utf-8", errors="replace")[-6000:]
        raise ValueError(f"{friendly_failure(tail)} (log: {log})")


def master_run(head, color_flags, master, workspace, log):
    """Gera o master. head = entradas, filtros e mapas do ffmpeg; o encoder vem do perfil de hardware.

    Com NVENC só no ffmpeg do Remotion (que não tem os filtros), o ffmpeg do sistema decodifica e filtra e entrega
    quadros crus a ele por um pipe. Se falhar, codifica na CPU como antes.
    """
    tail = [*color_flags, "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(master)]
    gpu_ffmpeg = master_gpu_ffmpeg(workspace)
    if gpu_ffmpeg:
        feed = [*head, "-c:v", "rawvideo", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-f", "matroska", "-"]
        encode = [gpu_ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "matroska", "-i", "-",
                  *encoder_args("h264_nvenc", "master"), *tail]
        with Path(log).open("a", encoding="utf-8") as output:
            print("[hardware] master na GPU (NVENC)", file=output)
            output.flush()
            source = subprocess.Popen(feed, cwd=workspace, stdout=subprocess.PIPE, stderr=output)
            try:
                code = subprocess.run(encode, cwd=workspace, stdin=source.stdout, stdout=output,
                                      stderr=subprocess.STDOUT).returncode
            finally:
                source.stdout.close()
                source_code = source.wait()
            if not code and not source_code:
                return
            print("[hardware] master na GPU falhou; refazendo na CPU", file=output)
    logged_run([*head, *master_video_args(workspace), *tail], workspace, log)


def material(workspace, item):
    """Bind the actual presentation, entry point and local imported assets."""
    entry = (workspace / item.get("entry", "remotion/index.ts")).resolve()
    if not entry.is_relative_to(workspace / "remotion") or not entry.is_file():
        raise ValueError("Entry point deve existir dentro de remotion/.")
    for name in ("ClipReviewComposition.tsx", "PodcastAdaptiveComposition.tsx"):
        component = workspace / "remotion" / name
        if component.exists() and re.search(r"<(?:AbsoluteFill|Video)\b[^>]*?\s(?:from|trimBefore|startFrom)\s*=\s*\{\s*[1-9]\d*\s*\}", component.read_text(encoding="utf-8"), re.S):
            raise ValueError(f"{name}: offset literal no componente compartilhado. Use o trim individual.")
    resources = list((workspace / "remotion").rglob("*"))
    # Cache do Google Fonts e substitutas entram só quando o corte usa: baixar uma fonte nova não refaz os renders.
    cached = (workspace / "public/fonts/google", workspace / "public/fonts/substituta")
    resources += [p for p in (workspace / "public").rglob("*")
                  if p.suffix.lower() in {".ttf", ".otf", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".svg", ".webp"}
                  and not any(p.is_relative_to(c) for c in cached)]
    from . import fonts as fontlib

    used = fontlib.look_fonts(item["props"])
    fontlib.prepare(used, root=workspace / "public/fonts")
    resources += [workspace / "public/fonts" / rel for rel in used]
    resources += [workspace / "public/fonts" / fontlib.SUBST / rel for rel in used | set(fontlib.DEFAULT_SUBST)]
    resources += [workspace / "remotion.config.ts", workspace / "package-lock.json",
                  workspace / "public/fonts/Widescreen-Ex-SemiBold.ttf", entry]
    assets = []
    for path in sorted(set(resources)):
        if path.is_file() and path.suffix.lower() in {".ts", ".tsx", ".json", ".ttf", ".otf", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".svg", ".webp"}:
            assets.append([path.relative_to(workspace).as_posix(), file_sha256(path)])
    font = workspace / "public/fonts/Widescreen-Ex-SemiBold.ttf"
    if not font.is_file() and not (workspace / "public/fonts" / fontlib.SUBST / "Widescreen-Ex-SemiBold.ttf").is_file():
        raise ValueError("Fonte Widescreen ausente e sem substituta (rode com internet: clipforge fonts verificar).")
    props = dict(item["props"])
    for key in ("videoSrc", "proxyHeadroomStart", "proxyHeadroomEnd", "showHud", "humanDecision", "sfxSrc", "mattingOverlays"):
        props.pop(key, None)
    return digest({"entry": str(entry.relative_to(workspace)), "composition": item["composition"],
                   "props": props, "assets": assets})


def check_item(clip, item):
    props = item["props"]
    if str(item.get("composition", "")).endswith("-shortform-vertical"):
        if props.get("clipId") != clip["id"]:
            raise ValueError(f"{clip['id']}: clipId do Shortform diverge do plano.")
        if not isinstance(props.get("editData"), dict):
            raise ValueError(f"{clip['id']}: editData ausente na composição Shortform.")
        sf_style = (clip.get("presentation") or {}).get("shortformStyle")
        if sf_style and props["editData"].get("style") != sf_style:
            raise ValueError(f"{clip['id']}: shortformStyle diverge da prévia aprovada.")
        return
    if props.get("openingHook") != clip.get("presentation", {}).get("openingHook"):
        raise ValueError(f"{clip['id']}: hook da composição diverge do plano.")
    presentation = clip.get("presentation", {})
    for key in (
        "coverFrame",
        "editStyle",
        "captionPreset",
        "captionConfig",
        "emphasisWords",
        "audioAdjustments",
        "sourceIntervals",
        "sfxEnabled",
        "sfxProfile",
        "sfxEvents",
        "behindPerson",
    ):
        default = 0 if key == "coverFrame" and key in props else None
        if props.get(key) != presentation.get(key, default):
            raise ValueError(f"{clip['id']}: {key} diverge do plano.")
    if props.get("subtitleFontSize") != presentation.get("subtitleFontSize", 26) or props.get("showSubtitles") != presentation.get("showSubtitles", True):
        raise ValueError(f"{clip['id']}: legenda divergente da prévia.")
    total = max(1, int((clip["source_end_seconds"]-clip["source_start_seconds"])*30+.5))
    if "coverFrame" in props and (not props.get("openingHook") or not 0 <= props["coverFrame"] < total):
        raise ValueError(f"{clip['id']}: capa precisa de hook e frame dentro do corte.")
    previous_end = 0
    for cue in (props.get("editStyle") or {}).get("cues", []):
        if not previous_end <= cue["startFrame"] < cue["endFrame"] <= total or not cue["text"].strip():
            raise ValueError(f"{clip['id']}: ênfase vazia, sobreposta ou fora do corte.")
        if "cutawayFrame" in cue and not 0 <= cue["cutawayFrame"] <= total-(cue["endFrame"]-cue["startFrame"]):
            raise ValueError(f"{clip['id']}: imagem de apoio ultrapassa o corte.")
        previous_end = cue["endFrame"]
    expected = {"clipId": clip["id"], "version": clip["version"],
                "inPointSeconds": clip["source_start_seconds"], "outPointSeconds": clip["source_end_seconds"],
                "aspectRatio": "9:16"}
    if any(props.get(k) != v for k, v in expected.items()):
        raise ValueError(f"{clip['id']}: propriedades não correspondem à versão do plano.")
    required = {"showSubtitles", "subtitleFontSize", "containSource", "scenes"}
    if not required.issubset(props):
        raise ValueError("Informe propriedades completas, incluindo containSource e scenes (lista vazia se não houver).")
    for key in ("staticCameraX","scenes"):
        if key in presentation and not props.get("segments") and props.get(key) != presentation[key]:
            raise ValueError(f"{clip['id']}: enquadramento divergente da prévia.")
    if props.get("containSource"):
        raise ValueError("Composição preservando quadro integral exige ajuste visual antes da produção vertical.")
    if not props.get("scenes") and "staticCameraX" not in props and not props.get("segments"):
        raise ValueError("Falta plano visual explícito aprovado.")


def vertical_props(clip):
    presentation = clip.get("presentation", {})
    start = clip['source_start_seconds']
    end = clip['source_end_seconds']
    props = {
        'clipId': clip['id'],
        'title': clip['title'],
        'theme': clip['central_idea'],
        'version': clip['version'],
        'adjudicatedVerdict': 'passa',
        'videoSrc': '',
        'proxyHeadroomStart': start,
        'proxyHeadroomEnd': end,
        'inPointSeconds': start,
        'outPointSeconds': end,
        'showSubtitles': presentation.get('showSubtitles', True),
        'subtitleFontSize': presentation.get('subtitleFontSize', 26),
        'showHud': False,
        'aspectRatio': '9:16',
        'originalNominalStart': start,
        'originalNominalEnd': end,
        'humanDecision': 'pending',
        'containSource': False,
        'openingHook': presentation['openingHook'],
        'coverFrame': presentation.get('coverFrame', 0),
        **{
            k: presentation[k]
            for k in (
                'editStyle',
                'captionPreset',
                'captionConfig',
                'emphasisWords',
                'audioAdjustments',
                'sourceIntervals',
                'sfxEnabled',
                'sfxProfile',
                'sfxEvents',
                'behindPerson',
            )
            if k in presentation
        },
        'scenes': [],
    }
    return props


def adaptive_props(clip, segments):
    cursor = 0
    normalized = []
    total = max(1, int((clip['source_end_seconds'] - clip['source_start_seconds'])*30+.5))
    for segment in segments:
        def boundary(side):
            if side+'Frame' in segment:
                return segment[side+'Frame']
            seconds = segment.get(side+'Seconds', segment.get(side+'_seconds'))
            if seconds is None:
                raise ValueError(f"{clip['id']}: segmento sem tempo de {side}.")
            return round((seconds - clip['source_start_seconds'])*30)
        start, end = boundary('start'), boundary('end')
        if end <= 0 or start >= total:
            continue
        start, end = max(0, start), min(total, end)
        # Older switcher maps store the time of the last visible frame as their end.
        if normalized and 'startFrame' not in segment and start == cursor + 1:
            normalized[-1]['endFrame'] = start
            cursor = start
        if start != cursor or not start < end:
            raise ValueError(f"{clip['id']}: lacuna ou sobreposição no enquadramento.")
        shot = segment.get('sourceShotType', segment.get('source_shot_type'))
        if shot not in ('wide_two_shot', 'camera_aberta','camera_fechada','host_closeup','guest_closeup'):
            raise ValueError(f"{clip['id']}: classifique o plano da câmera.")
        wide = shot in ('wide_two_shot','camera_aberta')
        camera = segment.get('cameraX', segment.get('camera_x'))
        if wide:
            camera = segment.get('topCameraX', segment.get('top_camera_x', camera))
        speaker = segment.get('activeSpeaker', segment.get('active_speaker', 'unknown'))
        if (not wide or speaker != 'unknown') and (not isinstance(camera,(int,float)) or not 0 <= camera <= 1920):
            raise ValueError(f"{clip['id']}: falta âncora do rosto no plano.")
        normalized.append(dict(segment, startFrame=start, endFrame=end))
        cursor = end
    if cursor != total:
        raise ValueError(f"{clip['id']}: o enquadramento precisa cobrir o corte inteiro.")
    return {
        **vertical_props(clip),
        'segments': normalized,
        'guestHorizontalOffsetPx': 0,
        'splitSubtitleTop': '34%',
        'closedShotLayout': 'full_vertical',
        'guestCameraX': 955,
        'wideGuestCameraX': 340,
        'wideHostCameraX': 1580,
        'wideCenterCameraX': 960,
        'topHeightPercent': 0.6833,
        'bottomHeightPercent': 0.3167,
        'topCropScale': 1.45,
        'topCropOffsetY': -110,
    }


def validate_highlights(clips):
    """Regras dos destaques ATIVOS. Destaque rejeitado/retirado na curadoria não conta e não bloqueia o render
    dos outros cortes (antes, 3 destaques rejeitados com o mesmo intervalo travavam o lote inteiro)."""
    specials = [clip for clip in clips if clip.get("highlight") and clip.get("status") != "withdrawn"
                and clip.get("curation_status") != "rejected"]
    if not specials:
        return
    voices = [clip["highlight"].get("voice") for clip in specials]
    creators = [str(clip["highlight"].get("creator_id") or "").strip() for clip in specials]
    if len(set(voices)) != len(voices) or not set(voices) <= {"reporter", "narrador", "provocador"}:
        raise ValueError("Destaques ativos precisam de vozes distintas (reporter, narrador, provocador).")
    if len(set(creators)) != len(creators) or "" in creators:
        raise ValueError("Destaques ativos precisam de agentes autores distintos.")
    windows = [(clip["source_start_seconds"], clip["source_end_seconds"]) for clip in specials]
    if len(set(windows)) != len(windows):
        raise ValueError("Dois destaques ativos têm o mesmo intervalo; rejeite um deles na revisão.")
    for clip in specials:
        if clip.get("curation_status") == "passed" and not clip.get("presentation", {}).get("editStyle"):
            raise ValueError(f"{clip['id']}: destaque aprovado sem montagem dinâmica.")


def build_spec(plan_path, framing_path, output_path, clip_ids=None, shortform=None):
    """Build production props from the approved plan and adaptive framing artifact."""
    plan_path = Path(plan_path).resolve()
    framing_path = Path(framing_path).resolve() if framing_path else None
    output_path = Path(output_path).resolve()
    plan = read_json(plan_path)
    validate_highlights(plan["clips"])
    framing = read_json(framing_path) if framing_path else {}
    framing_by_id = {item['clip_id']: item for item in framing.get('clips', [])}
    selected = set(clip_ids or [clip['id'] for clip in plan['clips']])
    items = []
    for clip in plan['clips']:
        if clip['id'] not in selected or clip.get('curation_status') != 'passed':
            continue
        frame = framing_by_id.get(clip['id'])
        if framing_path is None:
            presentation = clip.get('presentation', {})
            use_shortform = (
                shortform is True
                or (shortform is None and (
                    bool(presentation.get('shortformStyle'))
                    or (work(plan_path.parent, "preview") / clip['id'] / 'edit-data.json').is_file()
                ))
            )
            if use_shortform:
                from .nle_session import build_shortform_props
                sf_props = build_shortform_props(plan_path.parent, clip, {})
                items.append({
                    'id': clip['id'],
                    'composition': f"{clip['id']}-shortform-vertical",
                    'entry': 'remotion/index.ts',
                    'props': sf_props,
                })
                continue
            if not presentation.get('openingHook') or not ('staticCameraX' in presentation or presentation.get('scenes')):
                raise ValueError(f"{clip['id']}: informe hook e enquadramento vertical do plano.")
            props = vertical_props(clip)
            props.update({k:presentation[k] for k in ('staticCameraX','scenes') if k in presentation})
            items.append({'id': clip['id'], 'composition': f"{clip['id']}-vertical", 'entry':'remotion/index.ts','props':props})
            continue
        if frame is None or frame.get('version') != clip['version']:
            raise ValueError(f"{clip['id']}: enquadramento ausente ou pertencente a outra versão.")
        presentation = clip.get('presentation', {})
        hook = presentation.get('openingHook')
        if not hook:
            raise ValueError(f"{clip['id']}: openingHook ausente.")
        segments = frame.get('segments', [])
        if not segments:
            raise ValueError(f"{clip['id']}: enquadramento adaptativo vazio.")
        props = adaptive_props(clip, segments)
        items.append({'id': clip['id'], 'composition': f"{clip['id']}-preview-vertical",
                      'entry': 'remotion/index.ts', 'props': props})
    if clip_ids and selected != {item['id'] for item in items}:
        raise ValueError('O lote pedido contém IDs ausentes ou sem curadoria aprovada.')
    if not items:
        raise ValueError('Nenhum corte aprovado para construir a especificação.')
    spec = {'items': items}
    write_json(output_path, spec)
    return {'status': 'created', 'count': len(items), 'artifact': str(output_path)}


def export_cover(video, cover, workspace, log):
    # Decode frame zero from the actual master deliverable for exact poster parity.
    temporary = cover.with_suffix(".part.png")
    logged_run(["ffmpeg", "-v", "error", "-y", "-i", str(video), "-map", "0:v:0",
                "-frames:v", "1", "-update", "1", str(temporary)], workspace, log)
    temporary.replace(cover)


def cover_frame(presentation, duration_seconds, fps=30):
    """Frame da capa na linha do tempo do corte: o escolhido no painel ou 1,5 s (depois do primeiro piscar)."""
    total = max(1, int(round(float(duration_seconds) * fps)))
    chosen = presentation.get("coverFrame")
    frame = int(chosen) if chosen is not None else int(1.5 * fps)
    return max(0, min(total - 1, frame))


def export_shortform_cover(runner, entry, composition, props, cover, frame, public_dir, chromium, props_path, workspace, log):
    """Capa desenhada: o quadro limpo do corte no frame escolhido com o hook diagramado dentro da área 3:4
    (grade do perfil). Mesmo enquadramento, zoom e estilo do vídeo; sem legenda, sem animação."""
    write_json(props_path, {**props, "coverMode": True})
    temporary = cover.with_suffix(".part.png")
    with_retries(lambda attempt: logged_run(
        [*runner, "still", entry, composition, str(temporary), "--props", str(props_path), f"--frame={int(frame)}",
         "--image-format=png", "--public-dir", str(public_dir), "--browser-executable", str(chromium),
         *[f for f in remotion_flags(workspace, safer=attempt) if f.startswith(("--gl=", "--timeout="))], "--overwrite"],
        workspace, log), log)
    temporary.replace(cover)


def mark_rendered(plan_path, clip_id, snapshot, output):
    with operation_lock(plan_path.with_suffix(".lock")):
        gate = Gatekeeper()
        result = gate.verify_clip(plan_path, clip_id)
        if not result.authorized or result.snapshot_sha256 != snapshot:
            raise ValueError("Aprovação mudou antes de registrar o resultado.")
        plan = read_json(plan_path)
        clip = next(c for c in plan["clips"] if c["id"] == clip_id)
        clip.update(render_status="passed", render_path=str(output))
        gate.validator.validate(plan)
        write_json(plan_path, plan)


def approve_batch(plan_path, clip_ids=None):
    """Record explicit human approval after production assets have been bound."""
    plan_path = Path(plan_path).resolve()
    with operation_lock(plan_path.with_suffix('.lock')):
        plan = read_json(plan_path)
        selected = set(clip_ids or [clip['id'] for clip in plan['clips']])
        known = {clip['id'] for clip in plan['clips']}
        missing = selected - known
        if missing:
            raise ValueError(f"Cortes ausentes no plano: {', '.join(sorted(missing))}")
        approved = []
        for clip in plan['clips']:
            if clip['id'] not in selected:
                continue
            if clip.get('curation_status') != 'passed':
                raise ValueError(f"{clip['id']}: curadoria ainda não passou.")
            if not clip.get('presentation', {}).get('assets_sha256'):
                raise ValueError(f"{clip['id']}: execute production prepare antes da aprovação.")
            clip.update(human_decision='approved', human_approval_version=clip['version'])
            clip.pop('approval_snapshot_sha256', None)
            clip['approval_snapshot_sha256'] = calculate_approval_snapshot(plan, clip)
            approved.append({'id': clip['id'], 'version': clip['version'],
                             'snapshot_sha256': clip['approval_snapshot_sha256']})
        gate = Gatekeeper()
        gate.validator.validate(plan)
        write_json(plan_path, plan)
    return {'status': 'approved', 'clips': approved, 'artifact': str(plan_path)}


def runtime_paths(workspace, browser=None):
    cli = None
    for parent in (workspace, *workspace.parents):
        candidate = parent / "node_modules/@remotion/cli/remotion-cli.js"
        if candidate.is_file():
            cli = candidate
            if browser is None:
                folder = parent / "node_modules/.remotion/chrome-headless-shell"
                name = "chrome-headless-shell.exe" if sys.platform == "win32" else "chrome-headless-shell"
                browser = next((p for p in folder.rglob(name) if p.is_file()), None)
            break
    if browser is None and os.environ.get("CLIPFORGE_BROWSER"):
        # Edge testado: o render do Remotion cai com "write EOF". Use o chrome-headless-shell.
        browser = Path(os.environ["CLIPFORGE_BROWSER"])
    node = shutil.which("node")
    if not cli or not node or browser is None or not Path(browser).is_file():
        raise ValueError("Instale o Remotion local e forneça um Chromium existente com --browser-executable. A produção não baixa dependências.")
    return node, cli, Path(browser).resolve()


def isolated_public_dir(workspace, plan_path, namespace, key, master, extra_files=None):
    """Expose only the current master, shared fonts, and clip SFX/mattes to Remotion's bundler."""
    target = work(plan_path.parent, "render-public") / key
    fonts = workspace / 'public/fonts'
    if not fonts.is_dir():
        raise ValueError('Diretório de fontes públicas ausente.')
    shutil.copytree(fonts, target / 'fonts', dirs_exist_ok=True)
    # SFX fixos das composições (legenda empilhada, flash dos cortes): sem eles o render cai no 1º som.
    sfx = workspace / 'public/sfx'
    if sfx.is_dir():
        shutil.copytree(sfx, target / 'sfx', dirs_exist_ok=True)
    exposed_master = target / 'production' / namespace / f'{key}.mp4'
    exposed_master.parent.mkdir(parents=True, exist_ok=True)
    if exposed_master.exists():
        if file_sha256(exposed_master) != file_sha256(master):
            raise ValueError('Master isolado existente diverge do master aprovado.')
    else:
        try:
            os.link(master, exposed_master)
        except OSError:
            shutil.copy2(master, exposed_master)
    for src_file, rel_path in (extra_files or ()):
        src_p = Path(src_file)
        if not src_p.is_file():
            continue
        dst_p = target / rel_path
        dst_p.parent.mkdir(parents=True, exist_ok=True)
        if not dst_p.exists() or file_sha256(dst_p) != file_sha256(src_p):
            shutil.copy2(src_p, dst_p)
    return target


def run_batch(plan_path, spec_path, workspace, execute=False, bind=False, browser=None, repair=False, trusted=None):
    """trusted = {id do corte: render_path} dos cortes que estavam renderizados e aprovados antes deste lote."""
    if execute:
        with job_temp(Path(plan_path).resolve().parent):
            return _run_batch(plan_path, spec_path, workspace, execute, bind, browser, repair, trusted or {})
    return _run_batch(plan_path, spec_path, workspace, execute, bind, browser, repair, trusted or {})


def _run_batch(plan_path, spec_path, workspace, execute, bind, browser, repair, trusted):
    workspace = Path(workspace).resolve()
    plan_path = Path(plan_path).resolve()
    plan = read_json(plan_path)
    gate = Gatekeeper()
    gate.validator.validate(plan)
    validate_highlights(plan["clips"])
    spec = read_json(spec_path)
    items = spec["items"]
    if not items or len({i["id"] for i in items}) != len(items):
        raise ValueError("Lote vazio ou com IDs repetidos.")
    clips = {c["id"]: c for c in plan["clips"]}
    batch_clips = [clips[item["id"]] for item in items]
    includes_publication = any(c.get("social_copy") or c.get("presentation", {}).get("openingHook") for c in batch_clips)
    if includes_publication:
        draft_blocks = plan_publication(batch_clips, draft=True)
    source = (plan_path.parent / plan["source"]["path"]).resolve()
    if not source.is_file():
        raise ValueError("Fonte original ausente.")
    state_path = plan_path.parent / "production-state.json"
    state = read_json(state_path) if state_path.exists() else {"clips": {}}
    results = []
    with operation_lock(workspace / "public/.clipforge-production.lock"):
        prepared_hash = file_sha256(source) if bind else None
        runtime = runtime_paths(workspace, browser) if execute else None
        progress = RenderProgress(plan_path.parent, [i["id"] for i in items],
                                  {c["id"]: c.get("title", c["id"]) for c in batch_clips}) if execute else None
        for item in items:
            clip = clips[item["id"]]
            check_item(clip, item)
            if item["composition"] == f"{clip['id']}-preview-vertical":
                framing_file = plan_path.parent / "framing_plan_v2.json"
                frames = read_json(framing_file)["clips"] if framing_file.exists() else []
                frame_plan = next((f for f in frames if f["clip_id"] == clip["id"] and f["version"] == clip["version"]), None)
                if not frame_plan or not frame_plan.get("segments"):
                    raise ValueError(f"{clip['id']}: falta o mapa de câmera vigente usado no Studio.")
                approved_props = adaptive_props(clip, frame_plan["segments"])
                media_fields = {"videoSrc","proxyHeadroomStart","proxyHeadroomEnd","humanDecision","showHud"}
                if any(item["props"].get(k) != v for k,v in approved_props.items() if k not in media_fields):
                    raise ValueError(f"{clip['id']}: o spec diverge da prévia adaptativa. Reconstrua com build-spec.")
            signature = material(workspace, item)
            if not execute:
                if bind:
                    with operation_lock(plan_path.with_suffix(".lock")):
                        current = read_json(plan_path)
                        if digest(current) != digest(plan):
                            raise ValueError("Plano alterado durante prepare; releia o estado.")
                        if clip["human_decision"] == "approved":
                            if not repair:
                                raise ValueError("Prepare deve ocorrer antes da aprovação. Registre nova versão visual com evidence apply.")
                            clip.update(human_decision="pending", render_status="not_started")
                            for field in ("human_approval_version", "approval_snapshot_sha256", "render_path"):
                                clip.pop(field, None)
                        actual_hash = prepared_hash
                        if plan["source"].get("sha256") and plan["source"]["sha256"] != actual_hash:
                            raise ValueError("A fonte original foi alterada.")
                        plan["source"]["sha256"] = actual_hash
                        clip.setdefault("presentation", {})["assets_sha256"] = signature
                        write_json(plan_path, plan)
                results.append({"id": clip["id"], "presentation_sha256": signature})
                continue
            # A prepared signature must be bound to the human-approved snapshot.
            if clip.get("presentation", {}).get("assets_sha256") != signature:
                raise ValueError("Apresentação não vinculada ao plano aprovado. Execute inspect antes da aprovação.")
            authorization = gate.verify_clip(plan_path, clip["id"])
            if not authorization.authorized:
                raise ValueError("; ".join(authorization.reasons))
            current_source = file_identity(source)
            if not plan["source"].get("sha256"):
                raise ValueError("Fonte sem hash aprovado. Execute prepare antes da aprovação.")
            source_cache = state.get("source", {})
            source_hash = source_cache.get("sha256") if source_cache.get("identity") == current_source else file_sha256(source)
            if plan["source"].get("sha256") and plan["source"]["sha256"] != source_hash:
                raise ValueError("A fonte original foi alterada.")
            state["source"] = {"identity": current_source, "sha256": source_hash}
            source_meta = probe(source)
            video = next(s for s in source_meta["streams"] if s["codec_type"] == "video")
            src_w, src_h = int(video["width"]), int(video["height"])
            is_shortform_v = item["composition"].endswith("-shortform-vertical")
            if not is_shortform_v and (src_w, src_h) != (1920, 1080):
                raise ValueError("Este perfil Remotion usa coordenadas 1920x1080. Configure outro perfil antes de produzir.")
            color_info = classify_color_profile(video)
            pixel_color_flt, color_flags = social_sdr_color_filter(color_info)
            sfx_file = work(plan_path.parent, "sfx") / f"{clip['id']}.wav"
            sfx_sig = file_sha256(sfx_file) if sfx_file.is_file() else None
            overlays = load_matting_overlays(plan_path.parent, clip["id"], clip["version"])
            matte_assets: list[tuple[Path, str]] = []
            valid_overlays: list[dict] = []
            for ov in overlays:
                if not ov.get("fallback") and ov.get("matteSrc"):
                    m_path = plan_path.parent / ov["matteSrc"]
                    if m_path.is_file():
                        matte_assets.append((m_path, ov["matteSrc"]))
                        valid_overlays.append(ov)
            mattes_sig = [file_sha256(p) for p, _ in matte_assets] if matte_assets else None
            # Chave por DADOS do corte (+ RENDER_VERSION). Código do ClipForge, do Remotion e do Chromium não
            # entram: atualizar o programa não refaz cortes prontos.
            key = digest({"snapshot": authorization.snapshot_sha256, "data": render_data(item),
                          "source": source_hash, "sfx": sfx_sig, "mattes": mattes_sig,
                          "export": export_signature(workspace), "render_version": RENDER_VERSION})
            # Tudo técnico em _trabalho/renders-tecnico; a entrega (entrega/) recebe links dos aprovados.
            technical = work(plan_path.parent, "renders-tecnico")
            technical.mkdir(parents=True, exist_ok=True)
            output_dir = technical
            output = output_dir / f"{clip['id']}-v{clip['version']}-{key[:12]}.mp4"
            log = technical / f"{key}.log"
            if includes_publication:
                output = technical / output.name
            cover = output.with_suffix(".png")
            previous = state["clips"].get(clip["id"], {})
            old = legacy_render(previous, trusted.get(clip["id"]))
            if old is not None:
                output, cover = old, old.with_suffix(".png")
                previous.update(key=key, render_version=RENDER_VERSION, artifact=str(old))
                state["clips"][clip["id"]] = previous
                write_json(state_path, state)
            presentation = clip.get("presentation", {})
            transcript_path = plan_path.parent / "transcript.json"
            transcript_data = read_json(transcript_path) if transcript_path.is_file() else None
            if presentation.get("sourceIntervals"):
                # J/L-cut é deslocamento do corte de IMAGEM (presentation.joins, igual à prévia): o áudio
                # emenda seco, sem antecipação por mixagem.
                t_map = build_timeline_map(
                    [{**iv, "jCutFrames": 0} for iv in presentation["sourceIntervals"]],
                    transcript=transcript_data,
                    media_path=source,
                )
            else:
                t_map = build_timeline_map(
                    [{"sourceStart": clip["source_start_seconds"], "sourceEnd": clip["source_end_seconds"]}]
                )
            duration = t_map["total_duration_seconds"]
            video_metadata_has_real_file = _has_audio_stream(source)
            if previous.get("key") == key and output.is_file() and previous.get("sha256") == file_sha256(output):
                if video_metadata_has_real_file and previous.get("real_media"):
                    qc = run_numeric_qc(
                        output,
                        expected_duration=duration,
                        expected_width=1080,
                        expected_height=1920,
                        splice_times=t_map["splice_times"],
                        require_bt709_tv=True,
                    )
                    if not qc["passed"]:
                        raise ValueError("; ".join(qc["blockers"]))
                else:
                    qc = validate_video(output, duration, 1080, 1920)
                if item["props"].get("openingHook") and (not cover.exists() or previous.get("cover_sha256") != file_sha256(cover)):
                    export_cover(output, cover, workspace, log)
                    previous["cover_sha256"] = file_sha256(cover)
                    write_json(state_path, state)
                mark_rendered(plan_path, clip["id"], authorization.snapshot_sha256, output)
                results.append({"id": clip["id"], "status": "cached", "artifact": str(output), "qc": qc})
                if progress:
                    progress.cur = clip["id"]
                    progress.end_clip(True)
                continue
            if progress:
                progress.start_clip(clip["id"], frames_total=round(duration * 30))
                with Path(log).open("a", encoding="utf-8") as fh:
                    fh.write(f"[hardware] {hardware_summary(workspace)}" + chr(10))
            state["clips"][clip["id"]] = {
                "key": key,
                "status": "rendering",
                "artifact": str(output),
                "log": str(log),
                "source_color": color_info,
                "timeline_map": t_map,
            }
            write_json(state_path, state)
            namespace = digest(str(plan_path))[:12]
            # Masters ficam no job (_trabalho/masters), não no workspace: limpar o job limpa tudo.
            media_dir = work(plan_path.parent, "masters") / namespace
            media_dir.mkdir(parents=True, exist_ok=True)
            master = media_dir / f"{key}.mp4"
            start = clip["source_start_seconds"]
            bt709_setparams = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
            vf_master = f"{pixel_color_flt},fps=30,{bt709_setparams}" if pixel_color_flt else f"fps=30,{bt709_setparams}"
            try:
                if not (master.is_file() and previous.get("key") == key and previous.get("master_sha256") == file_sha256(master)):
                    if len(t_map["slices"]) == 1:
                        master_run(
                            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", str(start),
                             "-i", str(source), "-t", str(duration), "-map", "0:v:0", "-map", "0:a:0",
                             "-vf", vf_master],
                            color_flags, master, workspace, log,
                        )
                    else:
                        inputs = []
                        v_parts = []
                        vf_slice = f"{pixel_color_flt},setpts=PTS-STARTPTS" if pixel_color_flt else "setpts=PTS-STARTPTS"
                        a_parts = []
                        v_spans = video_ranges(
                            [{"start": sl["source_start"], "end": sl["source_end"]} for sl in t_map["slices"]],
                            joins_of(presentation),
                        )
                        for s_idx, sl in enumerate(t_map["slices"]):
                            v_a, v_b = v_spans[s_idx]
                            inputs.extend(["-ss", f"{v_a:.4f}", "-t", f"{v_b - v_a:.4f}", "-i", str(source)])
                            # Sem fps por fatia: arredondar cada fatia para 30 fps perdia frames e o master
                            # saía com média != 30/1. O fps=30 entra uma vez, depois do concat.
                            v_parts.append(f"[{s_idx}:v]{vf_slice}[v{s_idx}]")
                            a_parts.append(f"[{s_idx}:a]aresample=48000[a{s_idx}]")
                        cat_v = "".join(f"[v{i}]" for i in range(len(t_map["slices"]))) + f"concat=n={len(t_map['slices'])}:v=1:a=0,fps=30,{bt709_setparams}[vout]"
                        cat_a = "".join(f"[a{i}]" for i in range(len(t_map["slices"]))) + f"concat=n={len(t_map['slices'])}:v=0:a=1[aout]"
                        fc = ";".join([*v_parts, *a_parts, cat_v, cat_a])
                        master_run(
                            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *inputs,
                             "-filter_complex", fc, "-map", "[vout]", "-map", "[aout]"],
                            color_flags, master, workspace, log,
                        )
                validate_video(master, duration, src_w, src_h)
                if progress:
                    progress.master = master
                    progress.stage("renderizando")
                if video_metadata_has_real_file and color_info.get("color_profile") != "sdr_bt709":
                    master_color_check = verify_sdr_color_output(master)
                    if not master_color_check["tags_bt709_tv"]:
                        raise ValueError("Master SDR convertido falhou na validação de tags bt709/tv.")
                state["clips"][clip["id"]].update(master=str(master), master_sha256=file_sha256(master))
                write_json(state_path, state)
                if item["composition"].endswith("-shortform-vertical"):
                    props = dict(
                        item["props"],
                        videoSrc=f"production/{namespace}/{key}.mp4",
                        proxyHeadroomStart=0.0,
                        proxyHeadroomEnd=duration,
                        inPointSeconds=0.0,
                        outPointSeconds=duration,
                    )
                elif len(t_map["slices"]) > 1:
                    remapped_pres = remap_presentation_for_timeline(item["props"], t_map)
                    props = dict(
                        remapped_pres,
                        videoSrc=f"production/{namespace}/{key}.mp4",
                        proxyHeadroomStart=0.0,
                        proxyHeadroomEnd=duration,
                        inPointSeconds=0.0,
                        outPointSeconds=duration,
                        showHud=False,
                        humanDecision="approved",
                    )
                    if transcript_data:
                        props["subtitleSegments"] = remap_subtitles_for_timeline(
                            transcript_data.get("segments", []), t_map
                        )
                else:
                    props = dict(
                        item["props"],
                        videoSrc=f"production/{namespace}/{key}.mp4",
                        proxyHeadroomStart=start,
                        proxyHeadroomEnd=clip["source_end_seconds"],
                        showHud=False,
                        humanDecision="approved",
                    )
                extra_stage: list[tuple[Path, str]] = list(matte_assets)
                if sfx_file.is_file():
                    sfx_rel = f"sfx/{clip['id']}.wav"
                    extra_stage.append((sfx_file, sfx_rel))
                    props["sfxSrc"] = sfx_rel
                if valid_overlays:
                    props["mattingOverlays"] = valid_overlays
                ed_props = props.get("editData") if isinstance(props.get("editData"), dict) else {}
                for bucket in ("inserts", "behind", "splitInserts", "splitVideos", "images"):
                    for entry_it in ed_props.get(bucket) or []:
                        if isinstance(entry_it, dict) and entry_it.get("src"):
                            rel_s = str(entry_it["src"]).lstrip("/")
                            cand_s = plan_path.parent / rel_s
                            if cand_s.is_file():
                                extra_stage.append((cand_s, rel_s))
                if isinstance(ed_props.get("soundtrack"), dict) and ed_props["soundtrack"].get("file"):
                    rel_st = str(ed_props["soundtrack"]["file"]).lstrip("/")
                    cand_st = plan_path.parent / rel_st
                    if cand_st.is_file():
                        extra_stage.append((cand_st, rel_st))
                # Regra inviolável: o render lê o master feito da FONTE ORIGINAL em resolução nativa. Trechos da
                # prévia (segments/audioSegments apontam para o proxy do painel) nunca entram no render.
                for k_prev in ("segments", "audioSegments"):
                    props.pop(k_prev, None)
                props_path = technical / f"{key}-props.json"
                write_json(props_path, props)
                node, cli, chromium = runtime
                entry = str((workspace / item.get("entry", "remotion/index.ts")).resolve())
                render_public = isolated_public_dir(workspace, plan_path, namespace, key, master, extra_files=extra_stage)
                assert_render_source(source, master, props, render_public)
                master_wav = technical / f"{key}-master-audio.wav"
                if video_metadata_has_real_file:
                    visual_render = technical / f"{key}-visual.mp4"
                    if calibrated_concurrency(workspace) is None and not hardware_profile(workspace)["overrides"].get("concurrency"):
                        # Uma vez por máquina: mede a concurrency mais rápida do Remotion neste hardware.
                        if progress:
                            progress.stage("calibrando")
                        gl = [f for f in remotion_flags(workspace) if not f.startswith("--concurrency=")]
                        cal = calibrate(workspace, [node, str(cli), "render", entry, item["composition"],
                                                    "--props", str(props_path), *remotion_quality_flags(workspace, encoder=False), *gl, "--public-dir", str(render_public),
                                                    "--browser-executable", str(chromium)],
                                        technical / "_calibracao", cwd=workspace)
                        with Path(log).open("a", encoding="utf-8") as fh:
                            fh.write(f"[hardware] calibração Remotion: {cal}" + chr(10))
                    render_cmd = [node, str(cli), "render", entry, item["composition"], str(visual_render),
                                  "--props", str(props_path), *remotion_quality_flags(workspace), "--overwrite",
                                  "--public-dir", str(render_public), "--browser-executable", str(chromium)]
                    # Falha intermitente (Chromium que não abre, extrator de quadros): refaz com menos instâncias,
                    # cache menor e prazo maior por quadro.
                    with_retries(lambda attempt: progress_run(
                        [*render_cmd, *remotion_flags(workspace, safer=attempt)], workspace, log, progress), log, progress)
                    if progress:
                        progress.stage("áudio")
                    assemble_master_audio(
                        source,
                        t_map,
                        master_wav,
                        localized_gains=presentation.get("audioAdjustments"),
                        sfx_wav=sfx_file if sfx_file.is_file() else None,
                    )
                    mux_master_audio(
                        visual_render,
                        master_wav,
                        output,
                        video_crf_copy=True,
                        color_flags=color_flags,
                    )
                    if progress:
                        progress.stage("qc")
                    qc = run_numeric_qc(
                        output,
                        expected_duration=duration,
                        expected_width=1080,
                        expected_height=1920,
                        splice_times=t_map["splice_times"],
                        reference_audio_media=(master_wav if len(t_map["slices"]) > 1 else source),
                        reference_audio_offset_seconds=(0.0 if len(t_map["slices"]) > 1 else start),
                        reference_video_frame_media=visual_render,
                        require_bt709_tv=True,
                    )
                    if not qc["passed"]:
                        raise ValueError(f"Falha de QC numérico: {'; '.join(qc['blockers'])}")
                else:
                    with_retries(lambda attempt: logged_run(
                        [node, str(cli), "render", entry, item["composition"], str(output), "--props", str(props_path),
                         *remotion_quality_flags(workspace), *remotion_flags(workspace, safer=attempt), "--overwrite",
                         "--public-dir", str(render_public), "--browser-executable", str(chromium)], workspace, log), log)
                    qc = validate_video(output, duration, 1080, 1920)
                if material(workspace, item) != signature or file_identity(source) != current_source:
                    raise ValueError("Fonte ou composição mudou durante a execução.")
                current_authorization = gate.verify_clip(plan_path, clip["id"])
                if not current_authorization.authorized or current_authorization.snapshot_sha256 != authorization.snapshot_sha256:
                    raise ValueError("Plano ou aprovação mudou durante a execução.")
                if item["props"].get("openingHook") or ((item["props"].get("editData") or {}).get("hook") or {}).get("enabled"):
                    if progress:
                        progress.stage("capa")
                    if item["composition"].endswith("-shortform-vertical") and video_metadata_has_real_file:
                        export_shortform_cover(
                            [node, str(cli)], entry, item["composition"], props, cover,
                            cover_frame(presentation, duration), render_public, chromium, technical / f"{key}-cover-props.json",
                            workspace, log)
                    else:
                        export_cover(output, cover, workspace, log)
                    state["clips"][clip["id"]]["cover_sha256"] = file_sha256(cover)
                state["clips"][clip["id"]].update(status="passed", sha256=file_sha256(output), qc=qc,
                                                   render_version=RENDER_VERSION,
                                                   real_media=video_metadata_has_real_file,
                                                   master=str(master), master_identity=file_identity(master))
                mark_rendered(plan_path, clip["id"], authorization.snapshot_sha256, output)
                results.append({"id": clip["id"], "status": "executed", "artifact": str(output), "qc": qc})
                if progress:
                    progress.end_clip(True)
            except Exception as error:
                state["clips"][clip["id"]].update(status="failed", error=str(error)[-1800:])
                results.append({"id": clip["id"], "status": "failed", "log": str(log), "error": str(error)[-1800:]})
                if progress:
                    progress.end_clip(False)
            write_json(state_path, state)
        failed = any(r.get("status") == "failed" for r in results)
        result = {"status": "failed" if failed else "passed", "clips": results}
        if includes_publication and bind:
            prev_txt = work(plan_path.parent, "render") / "textos-para-postagem-previa.txt"
            prev_txt.parent.mkdir(parents=True, exist_ok=True)
            result["publication"] = str(write_publication(prev_txt, draft_blocks))
        if includes_publication and execute and not failed:
            current = read_json(plan_path)["clips"]
            delivered = [c for c in current if c.get("render_status") == "passed"
                         and c.get("human_decision") == "approved" and c.get("social_copy")]
            from .delivery import organize_delivery
            ids = [c["id"] for c in delivered]
            revision = digest([(c["id"], c["render_path"], c["title"], c["social_copy"]) for c in delivered])[:12]
            dest = jobpaths.delivery(plan_path.parent)
            try:
                archive_delivery(dest, work(plan_path.parent, "entregas-antigas") / f"entrega-{time.strftime('%Y%m%d-%H%M%S')}")
                delivery = organize_delivery(plan_path, dest, clip_ids=ids,
                                             manifest_dir=work(plan_path.parent, "render") / f"entrega-{revision}")
                result.update(delivery=delivery["directory"], publication=delivery["publication"])
                if delivery.get("warnings"):
                    result["warnings"] = delivery["warnings"]
            except OSError as error:
                # Os renders estão prontos e no cache; só a montagem da pasta falhou. "Tentar de novo" refaz em segundos.
                result.update(status="failed", error=(
                    f"Os {len(ids)} cortes renderizaram, mas não consegui montar a pasta entrega: "
                    f"{Path(getattr(error, 'filename', '') or dest).name} está aberto em outro programa. "
                    "Feche o player e clique em Tentar de novo (não renderiza de novo)."))
        if progress:
            progress.finish("concluído" if not failed else "falhou", delivery=result.get("delivery"))
    return result


def produce_shortform_batch(
    plan_or_job_dir,
    *,
    workspace=None,
    clip_ids=None,
    browser=None,
    repair=True,
):
    """Prepara SFX/matting/Root Shortform, constrói spec.json e executa produção em lote para cortes aprovados."""
    p = Path(plan_or_job_dir).resolve()
    plan_path = (p / "edit-plan.json") if p.is_dir() else p
    job_dir = plan_path.parent
    ws = Path(workspace).resolve() if workspace else Path.cwd()
    plan = read_json(plan_path)

    from .matting import generate_matting_for_clip
    from .nle_session import prepare_nle_session
    from .sfx import generate_sfx_stem
    from .studio import generate_remotion_root_file, get_passed_candidates

    targets = set(clip_ids) if clip_ids else {
        c["id"] for c in plan.get("clips", [])
        if c.get("curation_status") == "passed" and c.get("human_decision") == "approved"
    }
    if not targets:
        raise ValueError("Nenhum corte aprovado (human_decision='approved') para produzir em lote.")

    for cid in sorted(targets):
        pdir = work(job_dir, "preview") / cid
        edl_file, cut_file = pdir / "edl.json", pdir / "cut.mp4"
        if not (pdir / "edit-data.json").is_file():
            prepare_nle_session(job_dir, cid, snap=False, preview=True)
        elif edl_file.is_file():
            # Corte vestido pelo painel: o vertical é montado direto da fonte (master por sourceIntervals) e o
            # tracking é o do dress (track-source.json). Não remonta cut.mp4 nem refaz tracking; só regenera
            # legendas/cues/edit-data quando o edl ou a apresentação mudam (hash).
            from .clip_editor import rebuild_derived
            edl_panel = read_json(edl_file)
            plan_now = read_json(plan_path)
            clip_now = next(c for c in plan_now["clips"] if c["id"] == cid)
            tr = job_dir / "transcript.json"
            sig = digest({"edl": edl_panel["ranges"], "pres": clip_now.get("presentation") or {},
                          "transcript": file_identity(tr) if tr.is_file() else None, "v": 3})  # v3: zoom intercalado no corte de imagem (J/L)
            stamp = pdir / "render-derived.json"
            if not (stamp.is_file() and read_json(stamp).get("sig") == sig):
                rebuild_derived(job_dir, plan_now, clip_now, edl_panel)
                write_json(stamp, {"sig": sig})
        try:
            generate_sfx_stem(job_dir, cid, clean_disabled=True)
        except Exception:
            pass
        clip_obj = next((c for c in plan["clips"] if c["id"] == cid), {})
        pres = clip_obj.get("presentation") or {}
        if pres.get("behindPerson") or any(
            q.get("behindPerson") for q in ((pres.get("editStyle") or {}).get("cues") or [])
        ):
            try:
                generate_matting_for_clip(job_dir, cid, workspace=ws, write_verify_strips=False)
            except Exception:
                pass

    generate_remotion_root_file(job_dir, get_passed_candidates(job_dir), remotion_dir=ws / "remotion")
    spec_path = job_dir / "spec-shortform.json"
    build_spec(plan_path, None, spec_path, list(sorted(targets)), shortform=True)
    # Atualiza vínculo de assinatura dos ativos caso o estilo/camada tenha mudado após aprovação na UI, preservando decisão se já aprovado
    before = [c for c in read_json(plan_path).get("clips", []) if c["id"] in targets]
    pre_decisions = {
        c["id"]: (c.get("human_decision"), c.get("human_approval_version"), c.get("human_editorial_approval"))
        for c in before
    }
    # O bind abaixo zera render_status; guarde antes quais já estavam prontos (vale para renders sem a chave nova).
    trusted = {c["id"]: c["render_path"] for c in before
               if c.get("render_status") == "passed" and c.get("human_decision") == "approved" and c.get("render_path")}
    run_batch(plan_path, spec_path, ws, execute=False, bind=True, repair=repair)
    # Restaura aprovação explícita apenas nos cortes já marcados como approved na UI/chat antes do bind
    bound_plan = read_json(plan_path)
    for c in bound_plan.get("clips", []):
        prev_dec, prev_ver, prev_ed = pre_decisions.get(c["id"], (None, None, None))
        if prev_dec == "approved" and prev_ver == c.get("version"):
            c["human_decision"] = "approved"
            c["human_approval_version"] = c["version"]
            if prev_ed:
                c["human_editorial_approval"] = prev_ed
            c["approval_snapshot_sha256"] = calculate_approval_snapshot(bound_plan, c)
    Gatekeeper().validator.validate(bound_plan)
    write_json(plan_path, bound_plan)
    return run_batch(plan_path, spec_path, ws, execute=True, bind=False, browser=browser, trusted=trusted)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build-spec", "inspect", "prepare", "approve", "render", "status", "produce-shortform"))
    parser.add_argument("--plan", required=False, type=Path)
    parser.add_argument("--job-dir", type=Path)
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--summary", action="store_true", help="Mostra andamento legível no comando status.")
    parser.add_argument("--browser-executable", type=Path)
    parser.add_argument("--clip", action="append", help="ID a aprovar; omita para aprovar todo o plano.")
    parser.add_argument("--framing-plan", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--repair", action="store_true", help="Revincula uma correção de exportação à prévia aprovada e invalida a decisão até nova aprovação.")
    args = parser.parse_args()
    try:
        plan_arg = args.plan or ((args.job_dir / "edit-plan.json") if args.job_dir else None)
        if args.command == "produce-shortform":
            if not plan_arg:
                parser.error("--plan ou --job-dir é obrigatório para produce-shortform")
            result = produce_shortform_batch(
                plan_arg, workspace=args.workspace, clip_ids=args.clip, browser=args.browser_executable, repair=True
            )
            print(json.dumps(result, ensure_ascii=False))
            return 1 if result.get("status") == "failed" else 0
        if not plan_arg:
            parser.error("--plan ou --job-dir é obrigatório")
        if args.command == "status":
            state_path = plan_arg.resolve().parent / "production-state.json"
            state = read_json(state_path) if state_path.exists() else {"clips": {}}
            if args.summary:
                rows = state["clips"]
                print(f"Concluídos: {sum(r.get('status') == 'passed' for r in rows.values())} | Em andamento: {sum(r.get('status') == 'rendering' for r in rows.values())} | Falhas: {sum(r.get('status') == 'failed' for r in rows.values())}")
                for clip_id, row in rows.items():
                    if row.get("status") in {"rendering", "failed"}:
                        print(f"{clip_id} · {row['status']} · {row.get('log', 'log não registrado')}")
                return 0
            result = {"clips": {k: {key: value for key, value in row.items() if key in {"status", "artifact", "error", "log"}}
                                for k, row in state["clips"].items()}}
        elif args.command == "build-spec":
            if not args.output:
                parser.error("--output é obrigatório para build-spec")
            result = build_spec(plan_arg, args.framing_plan, args.output, args.clip)
        elif args.command == "approve":
            result = approve_batch(plan_arg, args.clip)
        else:
            if not args.spec:
                parser.error("--spec é obrigatório para inspect/render")
            result = run_batch(plan_arg, args.spec, args.workspace, args.command == "render", args.command == "prepare", args.browser_executable, args.repair)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result.get("status") == "failed" else 0
    except Exception as error:
        print(json.dumps({"status": "failed", "error": getattr(error, "message", str(error))[:1800]}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
