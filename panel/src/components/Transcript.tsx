import { Fragment, useEffect, useMemo, useState, type MouseEvent } from "react";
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
  | { kind: "spans"; spans: { start: number; end: number }[]; remove: boolean }
  | { kind: "emphasis"; words: { seg: number; wi: number }[]; on: boolean }
  | { kind: "silences"; enabled: boolean; min_pause_ms: number; min_keep_ms?: number }
  | { kind: "gap"; start: number; end: number; new_start: number; new_end: number }
  | { kind: "zoomseg"; start: number; end: number }
  | { kind: "zoomsegs"; spans: { start: number; end: number }[]; on: boolean }
  | { kind: "phrase"; spans: { start: number; end: number }[]; on: boolean }
  | { kind: "joins"; mode: "none" | "j" | "l"; ms: number }
  | { kind: "word"; seg: number; wi: number; text: string }
  | { kind: "hide"; words: { seg: number; wi: number }[]; hidden: boolean }
  /** Divisão manual de bloco (tempo de fonte): S na timeline; remove junta os blocos de novo. */
  | { kind: "split"; at: number; remove?: boolean };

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
  // Seleção: conjunto de índices de palavras (Shift estende do último clique; Ctrl/Cmd soma ou tira palavras soltas).
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [anchor, setAnchor] = useState<number | null>(null);
  // Correção manual da palavra: duplo clique (ou F2 / botão Corrigir) abre a palavra para edição no lugar.
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState("");
  const list = words?.words ?? [];

  useEffect(() => {
    setSel(new Set());
    setAnchor(null);
    setEditing(null);
  }, [words?.clip_id]);

  const startEdit = (i: number) => {
    if (busy || !list[i]) return;
    setEditing(i);
    setDraft(list[i].text);
  };
  const commitEdit = () => {
    if (editing === null) return;
    const w = list[editing];
    const text = draft.trim();
    setEditing(null);
    if (w && text && text !== w.text) onAction({ kind: "word", seg: w.seg, wi: w.wi, text });
  };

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

  const order = useMemo(() => [...sel].filter((i) => i < list.length).sort((a, b) => a - b), [sel, list.length]);
  const selected = useMemo(() => order.map((i) => list[i]), [order, list]);
  // Blocos contínuos da seleção (cada um vira um trecho de zoom ou de remoção).
  const runs = useMemo(() => {
    const out: Word[][] = [];
    order.forEach((i, k) => {
      if (k > 0 && i === order[k - 1] + 1) out[out.length - 1].push(list[i]);
      else out.push([list[i]]);
    });
    return out;
  }, [order, list]);

  const first = selected[0];
  const last = selected[selected.length - 1];
  const allCut = selected.length > 0 && selected.every((w) => w.state !== "in");
  const live = selected.filter((w) => w.state === "in");
  const allEmph = live.length > 0 && live.every((w) => w.emph);
  const inZoom = (w: Word) =>
    zoomSegments.some((z) => (w.start + w.end) / 2 >= z.sourceStart && (w.start + w.end) / 2 <= z.sourceEnd);
  const allZoom = live.length > 0 && live.every(inZoom);
  const allPhrase = live.length > 0 && live.every((w) => w.phrase);
  const allHidden = live.length > 0 && live.every((w) => w.hidden);
  const spans = runs.map((r) => ({ start: r[0].start, end: r[r.length - 1].end }));

  const clear = () => {
    setSel(new Set());
    setAnchor(null);
  };
  const actions = {
    start: () => first && onAction({ kind: "edges", start: first.start }),
    end: () => last && onAction({ kind: "edges", end: last.end }),
    emph: () => live.length && onAction({ kind: "emphasis", words: live.map((w) => ({ seg: w.seg, wi: w.wi })), on: !allEmph }),
    zoom: () => live.length && onAction({ kind: "zoomsegs", spans, on: !allZoom }),
    phrase: () => live.length && onAction({ kind: "phrase", spans, on: !allPhrase }),
    hide: () => live.length && onAction({ kind: "hide", words: live.map((w) => ({ seg: w.seg, wi: w.wi })), hidden: !allHidden }),
    toggle: () => first && onAction({ kind: "spans", spans, remove: !allCut }),
  };

  const pick = (i: number, w: Word, e: MouseEvent) => {
    const add = e.ctrlKey || e.metaKey;
    if (e.shiftKey && anchor !== null) {
      const [a, b] = anchor <= i ? [anchor, i] : [i, anchor];
      const next = new Set(add ? sel : []);
      for (let k = a; k <= b; k++) next.add(k);
      setSel(next);
      return;
    }
    if (add) {
      const next = new Set(sel);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      setSel(next);
      setAnchor(i);
      return;
    }
    setSel(new Set([i]));
    setAnchor(i);
    if (w.t !== null) onSeek(w.t);
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!sel.size || busy || e.ctrlKey || e.metaKey || e.altKey) return;
      if ((e.target as HTMLElement).closest("textarea, input")) return;
      const k = e.key.toLowerCase();
      const fn =
        k === "i" ? actions.start
        : k === "o" ? actions.end
        : k === "e" ? actions.emph
        : k === "z" ? actions.zoom
        : k === "f" ? actions.phrase
        : k === "h" ? actions.hide
        : k === "f2" && order.length === 1 ? () => startEdit(order[0])
        : k === "delete" || k === "backspace" ? actions.toggle
        : k === "escape" ? clear
        : null;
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
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex min-h-10 shrink-0 flex-wrap items-center gap-x-2 gap-y-1 border-b border-border px-4 py-1.5">
        {selected.length ? (
          <>
            <span className="mr-1 text-[12px] text-muted tabular-nums">
              {selected.length} palavra{selected.length > 1 ? "s" : ""}
              {runs.length > 1 ? ` em ${runs.length} trechos` : ` · ${fmtTime(first.start, false)}`}
            </span>
            <Button size="sm" disabled={busy || runs.length > 1} onClick={actions.start} title="Novo início do corte nesta palavra">
              Início aqui <Kbd>I</Kbd>
            </Button>
            <Button size="sm" disabled={busy || runs.length > 1} onClick={actions.end} title="Novo fim do corte nesta palavra">
              Fim aqui <Kbd>O</Kbd>
            </Button>
            <Button
              size="sm"
              disabled={busy || !live.length}
              onClick={actions.emph}
              title="Destaque na legenda em todas as palavras selecionadas"
            >
              {allEmph ? "Tirar ênfase" : "Ênfase"} <Kbd>E</Kbd>
            </Button>
            <Button
              size="sm"
              disabled={busy || !live.length}
              onClick={actions.zoom}
              title="Ênfase no vídeo (zoom) em cada trecho selecionado; o efeito se escolhe em Zoom no inspector"
            >
              {allZoom ? "Tirar zoom" : "Zoom"} <Kbd>Z</Kbd>
            </Button>
            <Button
              size="sm"
              disabled={busy || !live.length}
              onClick={actions.phrase}
              title="Frase em destaque: estas palavras saem da legenda e entram com o estilo de Frase (no painel à direita)"
            >
              {allPhrase ? "Tirar frase" : "Frase"} <Kbd>F</Kbd>
            </Button>
            <Button
              size="sm"
              disabled={busy || !live.length}
              onClick={actions.hide}
              title="Some da legenda sem cortar o vídeo (para palavra duplicada ou inventada pela transcrição). O tempo do resto não muda."
            >
              {allHidden ? "Mostrar" : "Ocultar"} <Kbd>H</Kbd>
            </Button>
            <Button
              size="sm"
              disabled={busy || selected.length !== 1}
              onClick={() => startEdit(order[0])}
              title="Corrigir o texto da palavra (legenda). Também com duplo clique na palavra."
            >
              Corrigir <Kbd>F2</Kbd>
            </Button>
            <Button size="sm" disabled={busy || selected.every((w) => w.state === "out")} onClick={actions.toggle}>
              {allCut ? "Restaurar" : "Remover"} <Kbd>Del</Kbd>
            </Button>
          </>
        ) : (
          <span className="text-[12px] text-muted">
            Clique numa palavra para tocar dali; Shift+clique seleciona um trecho; Ctrl+clique soma palavras soltas; duplo clique corrige o texto.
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
          <span>
            <span className="rounded-[3px] bg-fg/10 px-0.5 text-fg">abc</span> frase
          </span>
          <span>
            <span className="text-muted line-through decoration-dashed">abc</span> oculta
          </span>
        </span>
      </div>
      <div className={cn("min-h-0 flex-1 overflow-y-auto px-4 py-2 leading-7", busy && "opacity-60")}>
        {list.map((w, i) => {
          const isSel = sel.has(i);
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
              {editing === i ? (
                <input
                  autoFocus
                  value={draft}
                  maxLength={40}
                  onChange={(e) => setDraft(e.target.value)}
                  onFocus={(e) => e.currentTarget.select()}
                  onBlur={commitEdit}
                  onKeyDown={(e) => {
                    e.stopPropagation();
                    if (e.key === "Enter") commitEdit();
                    else if (e.key === "Escape") setEditing(null);
                  }}
                  style={{ width: `${Math.max(3, draft.length + 1)}ch` }}
                  className="rounded-[4px] border border-accent bg-bg px-[3px] text-[14px] text-fg outline-none"
                  aria-label="Corrigir palavra"
                />
              ) : (
              <button
                onClick={(e) => pick(i, w, e)}
                onDoubleClick={() => startEdit(i)}
                onMouseDown={(e) => e.shiftKey && e.preventDefault()}
                onMouseEnter={() => onHover({ start: w.start, end: w.end })}
                onMouseLeave={() => onHover(null)}
                className={cn(
                  "rounded-[4px] px-[3px] text-[14px]",
                  w.state === "in" && "text-fg hover:bg-surface-2",
                  manual && "bg-cut/10 text-cut line-through decoration-cut hover:bg-cut/20",
                  w.state === "cut" && !manual && "bg-silence/10 text-silence line-through decoration-silence/70 hover:bg-silence/20",
                  w.state === "out" && "text-muted/50 hover:text-muted",
                  w.emph && w.state === "in" && "font-semibold underline decoration-fg/60 underline-offset-4",
                  w.state === "in" && w.hidden && "text-muted line-through decoration-muted decoration-dashed",
                  w.fixed && !w.emph && "underline decoration-dotted decoration-accent/70 underline-offset-4",
                  w.state === "in" && w.phrase && "bg-fg/10",
                  w.state === "in" &&
                    inZoom(w) &&
                    "shadow-[inset_0_-2px_0_rgba(245,165,36,0.7)]",
                  playing && "bg-surface-2",
                  hovered && !isSel && "bg-accent/10",
                  isSel && "bg-accent/20 ring-1 ring-accent",
                )}
                title={`${fmtTime(w.start)}${w.fixed ? " · corrigida à mão" : ""}${w.hidden ? " · oculta na legenda (H mostra)" : ""} · duplo clique corrige o texto${manual ? " · removido à mão (Del restaura)" : w.state === "cut" ? " · caiu num silêncio removido (Del restaura)" : ""}`}
              >
                {w.text}
              </button>
              )}{" "}
            </Fragment>
          );
        })}
      </div>
    </div>
  );
}
