import { Fragment, useEffect, useMemo, useState } from "react";
import { Pause } from "lucide-react";
import type { Span } from "./Timeline";
import type { ClipWords, Gap, Word, ZoomSegment } from "../api";
import { fmtTime } from "../api";
import { cn } from "../lib";
import { Button } from "./ui/button";
import { Kbd } from "./ui/kbd";

export type TranscriptAction =
  | { kind: "edges"; start?: number; end?: number }
  | { kind: "span"; start: number; end: number; remove: boolean }
  | { kind: "emphasis"; seg: number; wi: number }
  | { kind: "silences"; enabled: boolean; min_pause_ms: number; min_keep_ms?: number }
  | { kind: "gap"; start: number; end: number; new_start: number; new_end: number }
  | { kind: "zoomseg"; start: number; end: number }
  | { kind: "joins"; mode: "none" | "j" | "l"; ms: number };

interface Props {
  words: ClipWords | null;
  currentSec: number;
  busy: boolean;
  onSeek: (outputSec: number) => void;
  onAction: (a: TranscriptAction) => void;
  hover: Span | null;
  onHover: (s: Span | null) => void;
  /** Trechos com ênfase (zoom): sublinhado âmbar nas palavras. */
  zoomSegments?: ZoomSegment[];
}

const fmtS = (s: number) => `${s.toFixed(1).replace(".", ",")} s`;

