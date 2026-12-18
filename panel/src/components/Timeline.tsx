import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type PointerEvent as RPointerEvent } from "react";
import type { Boundary, BoundaryChoice, ClipWords, Gap, JoinItem, Joins, Wave, ZoomSegment } from "../api";
import { BoundaryPicker, boundaryTitle, EFFECT_NAME } from "./BoundaryPicker";
import { fmtTime } from "../api";
import { ZoomIn, ZoomOut } from "lucide-react";
import { cn } from "../lib";
import type { TranscriptAction } from "./Transcript";

export interface Span {
  start: number;
  end: number;
}

interface Props {
  words: ClipWords;
  wave: Wave | null;
  busy: boolean;
  /** Frame atual do player (tempo do resultado). */
  getFrame: () => number;
  onSeek: (outputSec: number) => void;
  onAction: (a: TranscriptAction) => void;
  hover: Span | null;
  onHover: (s: Span | null) => void;
  zoomSegments: ZoomSegment[];
  joins: Joins;
  /** Trilha sonora ligada no corte: a faixa aparece embaixo da waveform do vídeo e desliza (offset). */
  soundtrack?: { name: string; offset: number; duration: number; wave: (Wave & { duration?: number }) | null } | null;
  onSoundtrackOffset?: (offset: number) => void;
  /** Transição escolhida numa emenda clicada (at = s do corte). */
  onBoundary?: (at: number, choice: BoundaryChoice) => void;
}

