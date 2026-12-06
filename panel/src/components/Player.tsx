import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { Player as RemotionPlayer, type PlayerRef } from "@remotion/player";
import { Pause, Play } from "lucide-react";
import { ShortformComposition } from "../../../remotion/shortform/ShortformComposition";
import type { PlayerProps } from "../api";
import { SAFE_AREA } from "../../../remotion/shortform/textStyle";
import { fmtTime } from "../api";
import { Button } from "./ui/button";
import { Kbd } from "./ui/kbd";
import { cn } from "../lib";

const FPS = 30;

export interface PlayerHandle {
  /** J: volta 5 s. */
  back: () => void;
  /** K / espaço: play/pause. */
  toggle: () => void;
  /** L: toca; se já tocando, acelera até 2x. */
  forward: () => void;
  seek: (sec: number) => void;
  frame: () => number;
  pause: () => void;
}

/** Guias de safe area e arraste vertical do hook ou da legenda (seção "Posição" aberta no inspector). */
export interface PositionGuide {
  kind: "hook" | "captions" | "phrase";
  /** Topo (hook) ou distância da base (legenda), em %. */
  y: number;
  heightPct: number;
  widthPct: number;
  align: "left" | "center" | "right";
  onY: (y: number, commit: boolean) => void;
}

function GuideOverlay({ guide }: { guide: PositionGuide }) {
  const box = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y0: number; v0: number } | null>(null);
  const { y, heightPct: h, align, kind } = guide;
  const w = Math.min(guide.widthPct, align === "center" ? 100 : 100 - 2 * SAFE_AREA.sidePct);
  const left = align === "center" ? (100 - w) / 2 : align === "left" ? SAFE_AREA.sidePct : 100 - SAFE_AREA.sidePct - w;
  const clamp = (v: number) =>
    kind === "hook"
      ? Math.max(SAFE_AREA.topPct, Math.min(100 - SAFE_AREA.bottomPct + 8 - h, v))
      : Math.max(SAFE_AREA.bottomPct - 8, Math.min(100 - SAFE_AREA.topPct - h, v));
  const line = "pointer-events-none absolute border-dashed border-muted/60";
  const pos = kind === "hook" ? { top: `${y}%` } : { bottom: `${y}%` };
  return (
    <div ref={box} className="absolute inset-0 z-10">
      <div className={cn(line, "inset-x-0 border-t")} style={{ top: `${SAFE_AREA.topPct}%` }} />
      <div className={cn(line, "inset-x-0 border-t")} style={{ bottom: `${SAFE_AREA.bottomPct}%` }} />
      <div className={cn(line, "inset-y-0 border-l")} style={{ left: `${SAFE_AREA.sidePct}%` }} />
      <div className={cn(line, "inset-y-0 border-l")} style={{ right: `${SAFE_AREA.sidePct}%` }} />
      <span className="pointer-events-none absolute right-2 text-[11px] text-muted" style={{ bottom: `calc(${SAFE_AREA.bottomPct}% + 4px)` }}>
        área segura
      </span>
      <div
        role="slider"
        aria-label={kind === "hook" ? "Posição vertical do hook" : kind === "phrase" ? "Altura da frase em destaque" : "Altura da legenda"}
        aria-valuenow={Math.round(y)}
        tabIndex={0}
        className="absolute cursor-ns-resize rounded-[4px] border border-accent/80 hover:bg-accent/10"
        style={{ ...pos, left: `${left}%`, width: `${w}%`, height: `${h}%` }}
        onPointerDown={(e) => {
          (e.target as HTMLElement).setPointerCapture(e.pointerId);
          drag.current = { y0: e.clientY, v0: y };
        }}
        onPointerMove={(e) => {
          if (!drag.current || !box.current) return;
          const dy = ((e.clientY - drag.current.y0) / box.current.clientHeight) * 100;
          const v = kind === "hook" ? drag.current.v0 + dy : drag.current.v0 - dy;
          guide.onY(Math.round(clamp(v) * 2) / 2, false);
        }}
        onPointerUp={() => {
          if (drag.current) guide.onY(y, true);
          drag.current = null;
        }}
        onKeyDown={(e) => {
          if (e.key === "ArrowUp" || e.key === "ArrowDown") {
            e.preventDefault();
            e.stopPropagation();
            const up = e.key === "ArrowUp" ? 1 : -1;
            guide.onY(clamp(y + (kind === "hook" ? -0.5 : 0.5) * up), true);
          }
        }}
      >
        <span className="absolute -top-5 left-0 rounded-[4px] bg-accent px-1 text-[11px] text-bg tabular-nums">
          {kind === "hook" ? "Hook" : kind === "phrase" ? "Frase" : "Legenda"} · {Math.round(y)}%
        </span>
      </div>
    </div>
  );
}