export function Transcript({ words, currentSec, busy, onSeek, onAction, hover, onHover, zoomSegments = [] }: Props) {
  const [sel, setSel] = useState<[number, number] | null>(null);
  const list = words?.words ?? [];

  useEffect(() => setSel(null), [words?.clip_id]);

  // Chip de silêncio removido antes da primeira palavra que vem depois dele.
  const chipsBefore = useMemo(() => {
    const m = new Map<number, Gap[]>();
    for (const g of words?.gaps ?? []) {
      if (g.kind !== "silence") continue;
      const idx = list.findIndex((w) => w.start >= g.start - 0.05);
      if (idx < 0) continue;
      m.set(idx, [...(m.get(idx) ?? []), g]);
    }
    return m;
  }, [words?.gaps, list]);

  const selected = useMemo(() => {
    if (!sel) return [] as Word[];
    const [a, b] = sel[0] <= sel[1] ? sel : [sel[1], sel[0]];
    return list.slice(a, b + 1);
  }, [sel, list]);

  const first = selected[0];
  const last = selected[selected.length - 1];
  const allCut = selected.length > 0 && selected.every((w) => w.state !== "in");

  const actions = {
    start: () => first && onAction({ kind: "edges", start: first.start }),
    end: () => last && onAction({ kind: "edges", end: last.end }),
    emph: () => first && selected.length === 1 && onAction({ kind: "emphasis", seg: first.seg, wi: first.wi }),
    toggle: () => first && onAction({ kind: "span", start: first.start, end: last.end, remove: !allCut }),
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!sel || busy || e.ctrlKey || e.metaKey || e.altKey) return;
      if ((e.target as HTMLElement).closest("textarea, input")) return;
      const k = e.key.toLowerCase();
      const fn = k === "i" ? actions.start : k === "o" ? actions.end : k === "e" ? actions.emph : k === "delete" || k === "backspace" ? actions.toggle : k === "escape" ? () => setSel(null) : null;
      if (fn) {
        e.preventDefault();
        e.stopImmediatePropagation();
        fn();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  });

  if (!words) {
    return <div className="flex h-full items-center justify-center text-muted">Carregando a transcrição…</div>;
  }

  return (
    <div className="flex min-h-0 flex-col">
      <div className="flex h-10 shrink-0 items-center gap-2 border-b border-border px-4">
        {selected.length ? (
          <>
            <span className="mr-1 text-[12px] text-muted tabular-nums">
              {selected.length} palavra{selected.length > 1 ? "s" : ""} · {fmtTime(first.start, false)}
            </span>
            <Button size="sm" disabled={busy} onClick={actions.start}>
              Início aqui <Kbd>I</Kbd>
            </Button>
            <Button size="sm" disabled={busy} onClick={actions.end}>
              Fim aqui <Kbd>O</Kbd>
            </Button>
            <Button size="sm" disabled={busy || selected.length !== 1 || first.state !== "in"} onClick={actions.emph}>
              {first.emph && selected.length === 1 ? "Tirar ênfase" : "Ênfase"} <Kbd>E</Kbd>
            </Button>
            <Button size="sm" disabled={busy || selected.every((w) => w.state === "out")} onClick={actions.toggle}>
              {allCut ? "Restaurar" : "Remover"} <Kbd>Del</Kbd>
            </Button>
          </>
        ) : (
          <span className="text-[12px] text-muted">
            Clique numa palavra para tocar dali; Shift+clique seleciona um trecho.
          </span>
        )}
        <span className="ml-auto flex items-center gap-3 text-[11px] text-muted">
          <span>
            <span className="text-silence">⏸</span> silêncio removido
          </span>
          <span>
            <span className="text-cut line-through">abc</span> removido à mão
          </span>
          <span>
            <span className="font-semibold text-fg underline decoration-fg/60 underline-offset-2">abc</span> ênfase
          </span>
        </span>
      </div>
      <div className={cn("min-h-0 flex-1 overflow-y-auto px-4 py-2 leading-7", busy && "opacity-60")}>
        {list.map((w, i) => {
          const isSel = sel && i >= Math.min(...sel) && i <= Math.max(...sel);
          const playing = w.t !== null && currentSec >= w.t && currentSec < w.t + (w.end - w.start);
          const hovered = hover && w.end > hover.start + 0.01 && w.start < hover.end - 0.01;
          const manual = w.state === "cut" && w.cut === "manual";
          return (
            <Fragment key={`${w.seg}-${w.wi}`}>
              {chipsBefore.get(i)?.map((g) => (
                <button
                  key={`gap-${g.start}`}
                  disabled={busy}
                  onClick={() => onAction({ kind: "span", start: g.start, end: g.end, remove: false })}
                  onMouseEnter={() => onHover({ start: g.start, end: g.end })}
                  onMouseLeave={() => onHover(null)}
                  title={`Silêncio removido · ${fmtS(g.dur)} · clique para restaurar`}
                  className={cn(
                    "mx-0.5 inline-flex h-5 translate-y-[-1px] items-center gap-0.5 rounded-[4px] border border-silence/50 bg-silence/10 px-1 align-middle text-[11px] leading-none text-silence tabular-nums hover:bg-silence/20",
                    hover && Math.abs(hover.start - g.start) < 0.01 && "ring-1 ring-accent",
                  )}
                >
                  <Pause className="size-2.5" strokeWidth={3} />
                  {fmtS(g.dur)}
                </button>
              ))}
              <button
                onClick={(e) => {
                  if (e.shiftKey && sel) setSel([sel[0], i]);
                  else {
                    setSel([i, i]);
                    if (w.t !== null) onSeek(w.t);
                  }
                }}
                onMouseEnter={() => onHover({ start: w.start, end: w.end })}
                onMouseLeave={() => onHover(null)}
                className={cn(
                  "rounded-[4px] px-[3px] text-[14px]",
                  w.state === "in" && "text-fg hover:bg-surface-2",
                  manual && "bg-cut/10 text-cut line-through decoration-cut hover:bg-cut/20",
                  w.state === "cut" && !manual && "bg-silence/10 text-silence line-through decoration-silence/70 hover:bg-silence/20",
                  w.state === "out" && "text-muted/50 hover:text-muted",
                  w.emph && w.state === "in" && "font-semibold underline decoration-fg/60 underline-offset-4",
                  w.state === "in" &&
                    zoomSegments.some((z) => (w.start + w.end) / 2 >= z.sourceStart && (w.start + w.end) / 2 <= z.sourceEnd) &&
                    "shadow-[inset_0_-2px_0_rgba(245,165,36,0.7)]",
                  playing && "bg-surface-2",
                  hovered && !isSel && "bg-accent/10",
                  isSel && "bg-accent/20 ring-1 ring-accent",
                )}
                title={`${fmtTime(w.start)}${manual ? " · removido à mão (Del restaura)" : w.state === "cut" ? " · caiu num silêncio removido (Del restaura)" : ""}`}
              >
                {w.text}
              </button>{" "}
            </Fragment>
          );
        })}
      </div>
    </div>
  );
}