const FPS = 30;
const fmtS = (s: number) => `${s.toFixed(1).replace(".", ",")} s`;
/** 350 ms · 1,25 s */
const fmtMs = (ms: number) => (ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms % 100 ? 2 : 1).replace(".", ",")} s`);
const JOIN_MAX = 2000;
const JOIN_MODES: { id: Joins["mode"]; label: string; title: string }[] = [
  { id: "none", label: "Seca", title: "Emenda seca: imagem e som trocam juntos." },
  {
    id: "j",
    label: "J",
    title: "J-cut: a próxima fala começa a soar enquanto a imagem de quem falava antes continua mais um pouco. Deixa a conversa fluida e mostra a reação.",
  },
  {
    id: "l",
    label: "L",
    title: "L-cut: a imagem troca antes e o fim da fala anterior continua por cima da próxima imagem. Bom para antecipar quem vai responder.",
  },
];
const JOIN_WHY: Record<string, string> = {
  fala: "fala no trecho cortado: mais que isso mostraria a boca mexendo sem som",
  curto: "trecho cortado curto (uma pausa): passar dele mostraria a imagem do outro bloco fora de sincronia",
  bloco: "bloco curto: ele ficaria com menos de 0,3 s de imagem",
  antigo: "regra antiga (25% do trecho): mexa em qualquer ajuste do corte para recalcular pela fala",
};

/** Tempo da fonte → tempo do resultado (null se cai numa lacuna). */
function srcToOut(ranges: Span[], t: number): number | null {
  let cur = 0;
  for (const r of ranges) {
    if (t >= r.start && t <= r.end) return cur + t - r.start;
    cur += r.end - r.start;
  }
  return null;
}

/** Tempo do resultado → tempo da fonte. */
function outToSrc(ranges: Span[], t: number): number {
  let cur = 0;
  for (const r of ranges) {
    const d = r.end - r.start;
    if (t <= cur + d) return r.start + Math.max(0, t - cur);
    cur += d;
  }
  return ranges.length ? ranges[ranges.length - 1].end : 0;
}

/**
 * Linha do tempo do corte: trechos mantidos com a waveform, silêncios removidos e cortes à mão como lacunas
 * hachuradas, bordas arrastáveis e playhead sincronizado com o player. "Resultado" colapsa as lacunas.
 */
export function Timeline({ words, wave, busy, getFrame, onSeek, onAction, hover, onHover, zoomSegments, joins, soundtrack, onSoundtrackOffset, onBoundary }: Props) {
  const [mode, setMode] = useState<"fonte" | "resultado">("fonte");
  const [zoom, setZoom] = useState(1);
  const [pause, setPause] = useState(words.silences.min_pause_ms);
  const [drag, setDrag] = useState<{ edge: "start" | "end"; t: number } | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [gapDrag, setGapDrag] = useState<{ g: Gap; edge: "start" | "end"; t: number } | null>(null);
  const [jms, setJms] = useState(joins.ms);
  const [jumpIdx, setJumpIdx] = useState(0);
  useEffect(() => setJms(joins.ms), [joins.ms, words.clip_id]);
  useEffect(() => setZoom(1), [words.clip_id]);
  const scroller = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const [scrollX, setScrollX] = useState(0);
  const canvas = useRef<HTMLCanvasElement>(null);
  const playhead = useRef<HTMLDivElement>(null);
  const stCanvas = useRef<HTMLCanvasElement>(null);
  const stPlayhead = useRef<HTMLDivElement>(null);
  // Arrasto da trilha: offset ao vivo enquanto o mouse se move; grava ao soltar.
  const [stDrag, setStDrag] = useState<{ x0: number; off0: number; off: number } | null>(null);
  const stOffset = stDrag ? stDrag.off : soundtrack?.offset ?? 0;
  const [viewW, setViewW] = useState(800);

  useEffect(() => setPause(words.silences.min_pause_ms), [words.silences.min_pause_ms, words.clip_id]);
  const [keep, setKeep] = useState(words.silences.min_keep_ms ?? 0);
  useEffect(() => setKeep(words.silences.min_keep_ms ?? 0), [words.silences.min_keep_ms, words.clip_id]);
  const sil = (patch: { enabled?: boolean; min_pause_ms?: number; min_keep_ms?: number }) =>
    onAction({ kind: "silences", enabled: patch.enabled ?? true, min_pause_ms: patch.min_pause_ms ?? pause, min_keep_ms: patch.min_keep_ms ?? keep });
  useEffect(() => setSelected(null), [words]);

  const ranges = words.ranges;
  const [w0, w1] = words.window;
  const s = ranges[0]?.start ?? w0;
  const e = ranges[ranges.length - 1]?.end ?? w1;
  const total = words.total;
  const domain = mode === "fonte" ? w1 - w0 : total;
  const basePps = Math.max(200, viewW - 2) / Math.max(1, domain);
  // Teto: ~400 px por segundo (palavra por palavra). Acima disso só pesa e não mostra nada novo.
  const maxZoom = Math.max(1, Math.min(64, 400 / basePps));
  const zoomC = Math.min(maxZoom, Math.max(1, zoom));
  const pps = basePps * zoomC;
  const width = Math.max(viewW - 2, domain * pps);
  const silences = words.gaps.filter((g) => g.kind === "silence");
  // Divisões manuais: dois blocos colados (um termina onde o outro começa), em tempo de fonte.
  const splitPoints = useMemo(
    () => ranges.slice(1).flatMap((r, i) => (Math.abs(r.start - ranges[i].end) < 0.002 ? [ranges[i].end] : [])),
    [ranges],
  );
  const manual = words.gaps.filter((g) => g.kind === "manual");
  // J/L-cut: o que foi aplicado em cada emenda (menor que o pedido quando havia fala no trecho cortado).
  const joinSum = words.joins && words.joins.mode !== "none" ? words.joins : null;
  const limited = joinSum ? joinSum.items.filter((it) => it.why) : [];
  // Selo com texto só quando cabe (~64 px entre emendas limitadas); senão, um traço âmbar com a mesma dica.
  const labelFits = (i: number) =>
    (i === 0 || (limited[i].at - limited[i - 1].at) * pps > 64) && (i === limited.length - 1 || (limited[i + 1].at - limited[i].at) * pps > 64);
  const joinX = (it: JoinItem) => {
    if (mode === "resultado") return it.at * pps;
    if (!it.contiguous) {
      const g = words.gaps.find((g) => Math.abs(g.end - it.source) < 0.05);
      if (g) return x((g.start + g.end) / 2);
    }
    return x(it.source);
  };
  const joinTip = joinSum
    ? joinSum.total === 0
      ? "Sem emendas neste corte."
      : `${joinSum.mode === "j" ? "J" : "L"}-cut de ${fmtMs(joinSum.ms)} pedido. O J/L só usa a parte do trecho cortado sem fala, para a boca nunca mexer sem som.` +
        (limited.length
          ? `\n\nMais curtas:\n${limited
              .slice(0, 8)
              .map((it) => `• ${fmtTime(it.at)}: ${fmtMs(it.ms)} (${JOIN_WHY[it.why ?? ""] ?? ""})`)
              .join("\n")}${limited.length > 8 ? `\n… e mais ${limited.length - 8}` : ""}\n\nClique para ir até a próxima.`
          : "\n\nTodas com o tempo inteiro.")
    : "";
  // Emendas clicáveis (transição por ponto, estilo NLE). O seletor segue o ponto aberto pelo tempo do corte.
  const bounds = words.boundaries ?? [];
  const [openB, setOpenB] = useState<{ at: number; x: number; y: number } | null>(null);
  useEffect(() => setOpenB(null), [words.clip_id, mode]);
  const openBound = openB ? bounds.find((b) => Math.abs(b.at - openB.at) < 0.2) ?? null : null;
  const boundX = (b: Boundary) => {
    if (mode === "resultado") return b.at * pps;
    if (b.kinds.includes("cut")) {
      const g = words.gaps.find((g) => Math.abs(g.end - b.source) < 0.05);
      if (g) return x((g.start + g.end) / 2);
    }
    return x(b.source);
  };
  const removed = words.gaps.reduce((a, g) => a + g.dur, 0);

  const x = useCallback(
    (t: number) => (mode === "fonte" ? (t - w0) * pps : (srcToOut(ranges, t) ?? 0) * pps),
    [mode, w0, pps, ranges],
  );

  const outOf = (t: number) => {
    let cur = 0;
    for (const r of ranges) {
      if (t < r.start) return cur;
      if (t <= r.end) return cur + t - r.start;
      cur += r.end - r.start;
    }
    return cur;
  };

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setViewW(el.clientWidth));
    ro.observe(el);
    setViewW(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  // Waveform: em "fonte" toda a janela (mantido claro, removido/fora escuro); em "resultado" só o que fica.
  // O canvas cobre só a parte visível (posicionado no scroll): com zoom alto a faixa passa de dezenas de milhares
  // de pixels e um canvas desse tamanho travava a interface.
  useEffect(() => {
    const c = canvas.current;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    const h = c.clientHeight;
    const vw = Math.max(1, Math.min(viewW, width - scrollX));
    c.width = Math.ceil(vw * dpr);
    c.height = Math.ceil(h * dpr);
    const ctx = c.getContext("2d")!;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, vw, h);
    ctx.translate(-scrollX, 0);
    for (const r of ranges) {
      ctx.fillStyle = "rgba(237,237,239,0.06)";
      ctx.fillRect(x(r.start), 0, Math.max(1, x(r.end) - x(r.start)), h);
    }
    if (!wave || !wave.max.length) return;
    let peak = 0.01;
    for (const v of wave.max) if (v > peak) peak = v;
    const keep = (t: number) => ranges.some((r) => t >= r.start && t <= r.end);
    const step = 2;
    for (let px = Math.floor(scrollX / step) * step; px < scrollX + vw; px += step) {
      const t = mode === "fonte" ? w0 + px / pps : outToSrc(ranges, px / pps);
      const i = Math.floor((t - wave.start) * wave.peaksPerSec);
      const v = i >= 0 && i < wave.max.length ? wave.max[i] / peak : 0;
      const bar = Math.max(1, v * (h - 8));
      ctx.fillStyle = keep(t) ? "rgba(237,237,239,0.62)" : "#2A2A30";
      ctx.fillRect(px, (h - bar) / 2, step - 0.5, bar);
    }
  }, [wave, ranges, width, pps, mode, w0, x, scrollX, viewW]);

  // Faixa da trilha: cada pixel é um instante do corte (resultado); a trilha toca de offset + esse instante (e repete
  // se acabar). Em "fonte", lacunas e fora das bordas ficam vazias, alinhadas com a waveform de cima.
  const stDur = soundtrack?.duration || soundtrack?.wave?.duration || 0;
  useEffect(() => {
    const c = stCanvas.current;
    const w = soundtrack?.wave;
    if (!c) return;
    const dpr = window.devicePixelRatio || 1;
    const h = c.clientHeight;
    const vw = Math.max(1, Math.min(viewW, width - scrollX));
    c.width = Math.ceil(vw * dpr);
    c.height = Math.ceil(h * dpr);
    const ctx = c.getContext("2d")!;
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, vw, h);
    ctx.translate(-scrollX, 0);
    if (!w || !w.max.length) return;
    let peak = 0.01;
    for (const v of w.max) if (v > peak) peak = v;
    const step = 2;
    for (let px = Math.floor(scrollX / step) * step; px < scrollX + vw; px += step) {
      const o = mode === "fonte" ? srcToOut(ranges, w0 + px / pps) : px / pps;
      if (o === null || o > total) continue;
      let tt = stOffset + o;
      if (stDur > 0 && tt >= stDur) tt = stOffset + ((tt - stOffset) % Math.max(0.5, stDur - stOffset));
      const i = Math.floor(tt * w.peaksPerSec);
      const v = i >= 0 && i < w.max.length ? w.max[i] / peak : 0;
      const bar = Math.max(1, v * (h - 6));
      ctx.fillStyle = stDrag ? "rgba(245,165,36,0.85)" : "rgba(245,165,36,0.6)";
      ctx.fillRect(px, (h - bar) / 2, step - 0.5, bar);
    }
  }, [soundtrack?.wave, stOffset, stDur, stDrag, ranges, width, pps, mode, w0, scrollX, viewW, total]);

  const stMove = (ev: RPointerEvent) => {
    if (!stDrag) return;
    const hi = stDur > 0 ? Math.max(0, stDur - 1) : 36000;
    const off = Math.min(hi, Math.max(0, stDrag.off0 - (ev.clientX - stDrag.x0) / pps));
    setStDrag({ ...stDrag, off });
  };
  const stUp = () => {
    if (!stDrag) return;
    const off = Math.round(stDrag.off * 10) / 10;
    setStDrag(null);
    if (Math.abs(off - (soundtrack?.offset ?? 0)) >= 0.05) onSoundtrackOffset?.(off);
  };

  // Playhead: lê o frame do player a cada quadro; rola a faixa junto quando o tempo anda.
  useEffect(() => {
    let raf = 0;
    let last = -1;
    const tick = () => {
      const f = getFrame();
      const outSec = f / FPS;
      const px = mode === "fonte" ? x(outToSrc(ranges, outSec)) : outSec * pps;
      if (playhead.current) playhead.current.style.transform = `translateX(${px}px)`;
      if (stPlayhead.current) stPlayhead.current.style.transform = `translateX(${px - (scroller.current?.scrollLeft ?? 0)}px)`;
      const el = scroller.current;
      if (el && f !== last && last !== -1 && (px < el.scrollLeft + 24 || px > el.scrollLeft + el.clientWidth - 24)) {
        el.scrollLeft = Math.max(0, px - el.clientWidth * 0.3);
      }
      last = f;
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [getFrame, mode, x, pps, ranges]);

  // Zoom ancorado: guarda o ponto (fração da faixa) que deve ficar sob o mouse/centro e reposiciona o scroll
  // depois que a largura nova for aplicada.
  const anchorRef = useRef<{ frac: number; mx: number } | null>(null);
  const zoomTo = useCallback(
    (nz: number, mx?: number) => {
      const el = scroller.current;
      if (!el) return;
      const at = mx ?? el.clientWidth / 2;
      anchorRef.current = { frac: (el.scrollLeft + at) / Math.max(1, width), mx: at };
      setZoom(Math.min(maxZoom, Math.max(1, nz)));
    },
    [width, maxZoom],
  );
  useLayoutEffect(() => {
    const el = scroller.current;
    const a = anchorRef.current;
    if (!el || !a) return;
    anchorRef.current = null;
    el.scrollLeft = Math.max(0, a.frac * width - a.mx);
    setScrollX(el.scrollLeft);
  }, [width]);

  // Ctrl+rolagem em qualquer ponto da linha do tempo: zoom proporcional ao giro (mouse ou trackpad), aplicado no
  // máximo uma vez por quadro. Sem isso o navegador também dava zoom na página inteira.
  const zoomRef = useRef({ zoom: zoomC, zoomTo });
  zoomRef.current = { zoom: zoomC, zoomTo };
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    let pending = 1;
    let mx: number | undefined;
    let raf = 0;
    const onWheel = (ev: WheelEvent) => {
      if (!ev.ctrlKey && !ev.metaKey) return;
      ev.preventDefault();
      const dy = ev.deltaMode === 1 ? ev.deltaY * 33 : ev.deltaMode === 2 ? ev.deltaY * 400 : ev.deltaY;
      pending *= Math.exp(-Math.max(-300, Math.min(300, dy)) * 0.0015);
      const sc = scroller.current;
      if (sc) {
        const r = sc.getBoundingClientRect();
        mx = Math.max(0, Math.min(sc.clientWidth, ev.clientX - r.left));
      }
      if (!raf)
        raf = requestAnimationFrame(() => {
          raf = 0;
          const { zoom: z, zoomTo: go } = zoomRef.current;
          go(z * pending, mx);
          pending = 1;
        });
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      el.removeEventListener("wheel", onWheel);
      cancelAnimationFrame(raf);
    };
  }, []);

  // Slider da lupa: escala logarítmica (cada passo aumenta o mesmo tanto).
  const toSlider = (z: number) => (maxZoom <= 1 ? 0 : Math.round((Math.log(z) / Math.log(maxZoom)) * 100));
  const fromSlider = (v: number) => Math.exp((v / 100) * Math.log(maxZoom));

  // S: divide o bloco no cursor (sem tirar nada). Funciona em qualquer modo, com ou sem bloco selecionado.
  const SPLIT_MIN = 0.2;
  const cursorSrc = () => outToSrc(ranges, getFrame() / FPS);
  const canSplitAt = (t: number) => ranges.some((r) => t >= r.start + SPLIT_MIN && t <= r.end - SPLIT_MIN);
  const [splitHint, setSplitHint] = useState<string | null>(null);
  const doSplit = useCallback(() => {
    if (busy) return;
    const t = cursorSrc();
    if (!canSplitAt(t)) {
      setSplitHint("Leve o cursor para dentro de um bloco (a 0,2 s das pontas) e aperte S.");
      window.setTimeout(() => setSplitHint(null), 2600);
      return;
    }
    onAction({ kind: "split", at: Math.round(t * 1000) / 1000 });
  }, [busy, ranges, getFrame, onAction]);
  useEffect(() => {
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.target as HTMLElement).closest("textarea, input:not([type=range]):not([type=checkbox]), select, [contenteditable=true]")) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey || ev.key.toLowerCase() !== "s") return;
      ev.preventDefault();
      doSplit();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [doSplit]);

  // Del remove o trecho mantido selecionado.
  useEffect(() => {
    if (selected === null) return;
    const onKey = (ev: KeyboardEvent) => {
      if ((ev.target as HTMLElement).closest("textarea, input")) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      if (ev.key === "Delete" || ev.key === "Backspace") {
        ev.preventDefault();
        ev.stopImmediatePropagation();
        const r = ranges[selected];
        if (r && ranges.length > 1) onAction({ kind: "span", start: r.start, end: r.end, remove: true });
      } else if (ev.key.toLowerCase() === "z") {
        ev.preventDefault();
        ev.stopImmediatePropagation();
        const r = ranges[selected];
        if (r && !busy) onAction({ kind: "zoomseg", start: r.start, end: r.end });
      } else if (ev.key === "Escape") setSelected(null);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [selected, ranges, onAction, busy]);

  // Bordas: arrastar em "fonte", com snap no início/fim da palavra mais próxima.
  const snap = (edge: "start" | "end", t: number) => {
    let best = t;
    let bestD = 0.35;
    for (const w of words.words) {
      const c = edge === "start" ? w.start : w.end;
      const d = Math.abs(c - t);
      if (d < bestD) {
        bestD = d;
        best = c;
      }
    }
    return best;
  };
  const startDrag = (edge: "start" | "end") => (ev: React.PointerEvent) => {
    if (busy || mode !== "fonte") return;
    ev.stopPropagation();
    (ev.target as HTMLElement).setPointerCapture(ev.pointerId);
    setDrag({ edge, t: edge === "start" ? s : e });
  };
  const moveDrag = (ev: React.PointerEvent) => {
    if (!drag || !scroller.current) return;
    const rect = scroller.current.getBoundingClientRect();
    const t = w0 + (ev.clientX - rect.left + scroller.current.scrollLeft) / pps;
    const lim = drag.edge === "start" ? Math.min(t, e - 1) : Math.max(t, s + 1);
    setDrag({ ...drag, t: snap(drag.edge, Math.max(w0, Math.min(w1, lim))) });
  };
  const endDrag = () => {
    if (!drag) return;
    const moved = Math.abs(drag.t - (drag.edge === "start" ? s : e)) > 0.02;
    if (moved) onAction({ kind: "edges", [drag.edge]: drag.t } as TranscriptAction);
    setDrag(null);
  };

  // Bordas das lacunas: arrastar estende/encolhe o trecho removido. Snap na palavra (fim/início) ou, sem palavra
  // perto, no ponto mais baixo da energia; Shift desliga o snap.
  const snapGap = (edge: "start" | "end", t: number, free: boolean) => {
    if (free) return t;
    let best: number | null = null;
    let bestD = 0.08;
    for (const w of words.words) {
      const c = edge === "start" ? w.end : w.start;
      const d = Math.abs(c - t);
      if (d < bestD) {
        bestD = d;
        best = c;
      }
    }
    if (best !== null) return best;
    if (wave && wave.max.length) {
      const i0 = Math.floor((t - 0.05 - wave.start) * wave.peaksPerSec);
      const i1 = Math.ceil((t + 0.05 - wave.start) * wave.peaksPerSec);
      let bi = -1;
      for (let i = Math.max(0, i0); i <= Math.min(wave.max.length - 1, i1); i++) if (bi < 0 || wave.max[i] < wave.max[bi]) bi = i;
      if (bi >= 0) return wave.start + (bi + 0.5) / wave.peaksPerSec;
    }
    return t;
  };
  const startGapDrag = (g: Gap, edge: "start" | "end") => (ev: React.PointerEvent) => {
    if (busy || mode !== "fonte") return;
    ev.stopPropagation();
    ev.preventDefault();
    (ev.target as HTMLElement).setPointerCapture(ev.pointerId);
    setGapDrag({ g, edge, t: edge === "start" ? g.start : g.end });
  };
  const moveGapDrag = (ev: React.PointerEvent) => {
    if (!gapDrag || !scroller.current) return false;
    const rect = scroller.current.getBoundingClientRect();
    const raw = w0 + (ev.clientX - rect.left + scroller.current.scrollLeft) / pps;
    const { g, edge } = gapDrag;
    // Não atravessa a lacuna vizinha nem fecha a própria.
    const prev = words.gaps.filter((o) => o.end <= g.start).pop();
    const next = words.gaps.find((o) => o.start >= g.end);
    const lo = edge === "start" ? (prev ? prev.end + 0.12 : s + 0.12) : g.start + 0.05;
    const hi = edge === "start" ? g.end - 0.05 : next ? next.start - 0.12 : e - 0.12;
    setGapDrag({ ...gapDrag, t: Math.max(lo, Math.min(hi, snapGap(edge, raw, ev.shiftKey))) });
    return true;
  };
  const endGapDrag = () => {
    if (!gapDrag) return false;
    const { g, edge, t } = gapDrag;
    setGapDrag(null);
    if (Math.abs(t - (edge === "start" ? g.start : g.end)) > 0.015) {
      onAction({
        kind: "gap",
        start: g.start,
        end: g.end,
        new_start: edge === "start" ? t : g.start,
        new_end: edge === "end" ? t : g.end,
      });
    }
    return true;
  };

  const gapTitle = (g: Gap) =>
    `${g.kind === "silence" ? "Silêncio removido" : "Removido à mão"} · ${fmtS(g.dur)} · clique para restaurar`;
  const restore = (g: Gap) => !busy && onAction({ kind: "span", start: g.start, end: g.end, remove: false });

  const ds = drag?.edge === "start" ? drag.t : s;
  const de = drag?.edge === "end" ? drag.t : e;

  return (
    <div ref={root} className="flex min-w-0 flex-col border-t border-border bg-surface">
      <div className="flex min-h-8 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 px-4 py-1 text-[12px]">
        <div className="flex h-6 overflow-hidden rounded-[6px] border border-border">
          {(["fonte", "resultado"] as const).map((m, i) => (
            <button
              key={m}
              onClick={() => setMode(m)}
              className={cn("px-2", i > 0 && "border-l border-border", mode === m ? "bg-surface-2 text-fg" : "text-muted hover:text-fg")}
            >
              {m === "fonte" ? "Fonte" : "Resultado"}
            </button>
          ))}
        </div>
        <span className="truncate whitespace-nowrap text-fg tabular-nums" title="Silêncios removidos · tempo cortado · duração final">
          <span className="text-silence">■</span> {silences.length} silêncio{silences.length === 1 ? "" : "s"}
          {manual.length > 0 && (
            <>
              {" "}
              · <span className="text-cut">■</span> {manual.length} à mão
            </>
          )}
          {(words.silences.ignored ?? 0) > 0 && (
            <span className="text-muted" title="Pausas que o filtro de duração não cortou (remoção curta demais ou trecho entre cortes abaixo do mínimo)">
              {" "}
              · {words.silences.ignored} ignorada{words.silences.ignored === 1 ? "" : "s"}
            </span>
          )}
          <span className="text-muted"> · −{fmtS(removed)} · </span>
          {fmtS(total)} finais
        </span>
        {selected !== null && ranges[selected] && (
          <div className="flex shrink-0 items-center gap-1.5 whitespace-nowrap">
            <span className="text-muted">Trecho:</span>
            {(() => {
              const r = ranges[selected];
              const on = zoomSegments.some((z) => (r.start + r.end) / 2 >= z.sourceStart && (r.start + r.end) / 2 <= z.sourceEnd);
              return (
                <button
                  disabled={busy}
                  onClick={() => onAction({ kind: "zoomseg", start: r.start, end: r.end })}
                  className={cn(
                    "h-6 rounded-[6px] border px-2 disabled:opacity-50",
                    on ? "border-accent bg-surface-2 text-fg" : "border-border text-muted hover:text-fg",
                  )}
                  title="Punch-in neste trecho, com a âncora do zoom (tecla Z)"
                >
                  {on ? "✓ Ênfase" : "Ênfase"} <span className="text-[10px] text-muted">Z</span>
                </button>
              );
            })()}
            <button
              disabled={busy || ranges.length < 2}
              onClick={() => {
                const r = ranges[selected];
                onAction({ kind: "span", start: r.start, end: r.end, remove: true });
              }}
              className="h-6 rounded-[6px] border border-border px-2 text-muted hover:text-fg disabled:opacity-50"
              title="Remover este trecho (Del)"
            >
              Remover <span className="text-[10px]">Del</span>
            </button>
          </div>
        )}
        <button
          disabled={busy}
          onClick={doSplit}
          className="h-6 shrink-0 rounded-[6px] border border-border px-2 text-muted hover:text-fg disabled:opacity-50"
          title="Dividir o bloco no cursor (S): cria outro bloco, sem cortar nada, para dar ênfase, enquadramento ou transição só a ele"
        >
          Dividir <span className="text-[10px]">S</span>
        </button>
        {splitPoints.length > 0 && (
          <span className="shrink-0 text-muted" title="Divisões manuais: clique no ✕ em cima da linha para juntar os blocos">
            {splitPoints.length} divis{splitPoints.length === 1 ? "ão" : "ões"}
          </span>
        )}
        {splitHint && <span className="shrink-0 text-accent">{splitHint}</span>}
        <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-x-2 gap-y-1 whitespace-nowrap">
          <div className="flex items-center gap-2">
          <span className="text-muted" title="Como a imagem troca nas emendas (onde algo foi cortado ou dividido)">
            Emenda
          </span>
          <div className="flex h-6 overflow-hidden rounded-[6px] border border-border" role="radiogroup" aria-label="Tipo de emenda">
            {JOIN_MODES.map((m, i) => (
              <button
                key={m.id}
                role="radio"
                aria-checked={joins.mode === m.id}
                disabled={busy}
                title={m.title}
                onClick={() => m.id !== joins.mode && onAction({ kind: "joins", mode: m.id, ms: jms || 350 })}
                className={cn(
                  "min-w-7 px-2 disabled:opacity-50",
                  i > 0 && "border-l border-border",
                  joins.mode === m.id ? "bg-surface-2 font-medium text-fg" : "text-muted hover:text-fg",
                )}
              >
                {m.label}
              </button>
            ))}
          </div>
          {joins.mode !== "none" && (
            <>
              <input
                type="range"
                min={0}
                max={JOIN_MAX}
                step={50}
                value={jms}
                disabled={busy}
                onChange={(ev) => setJms(Number(ev.target.value))}
                onPointerUp={() => jms !== joins.ms && onAction({ kind: "joins", mode: joins.mode, ms: jms })}
                onKeyUp={() => jms !== joins.ms && onAction({ kind: "joins", mode: joins.mode, ms: jms })}
                className="w-28 accent-[#F5A524]"
                aria-label="Duração do J/L-cut"
                aria-valuetext={fmtMs(jms)}
                title={`${joins.mode === "j" ? "Quanto a imagem anterior fica depois da próxima fala começar" : "Quanto antes a próxima imagem entra"} (até 2 s)`}
              />
              <span className={cn("w-12 tabular-nums", jms !== joins.ms ? "text-accent" : "text-fg")}>{fmtMs(jms)}</span>
              {joinSum && joinSum.total > 0 && (
                <button
                  type="button"
                  title={joinTip}
                  onClick={() => {
                    if (!limited.length) return;
                    const it = limited[jumpIdx % limited.length];
                    setJumpIdx((v) => v + 1);
                    onSeek(Math.max(0, it.at - 1));
                  }}
                  className={cn(
                    "flex h-6 items-center gap-1 rounded-full border px-2 text-[11px] tabular-nums",
                    limited.length ? "cursor-pointer border-accent/50 text-accent hover:bg-accent/10" : "cursor-default border-border text-muted",
                  )}
                >
                  <span className={cn("size-1.5 rounded-full", limited.length ? "bg-accent" : "bg-approved")} />
                  {limited.length ? `inteiro em ${joinSum.full} de ${joinSum.total}` : `inteiro nas ${joinSum.total}`}
                </button>
              )}
            </>
          )}
          </div>
          <span className="h-4 w-px bg-border" />
          <div className="flex items-center gap-2">
          <label className="flex cursor-pointer items-center gap-1.5 text-fg">
            <input
              type="checkbox"
              className="accent-[#F5A524]"
              checked={words.silences.enabled}
              disabled={busy}
              onChange={(ev) => sil({ enabled: ev.target.checked })}
            />
            Cortar pausas ≥
          </label>
          <input
            type="range"
            min={200}
            max={1500}
            step={50}
            value={pause}
            disabled={busy || !words.silences.enabled}
            onChange={(ev) => setPause(Number(ev.target.value))}
            onPointerUp={() => pause !== words.silences.min_pause_ms && sil({})}
            onKeyUp={() => pause !== words.silences.min_pause_ms && sil({})}
            className="w-24 accent-[#F5A524]"
            aria-label="Pausa mínima removida"
          />
          <span className="w-12 text-muted tabular-nums">{pause} ms</span>
          <span className="text-muted" title="Trecho mínimo mantido entre dois cortes: abaixo disso o filtro junta as remoções ou desfaz a menor (nunca corta palavra)">
            Trecho ≥
          </span>
          <input
            type="range"
            min={0}
            max={1500}
            step={50}
            value={keep}
            disabled={busy || !words.silences.enabled}
            onChange={(ev) => setKeep(Number(ev.target.value))}
            onPointerUp={() => keep !== (words.silences.min_keep_ms ?? 0) && sil({})}
            onKeyUp={() => keep !== (words.silences.min_keep_ms ?? 0) && sil({})}
            className="w-20 accent-[#F5A524]"
            aria-label="Trecho mínimo entre cortes"
          />
          <span className="w-12 text-muted tabular-nums">{keep} ms</span>
          </div>
          <span className="h-4 w-px bg-border" />
          <div className="flex items-center gap-1" title="Zoom da linha do tempo (também Ctrl+rolagem)">
            <button
              aria-label="Afastar"
              disabled={zoomC <= 1}
              onClick={() => zoomTo(zoomC / 1.5)}
              className="flex size-6 items-center justify-center rounded-[6px] text-muted hover:bg-surface-2 hover:text-fg disabled:opacity-40"
            >
              <ZoomOut className="size-3.5" />
            </button>
            <input
              type="range"
              min={0}
              max={100}
              step={1}
              value={toSlider(zoomC)}
              disabled={maxZoom <= 1}
              onChange={(ev) => zoomTo(fromSlider(Number(ev.target.value)))}
              className="w-20 accent-[#F5A524]"
              aria-label="Zoom da linha do tempo"
            />
            <button
              aria-label="Aproximar"
              disabled={zoomC >= maxZoom}
              onClick={() => zoomTo(zoomC * 1.5)}
              className="flex size-6 items-center justify-center rounded-[6px] text-muted hover:bg-surface-2 hover:text-fg disabled:opacity-40"
            >
              <ZoomIn className="size-3.5" />
            </button>
            <button
              onClick={() => zoomTo(1)}
              disabled={zoomC <= 1}
              className="h-6 rounded-[6px] px-1.5 text-[11px] text-muted hover:bg-surface-2 hover:text-fg disabled:opacity-40"
              title="Ver o corte inteiro"
            >
              {zoomC <= 1.01 ? "1×" : `${zoomC < 10 ? zoomC.toFixed(1) : Math.round(zoomC)}×`}
            </button>
          </div>
        </div>
      </div>

      <div
        ref={scroller}
        className={cn("relative mx-4 mb-2 h-14 min-w-0 overflow-x-auto overflow-y-hidden rounded-[6px] border border-border bg-bg", busy && "opacity-70")}
        onScroll={(ev) => setScrollX((ev.currentTarget as HTMLDivElement).scrollLeft)}
        onPointerMove={(ev) => moveGapDrag(ev) || moveDrag(ev)}
        onPointerUp={() => endGapDrag() || endDrag()}
      >
        <div className="relative h-full" style={{ width }}>
          <canvas
            ref={canvas}
            className="pointer-events-none absolute inset-y-0 h-full"
            style={{ left: scrollX, width: Math.max(1, Math.min(viewW, width - scrollX)) }}
          />

          {mode === "fonte" && (
            <>
              {/* Fora das bordas */}
              <div className="pointer-events-none absolute inset-y-0 left-0 bg-bg/70" style={{ width: Math.max(0, x(ds)) }} />
              <div className="pointer-events-none absolute inset-y-0 right-0 bg-bg/70" style={{ left: x(de) }} />
              {/* Trechos mantidos: clique = tocar daqui; Alt+clique remove; selecionado + Del remove */}
              {ranges.map((r, i) => (
                <div
                  key={`r${i}`}
                  className={cn("absolute inset-y-0 cursor-pointer", selected === i && "outline outline-1 -outline-offset-1 outline-accent")}
                  style={{ left: x(r.start), width: Math.max(1, x(r.end) - x(r.start)) }}
                  onMouseEnter={() => onHover({ start: r.start, end: r.end })}
                  onMouseLeave={() => onHover(null)}
                  onClick={(ev) => {
                    const rect = scroller.current!.getBoundingClientRect();
                    const t = w0 + (ev.clientX - rect.left + scroller.current!.scrollLeft) / pps;
                    if (ev.altKey) {
                      if (!busy && ranges.length > 1) onAction({ kind: "span", start: r.start, end: r.end, remove: true });
                      return;
                    }
                    setSelected(i);
                    const o = srcToOut(ranges, t);
                    if (o !== null) onSeek(o);
                  }}
                  title="Clique: selecionar e tocar daqui · Z: ênfase (zoom) · Alt+clique ou Del: remover"
                />
              ))}
              {/* Lacunas: silêncio e corte à mão */}
              {words.gaps.map((g) => {
                const live = gapDrag && gapDrag.g.start === g.start ? gapDrag : null;
                const gs = live?.edge === "start" ? live.t : g.start;
                const ge = live?.edge === "end" ? live.t : g.end;
                const gx = x(gs);
                const gw = Math.max(3, x(ge) - gx);
                const tone = g.kind === "silence" ? "bg-silence" : "bg-cut";
                return (
                  <div key={`g${g.start}`} className="group absolute inset-y-0" style={{ left: gx, width: gw }}>
                    <button
                      disabled={busy}
                      onClick={() => restore(g)}
                      onMouseEnter={() => onHover({ start: g.start, end: g.end })}
                      onMouseLeave={() => onHover(null)}
                      title={`${gapTitle(g)}${g.adjusted ? " · borda ajustada à mão" : ""} · arraste as bordas para ajustar (Shift: sem encaixe)`}
                      className={cn(
                        "absolute inset-0 flex items-end justify-center pb-0.5",
                        g.kind === "silence" ? "hatch-silence" : "hatch-cut",
                        g.adjusted
                          ? cn("border-x-2", g.kind === "silence" ? "border-silence" : "border-cut")
                          : cn("border-x", g.kind === "silence" ? "border-silence/70" : "border-cut/70"),
                      )}
                    >
                      {gw >= 30 && (
                        <span className={cn("rounded-[3px] bg-bg/80 px-1 text-[10px] leading-3 tabular-nums", g.kind === "silence" ? "text-silence" : "text-cut")}>
                          {fmtS(Math.max(0, ge - gs))}
                        </span>
                      )}
                    </button>
                    {(["start", "end"] as const).map((edge) => (
                      <div
                        key={edge}
                        role="slider"
                        aria-label={edge === "start" ? "Início da pausa removida" : "Fim da pausa removida"}
                        aria-valuenow={edge === "start" ? gs : ge}
                        onPointerDown={startGapDrag(g, edge)}
                        className={cn(
                          "absolute inset-y-0 z-10 w-2 cursor-ew-resize",
                          edge === "start" ? "-left-1" : "-right-1",
                          live?.edge === edge ? "opacity-100" : "opacity-0 group-hover:opacity-100",
                        )}
                        title="Arraste para ajustar a pausa removida (Shift: sem encaixe)"
                      >
                        <div className={cn("mx-auto h-full w-[3px] rounded-[2px]", tone)} />
                      </div>
                    ))}
                    {live && (
                      <span className="absolute -top-0.5 left-1 z-20 rounded-[3px] bg-fg px-1 text-[10px] text-bg tabular-nums">
                        {fmtS(Math.max(0, ge - gs))}
                      </span>
                    )}
                  </div>
                );
              })}
              {/* Bordas arrastáveis */}
              {(["start", "end"] as const).map((edge) => (
                <div
                  key={edge}
                  role="slider"
                  aria-label={edge === "start" ? "Início do corte" : "Fim do corte"}
                  aria-valuenow={edge === "start" ? ds : de}
                  onPointerDown={startDrag(edge)}
                  className="absolute inset-y-0 z-10 flex w-2.5 -translate-x-1/2 cursor-ew-resize items-center justify-center"
                  style={{ left: x(edge === "start" ? ds : de) }}
                  title="Arraste para mudar a borda (encaixa na palavra)"
                >
                  <div className="h-full w-[3px] rounded-[2px] bg-accent" />
                  {drag?.edge === edge && (
                    <span className="absolute -top-0.5 left-2 rounded-[3px] bg-accent px-1 text-[10px] text-bg tabular-nums">
                      {fmtTime(drag.t)}
                    </span>
                  )}
                </div>
              ))}
            </>
          )}

          {mode === "resultado" && (
            <>
              <div
                className="absolute inset-0 cursor-pointer"
                onClick={(ev) => {
                  const rect = scroller.current!.getBoundingClientRect();
                  onSeek((ev.clientX - rect.left + scroller.current!.scrollLeft) / pps);
                }}
              />
              {words.gaps.map((g) => (
                <button
                  key={`j${g.start}`}
                  disabled={busy}
                  onClick={() => restore(g)}
                  onMouseEnter={() => onHover({ start: g.start, end: g.end })}
                  onMouseLeave={() => onHover(null)}
                  title={gapTitle(g)}
                  className="group absolute inset-y-0 w-2 -translate-x-1/2"
                  style={{ left: g.t * pps }}
                >
                  <span className={cn("mx-auto block h-full w-[2px]", g.kind === "silence" ? "bg-silence" : "bg-cut")} />
                  {zoomC * (viewW / Math.max(1, total)) * 0.8 > 20 && (
                    <span
                      className={cn(
                        "absolute top-0.5 left-1.5 rounded-[3px] bg-bg/80 px-1 text-[10px] leading-3 tabular-nums",
                        g.kind === "silence" ? "text-silence" : "text-cut",
                      )}
                    >
                      −{fmtS(g.dur)}
                    </span>
                  )}
                </button>
              ))}
            </>
          )}

          {/* J/L mais curto que o pedido: selo âmbar na emenda, abaixo do losango. */}
          {limited.map((it, i) => (
            <div
              key={`j${it.at}`}
              className="pointer-events-auto absolute top-[17px] z-[6] -translate-x-1/2"
              style={{ left: joinX(it) }}
              title={`${joinSum?.mode === "j" ? "J" : "L"}-cut aqui: ${fmtMs(it.ms)} de ${fmtMs(it.want_ms)} · limitado por ${JOIN_WHY[it.why ?? ""] ?? ""}`}
            >
              {labelFits(i) ? (
                <span className="block rounded-[3px] border border-accent/40 bg-bg/90 px-1 text-[9px] leading-[13px] whitespace-nowrap text-accent tabular-nums">
                  {joinSum?.mode === "j" ? "J" : "L"} {it.ms}/{it.want_ms}
                </span>
              ) : (
                <span className="block h-2 w-[3px] rounded-full bg-accent" />
              )}
            </div>
          ))}
          {/* Emendas: losango no topo; clique abre a escolha da transição daquele ponto. */}
          {onBoundary &&
            bounds.map((b) => {
              const open = openBound === b;
              return (
                <button
                  key={`b${b.at}`}
                  data-boundary
                  disabled={busy}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    if (open) return setOpenB(null);
                    const r = (ev.currentTarget as HTMLElement).getBoundingClientRect();
                    setOpenB({ at: b.at, x: r.left + r.width / 2, y: r.top });
                  }}
                  title={boundaryTitle(b)}
                  aria-label={`Transição em ${fmtTime(b.at)}`}
                  className="group absolute top-0 z-[7] flex h-4 w-4 -translate-x-1/2 items-start justify-center pt-[3px] disabled:opacity-50"
                  style={{ left: boundX(b) }}
                >
                  <span
                    className={cn(
                      "block size-[9px] rotate-45 rounded-[1px] border transition-transform group-hover:scale-125",
                      b.state === "mark"
                        ? "border-accent bg-accent"
                        : b.state === "auto"
                          ? "border-fg bg-fg/80"
                          : b.state === "off"
                            ? "border-cut bg-bg"
                            : "border-fg/45 bg-bg",
                      open && "scale-125 ring-2 ring-accent/60",
                    )}
                  />
                  {b.state === "mark" && b.effect && pps > 30 && (
                    <span className="pointer-events-none absolute top-[1px] left-[13px] rounded-[3px] bg-bg/80 px-0.5 text-[9px] leading-3 whitespace-nowrap text-accent">
                      {EFFECT_NAME[b.effect]}
                    </span>
                  )}
                </button>
              );
            })}
          {/* Divisões manuais: linha tracejada; o ✕ no topo junta os blocos de novo. */}
          {splitPoints.map((t) => {
            const px = mode === "fonte" ? x(t) : (srcToOut(ranges, t) ?? outOf(t)) * pps;
            return (
              <div key={`s${t}`} className="pointer-events-none absolute inset-y-0 z-[6] w-0" style={{ left: px }}>
                <div className="absolute inset-y-0 -left-px border-l border-dashed border-fg/80" />
                <button
                  disabled={busy}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onAction({ kind: "split", at: t, remove: true });
                  }}
                  className="pointer-events-auto absolute bottom-0 -left-[7px] flex size-[14px] items-center justify-center rounded-[3px] bg-fg text-[9px] leading-none text-bg hover:bg-accent disabled:opacity-50"
                  title={`Divisão manual em ${fmtTime(t)} · clique para juntar os blocos`}
                  aria-label="Juntar os blocos"
                >
                  ✕
                </button>
              </div>
            );
          })}
          {zoomSegments.map((z) => {
            const a = mode === "fonte" ? x(z.sourceStart) : (srcToOut(ranges, z.sourceStart) ?? outOf(z.sourceStart)) * pps;
            const b = mode === "fonte" ? x(z.sourceEnd) : (srcToOut(ranges, z.sourceEnd) ?? outOf(z.sourceEnd)) * pps;
            return (
              <div
                key={`z${z.sourceStart}`}
                className="pointer-events-none absolute top-0 z-[5] h-1.5 rounded-b-[2px] bg-accent"
                style={{ left: a, width: Math.max(4, b - a) }}
                title="Ênfase (zoom)"
              >
                <span className="absolute top-1.5 left-0.5 text-[9px] font-semibold leading-none text-accent">Z</span>
              </div>
            );
          })}
          {hover && (
            <div
              className="pointer-events-none absolute inset-y-0 bg-accent/15 ring-1 ring-accent/60 ring-inset"
              style={
                mode === "fonte"
                  ? { left: x(hover.start), width: Math.max(2, x(hover.end) - x(hover.start)) }
                  : { left: (srcToOut(ranges, hover.start) ?? 0) * pps, width: Math.max(2, (hover.end - hover.start) * pps) }
              }
            />
          )}
          <div ref={playhead} className="pointer-events-none absolute inset-y-0 left-0 z-20 w-px bg-accent" />
        </div>
      </div>

      {openBound && openB && onBoundary && (
        <BoundaryPicker
          b={openBound}
          anchor={{ x: openB.x, y: openB.y }}
          busy={busy}
          onChoose={(c) => onBoundary(openBound.at, c)}
          onClose={() => setOpenB(null)}
          onSeek={onSeek}
        />
      )}

      {soundtrack && (
        <div
          className={cn(
            "relative mx-4 mb-2 h-9 min-w-0 select-none overflow-hidden rounded-[6px] border border-accent/40 bg-bg",
            busy ? "cursor-not-allowed opacity-70" : stDrag ? "cursor-grabbing" : "cursor-grab",
          )}
          onPointerDown={(ev) => {
            if (busy) return;
            (ev.currentTarget as HTMLDivElement).setPointerCapture(ev.pointerId);
            setStDrag({ x0: ev.clientX, off0: soundtrack.offset, off: soundtrack.offset });
          }}
          onPointerMove={stMove}
          onPointerUp={stUp}
          onPointerCancel={() => setStDrag(null)}
          title="Arraste para os lados para escolher o trecho da trilha que toca neste corte"
        >
          <canvas ref={stCanvas} className="pointer-events-none absolute inset-y-0 left-0 h-full" style={{ width: Math.max(1, Math.min(viewW, width - scrollX)) }} />
          <span className="pointer-events-none absolute top-0.5 left-1.5 z-10 max-w-[60%] truncate rounded-[3px] bg-bg/80 px-1 text-[10px] leading-3 text-accent">
            ♪ {soundtrack.name}
          </span>
          <span
            className={cn(
              "pointer-events-none absolute top-0.5 right-1.5 z-10 rounded-[3px] px-1 text-[10px] leading-3 tabular-nums",
              stDrag ? "bg-accent text-bg" : "bg-bg/80 text-muted",
            )}
          >
            trilha a partir de {fmtTime(stOffset)}
            {stDur > 0 ? ` / ${fmtTime(stDur)}` : ""}
          </span>
          {!soundtrack.wave && (
            <span className="pointer-events-none absolute inset-0 flex items-center justify-center text-[11px] text-muted">Lendo a trilha…</span>
          )}
          <div ref={stPlayhead} className="pointer-events-none absolute inset-y-0 left-0 z-20 w-px bg-accent" />
        </div>
      )}
    </div>
  );
}