/**
 * Prévia real: a mesma ShortformComposition do render (legenda, hook, zoom, flash, tracking),
 * tocando os trechos do proxy sem os silêncios. Nada de MP4 intermediário.
 */
export const Player = forwardRef<
  PlayerHandle,
  {
    props: PlayerProps | null;
    loading: boolean;
    fallbackUrl?: string | null;
    guide?: PositionGuide | null;
    /** Âncora livre do zoom: clique na prévia devolve x/y em % do quadro 9:16. */
    pickPoint?: { x?: number; y?: number; onPick: (x: number, y: number) => void } | null;
    /** Mostra a capa (coverMode) no frame atual, com a guia da área 3:4. */
    cover?: boolean;
    /** Capa: arrastar move a imagem, rolar dá zoom (x/y em % do quadro). */
    coverPan?: { x: number; y: number; scale: number; onChange: (p: { imgX?: number | null; imgY?: number | null; imgScale?: number | null }, commit: boolean) => void } | null;
  }
>(
  ({ props, loading, fallbackUrl, guide, pickPoint, cover, coverPan }, ref) => {
  const panDrag = useRef<{ x0: number; y0: number; vx: number; vy: number } | null>(null);
  const player = useRef<PlayerRef>(null);
  const [frame, setFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [rate, setRate] = useState(1);
  const total = props?.durationInFrames ?? 0;

  useEffect(() => {
    const p = player.current;
    if (!p) return;
    const onFrame = (e: { detail: { frame: number } }) => setFrame(e.detail.frame);
    const onPlay = () => setPlaying(true);
    const onPause = () => setPlaying(false);
    p.addEventListener("frameupdate", onFrame);
    p.addEventListener("play", onPlay);
    p.addEventListener("pause", onPause);
    return () => {
      p.removeEventListener("frameupdate", onFrame);
      p.removeEventListener("play", onPlay);
      p.removeEventListener("pause", onPause);
    };
  }, [props !== null]);

  useImperativeHandle(ref, () => ({
    back: () => player.current?.seekTo(Math.max(0, (player.current?.getCurrentFrame() ?? 0) - 5 * FPS)),
    toggle: () => {
      setRate(1);
      player.current?.toggle();
    },
    forward: () => {
      const p = player.current;
      if (!p) return;
      if (!p.isPlaying()) {
        setRate(1);
        p.play();
      } else setRate((r) => Math.min(2, r + 0.5));
    },
    seek: (sec) => {
      player.current?.seekTo(Math.round(sec * FPS));
      setFrame(Math.round(sec * FPS));
    },
    frame: () => player.current?.getCurrentFrame() ?? 0,
    pause: () => player.current?.pause(),
  }));

  const pct = total ? (frame / total) * 100 : 0;

  return (
    <section className="flex min-h-0 min-w-0 flex-col items-center px-6 pt-4 pb-3">
      <div className="relative flex min-h-0 w-full flex-1 items-center justify-center">
        <div className="relative aspect-[9/16] h-full max-h-full max-w-full overflow-hidden rounded-[6px] border border-border bg-black">
          {props ? (
            <RemotionPlayer
              ref={player}
              component={ShortformComposition as never}
              inputProps={(cover ? { ...props, coverMode: true } : props) as never}
              durationInFrames={Math.max(1, total)}
              fps={FPS}
              compositionWidth={1080}
              compositionHeight={1920}
              playbackRate={rate}
              style={{ width: "100%", height: "100%" }}
              clickToPlay
              acknowledgeRemotionLicense
            />
          ) : null}
          {props && guide && !cover && <GuideOverlay guide={guide} />}
          {props && cover && (
            <div className="pointer-events-none absolute inset-x-0 z-10 border-y-2 border-dashed border-accent/80" style={{ top: "12.5%", bottom: "12.5%" }}>
              <span className="absolute right-2 top-1 text-[11px] text-accent">área 3:4 (grade do perfil)</span>
            </div>
          )}
          {props && cover && coverPan && (
            <div
              className="absolute inset-0 z-[5] cursor-move"
              title="Arraste para mover a imagem da capa; role para zoom"
              onPointerDown={(e) => {
                (e.target as HTMLElement).setPointerCapture(e.pointerId);
                panDrag.current = { x0: e.clientX, y0: e.clientY, vx: coverPan.x, vy: coverPan.y };
              }}
              onPointerMove={(e) => {
                const d = panDrag.current;
                if (!d) return;
                const r = (e.currentTarget as HTMLDivElement).getBoundingClientRect();
                const room = (Math.max(1, coverPan.scale) - 1) * 50;
                const clamp = (v: number) => Math.max(-room, Math.min(room, Math.round(v * 2) / 2));
                coverPan.onChange(
                  { imgX: clamp(d.vx + ((e.clientX - d.x0) / r.width) * 100) || null, imgY: clamp(d.vy + ((e.clientY - d.y0) / r.height) * 100) || null },
                  false,
                );
              }}
              onPointerUp={() => {
                if (panDrag.current) coverPan.onChange({}, true);
                panDrag.current = null;
              }}
              onWheel={(e) => {
                const next = Math.max(1, Math.min(3, Math.round(coverPan.scale * (1 - e.deltaY * 0.0012) * 100) / 100));
                coverPan.onChange({ imgScale: next <= 1.001 ? null : next }, true);
              }}
            />
          )}
          {props && pickPoint && (
            <div
              className="absolute inset-0 z-20 cursor-crosshair bg-bg/20"
              title="Clique para definir o ponto de ancoragem do zoom"
              onClick={(ev) => {
                const r = (ev.currentTarget as HTMLDivElement).getBoundingClientRect();
                const px = Math.round(((ev.clientX - r.left) / r.width) * 1000) / 10;
                const py = Math.round(((ev.clientY - r.top) / r.height) * 1000) / 10;
                pickPoint.onPick(Math.max(0, Math.min(100, px)), Math.max(0, Math.min(100, py)));
              }}
            >
              {pickPoint.x !== undefined && (
                <div
                  className="pointer-events-none absolute size-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-accent"
                  style={{ left: `${pickPoint.x}%`, top: `${pickPoint.y ?? 40}%` }}
                />
              )}
              <span className="pointer-events-none absolute inset-x-0 top-2 text-center text-[12px] text-fg">
                Clique no ponto que o zoom deve manter fixo
              </span>
            </div>
          )}
          {props ? null : !loading && fallbackUrl ? (
            // Corte ainda sem dress (sem proxy/edl): mostra a prévia antiga até o next preparar.
            <video src={fallbackUrl} className="size-full object-cover" controls playsInline preload="metadata" />
          ) : (
            <div className="flex size-full items-center justify-center p-6 text-center text-muted">
              {loading ? "Carregando a prévia…" : "Corte ainda não preparado. Rode o clipforge next."}
            </div>
          )}
        </div>
      </div>

      <div className="mt-3 flex w-full max-w-[520px] items-center gap-3">
        <Button
          variant="ghost"
          size="sm"
          className="w-7 px-0"
          aria-label={playing ? "Pausar" : "Tocar"}
          disabled={!props}
          onClick={() => player.current?.toggle()}
        >
          {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
        </Button>
        <input
          type="range"
          className="scrub flex-1"
          min={0}
          max={Math.max(1, total - 1)}
          step={1}
          value={frame}
          disabled={!props}
          style={{ ["--pct" as string]: `${pct}%` }}
          onChange={(e) => {
            const f = Number(e.target.value);
            player.current?.seekTo(f);
            setFrame(f);
          }}
          aria-label="Posição"
        />
        <span className="shrink-0 text-[12px] tabular-nums text-fg">
          {fmtTime(frame / FPS)} <span className="text-muted">/ {fmtTime(total / FPS)}</span>
        </span>
        {rate !== 1 && <span className="text-[12px] text-accent tabular-nums">{rate}x</span>}
        <span className="flex items-center gap-1 text-muted">
          <Kbd>J</Kbd>
          <Kbd>K</Kbd>
          <Kbd>L</Kbd>
        </span>
      </div>
      {!props && !loading && fallbackUrl && (
        <p className="mt-1 text-[12px] text-muted">Prévia antiga: este corte ainda não passou pelo dress.</p>
      )}
    </section>
  );
  },
);
Player.displayName = "Player";
