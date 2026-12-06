import { RotateCcw } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { Clip, HookLook, LookPatch, PhraseLook, TextStyle } from "../api";
import { cn } from "../lib";
import {
  CURVES,
  DEFAULT_PHRASE_MOTION,
  LEGACY_PHRASE_PRESET,
  MOTION_PRESETS,
  normalizeMotion,
  presetSpec,
  type MotionCurve,
  type MotionPhase,
  type MotionSpec,
  type MotionState,
  type MotionUnit,
} from "../../../remotion/shortform/motion";
import { MotionText, groupLines, type MotionAlign, type MotionTextWord } from "../../../remotion/shortform/MotionText";
import { PHRASE_DEFAULTS } from "../../../remotion/shortform/textStyle";
import { Row, Segmented, Slider, panelFontFamily } from "./TextPanel";

/**
 * Editor de animação (frase em destaque e hook). Presets são pontos de partida: escolher um grava a especificação
 * inteira e todo ajuste depois parte dele ("ajustado", com Restaurar). A prévia no topo usa o mesmo motor do
 * render, no tamanho real do vídeo (1080 px) reduzido, então o que se vê aqui é o que sai no corte.
 */

const UNIT_OPTS: { id: MotionUnit; label: string; title: string }[] = [
  { id: "letra", label: "Letra", title: "Cada letra anima separada" },
  { id: "palavra", label: "Palavra", title: "Cada palavra anima separada" },
  { id: "linha", label: "Linha", title: "Cada linha anima separada" },
  { id: "bloco", label: "Bloco", title: "Tudo anima junto" },
];

const REST: Required<MotionState> = { x: 0, y: 0, scale: 1, rot: 0, opacity: 1, blur: 0, track: 0 };

type Field = { k: keyof MotionState; label: string; min: number; max: number; step: number; fmt: (v: number, mask: boolean) => string };
const FIELDS: Field[] = [
  { k: "y", label: "Vertical", min: -240, max: 240, step: 1, fmt: (v, m) => `${Math.round(v)}${m ? "%" : " px"}` },
  { k: "x", label: "Horizontal", min: -240, max: 240, step: 1, fmt: (v) => `${Math.round(v)} px` },
  { k: "scale", label: "Escala", min: 0, max: 3, step: 0.01, fmt: (v) => `${Math.round(v * 100)}%` },
  { k: "rot", label: "Rotação", min: -45, max: 45, step: 0.5, fmt: (v) => `${v.toFixed(v % 1 ? 1 : 0)}°` },
  { k: "opacity", label: "Opacidade", min: 0, max: 1, step: 0.05, fmt: (v) => `${Math.round(v * 100)}%` },
  { k: "blur", label: "Desfoque", min: 0, max: 40, step: 0.5, fmt: (v) => `${v.toFixed(v % 1 ? 1 : 0)} px` },
  { k: "track", label: "Espaçamento", min: -0.1, max: 1, step: 0.01, fmt: (v) => `${v.toFixed(2)} em` },
];

const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v)) as T;
const sameSpec = (a: MotionSpec, b: MotionSpec) => {
  const strip = (s: MotionSpec) => JSON.stringify({ ...s, preset: undefined });
  return strip(a) === strip(b);
};

/** Curva desenhada (entrada), no tamanho de um ícone. */
function CurveGlyph({ curve }: { curve: MotionCurve }) {
  const [x1, y1, x2, y2] = CURVES[curve].bz;
  const W = 22;
  const H = 14;
  const P = (x: number, y: number) => `${(x * W).toFixed(1)},${(H - y * H * 0.78 - H * 0.11).toFixed(1)}`;
  return (
    <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="overflow-visible" aria-hidden>
      <path d={`M${P(0, 0)} C${P(x1, y1)} ${P(x2, y2)} ${P(1, 1)}`} fill="none" stroke="currentColor" strokeWidth={1.6} strokeLinecap="round" />
    </svg>
  );
}

/** Prévia em loop, no tamanho real do vídeo reduzido para a largura do inspector. Clique reinicia. */
export function MotionStage({
  spec,
  lines,
  align,
  fontSize,
  fontFamily,
  uppercase,
  accent,
  accentLine,
  emphWords,
  height = 420,
}: {
  spec: MotionSpec;
  lines: MotionTextWord[][];
  align: MotionAlign;
  fontSize: number;
  fontFamily: string;
  uppercase: boolean;
  accent: string;
  accentLine?: number;
  emphWords?: Set<string>;
  height?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(300);
  const [t, setT] = useState(0);
  const t0 = useRef(performance.now());
  const key = JSON.stringify(spec) + JSON.stringify(lines);
  useEffect(() => {
    t0.current = performance.now();
  }, [key]);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setW(el.clientWidth));
    ro.observe(el);
    setW(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  const starts = lines.flat().map((x) => x.start ?? 0.3);
  const blockStart = 0.3;
  const blockEnd = Math.max(blockStart + 2.2, Math.max(...starts) + 1.1);
  const period = blockEnd + 0.7;
  useEffect(() => {
    let raf = 0;
    const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const tick = () => {
      const el = (performance.now() - t0.current) / 1000;
      setT(reduce ? blockStart + 1.6 : el % period);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [period]);
  const s = w / 1080;
  return (
    <div
      ref={box}
      onClick={() => (t0.current = performance.now())}
      title="Clique para recomeçar"
      className="relative cursor-pointer overflow-hidden rounded-[6px] border border-border bg-bg"
      style={{ height: height * s }}
    >
      <div
        style={{
          position: "absolute",
          left: 0,
          top: 0,
          width: 1080,
          height,
          transform: `scale(${s})`,
          transformOrigin: "0 0",
          display: "flex",
          alignItems: "center",
          padding: "0 90px",
          boxSizing: "border-box",
          fontFamily,
          fontWeight: 900,
          fontSize,
          lineHeight: 1.05,
          color: "#FFFFFF",
          textTransform: uppercase ? "uppercase" : "none",
          textShadow: "0 6px 26px rgba(0,0,0,0.9)",
        }}
      >
        <MotionText
          spec={spec}
          t={t}
          blockStart={blockStart}
          blockEnd={blockEnd}
          lines={lines}
          align={align}
          lineStyle={(li) => (li === accentLine ? { color: accent } : undefined)}
          wordStyle={(li, wi) => (emphWords?.has(`${li}:${wi}`) ? ({ color: accent } as CSSProperties) : undefined)}
          lineGap={Math.round(fontSize * 0.08)}
        />
      </div>
      <div className="pointer-events-none absolute bottom-0 left-0 h-0.5 bg-accent/70" style={{ width: `${Math.min(100, (t / period) * 100)}%` }} />
    </div>
  );
}

function PhaseEditor({
  phase,
  which,
  unit,
  speech,
  other,
  disabled,
  onChange,
}: {
  phase: MotionPhase;
  which: "in" | "out";
  unit: MotionUnit;
  speech: boolean;
  other: MotionPhase;
  disabled: boolean;
  onChange: (p: MotionPhase, commit?: boolean) => void;
}) {
  const set = (patch: Partial<MotionPhase>, commit = true) => onChange({ ...phase, ...patch }, commit);
  const setState = (k: keyof MotionState, v: number, commit = false) => {
    const st = { ...phase.state };
    if (Math.abs(v - REST[k]) < 1e-6) delete st[k];
    else st[k] = v;
    set({ state: st }, commit);
  };
  // "Na fala": palavras e linhas entram quando são ditas; o intervalo só vale entre letras.
  const showStagger = unit !== "bloco" && !(which === "in" && speech && unit !== "letra");
  const mask = Boolean(phase.mask);
  return (
    <div className="space-y-2.5">
      <Slider label="Duração" value={phase.dur} min={0} max={1500} step={10} fmt={(v) => (v ? `${v} ms` : "seco")}
        disabled={disabled} onChange={(v) => set({ dur: v }, false)} onCommit={() => set({}, true)} />
      <Row label="Curva">
        <div className="grid grid-cols-6 gap-1">
          {(Object.keys(CURVES) as MotionCurve[]).map((c) => (
            <button
              key={c}
              title={CURVES[c].label}
              aria-label={CURVES[c].label}
              aria-pressed={phase.curve === c}
              disabled={disabled}
              onClick={() => set({ curve: c })}
              className={cn(
                "flex h-7 items-center justify-center rounded-[6px] border disabled:opacity-50",
                phase.curve === c ? "border-accent bg-surface-2 text-fg" : "border-border text-muted hover:text-fg",
              )}
            >
              <span className={which === "out" ? "-scale-x-100 -scale-y-100" : undefined}>
                <CurveGlyph curve={c} />
              </span>
            </button>
          ))}
        </div>
      </Row>
      {showStagger && (
        <Slider label="Intervalo" value={phase.stagger} min={0} max={unit === "letra" ? 120 : 400} step={unit === "letra" ? 1 : 5}
          fmt={(v) => `${v} ms`} disabled={disabled} onChange={(v) => set({ stagger: v }, false)} onCommit={() => set({}, true)} />
      )}
      <label className="grid grid-cols-[88px_1fr] items-center gap-2 text-[12px]">
        <span className="text-muted">Máscara</span>
        <span className="flex items-center gap-1.5 text-fg">
          <input type="checkbox" className="accent-[#F5A524]" checked={mask} disabled={disabled}
            onChange={(e) => set({ mask: e.target.checked || undefined })} />
          <span className="text-muted">{which === "in" ? "nasce de trás de uma borda" : "some atrás de uma borda"}</span>
        </span>
      </label>
      <div className="pt-1 text-[12px] text-muted">{which === "in" ? "De onde vem" : "Para onde vai"}</div>
      {FIELDS.map((f) => (
        <Slider
          key={f.k}
          label={f.label}
          value={phase.state[f.k] ?? REST[f.k]}
          min={f.k === "y" && mask ? -150 : f.min}
          max={f.k === "y" && mask ? 150 : f.max}
          step={f.step}
          fmt={(v) => f.fmt(v, f.k === "y" && mask)}
          disabled={disabled}
          onChange={(v) => setState(f.k, v)}
          onCommit={() => set({}, true)}
        />
      ))}
      {which === "out" && (
        <div className="flex flex-wrap gap-x-3 gap-y-1 pt-1">
          <button
            disabled={disabled}
            className="text-[12px] text-muted hover:text-fg disabled:opacity-50"
            title="A saída continua na direção em que a entrada vinha (sobe ao entrar, continua subindo ao sair)"
            onClick={() =>
              onChange({
                ...phase,
                mask: other.mask,
                state: {
                  ...other.state,
                  ...(other.state.x !== undefined ? { x: -other.state.x } : {}),
                  ...(other.state.y !== undefined ? { y: -other.state.y } : {}),
                  ...(other.state.rot !== undefined ? { rot: -other.state.rot } : {}),
                },
              })
            }
          >
            Seguir o movimento
          </button>
          <button
            disabled={disabled}
            className="text-[12px] text-muted hover:text-fg disabled:opacity-50"
            title="A saída volta para onde a entrada começou"
            onClick={() => onChange({ ...phase, mask: other.mask, state: clone(other.state) })}
          >
            Voltar por onde entrou
          </button>
        </div>
      )}
    </div>
  );
}

/** Editor completo: presets, unidade, ritmo e as fases de entrada e saída. */
export function MotionEditor({
  spec,
  kind,
  legacyLabel,
  disabled,
  stage,
  onChange,
}: {
  /** null = hook com a entrada antiga ("Clássica"). */
  spec: MotionSpec | null;
  kind: "phrase" | "hook";
  legacyLabel?: string;
  disabled: boolean;
  stage: (preview: MotionSpec) => ReactNode;
  onChange: (spec: MotionSpec | null, commit?: boolean) => void;
}) {
  const [hover, setHover] = useState<string | null>(null);
  const [phase, setPhase] = useState<"in" | "out">("in");
  const forKind = (s: MotionSpec): MotionSpec => (kind === "hook" ? { ...s, sync: "ritmo" } : s);
  const base = spec ?? forKind(presetSpec("mascara"));
  const current = spec ? spec.preset ?? "custom" : "classica";
  const original = spec?.preset && spec.preset !== "custom" ? forKind(presetSpec(spec.preset)) : null;
  const adjusted = Boolean(spec && original && !sameSpec(spec, original));
  const preview = hover ? (hover === "classica" ? CLASSIC_PREVIEW : forKind(presetSpec(hover))) : spec ?? CLASSIC_PREVIEW;
  const edit = (s: MotionSpec, commit = true) => onChange(forKind(s), commit);
  const presets = [...(kind === "hook" ? [{ id: "classica", label: legacyLabel ?? "Clássica", hint: "A entrada de antes (subir, fade ou pop)" }] : []), ...MOTION_PRESETS];
  return (
    <div className="space-y-3">
      {stage(preview)}
      <div className="grid grid-cols-3 gap-1" onMouseLeave={() => setHover(null)}>
        {presets.map((p) => {
          const on = current === p.id;
          return (
            <button
              key={p.id}
              title={p.hint}
              disabled={disabled}
              aria-pressed={on}
              onMouseEnter={() => setHover(p.id)}
              onFocus={() => setHover(p.id)}
              onBlur={() => setHover(null)}
              onClick={() => onChange(p.id === "classica" ? null : forKind(presetSpec(p.id)))}
              className={cn(
                "h-8 truncate rounded-[6px] border px-2 text-[12px] transition-colors disabled:opacity-50",
                on ? "border-accent bg-surface-2 text-fg" : "border-border text-muted hover:border-muted hover:text-fg",
              )}
            >
              {p.label}
              {on && adjusted && <span className="text-muted"> · ajustado</span>}
            </button>
          );
        })}
      </div>
      {adjusted && original && (
        <button disabled={disabled} onClick={() => onChange(original)} className="flex items-center gap-1 text-[12px] text-muted hover:text-fg disabled:opacity-50">
          <RotateCcw className="size-3" /> Restaurar {MOTION_PRESETS.find((p) => p.id === spec?.preset)?.label}
        </button>
      )}
      {spec ? (
        <>
          <Row label="Anima por">
            <Segmented value={base.unit} options={UNIT_OPTS} disabled={disabled} onChange={(u) => edit({ ...base, unit: u })} />
          </Row>
          {kind === "phrase" && base.unit !== "bloco" && (
            <Row label="Ritmo">
              <Segmented
                value={base.sync ?? "ritmo"}
                disabled={disabled}
                onChange={(v) => edit({ ...base, sync: v })}
                options={[
                  { id: "fala", label: "Na fala", title: "Cada parte entra quando é dita" },
                  { id: "ritmo", label: "Escalonado", title: "Entram em sequência, com intervalo fixo" },
                ]}
              />
            </Row>
          )}
          <div className="rounded-[6px] border border-border">
            <div className="flex border-b border-border">
              {(["in", "out"] as const).map((ph) => (
                <button
                  key={ph}
                  onClick={() => setPhase(ph)}
                  aria-pressed={phase === ph}
                  className={cn(
                    "h-8 flex-1 text-[12px]",
                    phase === ph ? "text-fg shadow-[inset_0_-2px_0_#F5A524]" : "text-muted hover:text-fg",
                  )}
                >
                  {ph === "in" ? "Entrada" : "Saída"}
                </button>
              ))}
            </div>
            <div className="px-3 py-3">
              <PhaseEditor
                key={phase}
                phase={base[phase]}
                other={base.in}
                which={phase}
                unit={base.unit}
                speech={kind === "phrase" && base.sync === "fala"}
                disabled={disabled}
                onChange={(p, commit) => edit({ ...base, [phase]: p }, commit)}
              />
            </div>
          </div>
        </>
      ) : (
        <p className="text-[12px] text-muted">Escolha um preset para ajustar entrada, saída, curva e por onde a animação corre.</p>
      )}
    </div>
  );
}

/** Aproximação da entrada antiga do hook, só para a prévia do chip "Clássica". */
const CLASSIC_PREVIEW: MotionSpec = {
  preset: "classica",
  unit: "bloco",
  sync: "ritmo",
  in: { dur: 450, curve: "ressalto", stagger: 0, state: { y: -28, opacity: 0 } },
  out: { dur: 270, curve: "suave", stagger: 0, state: { y: -18, opacity: 0 } },
};

const SAMPLE_PHRASE = ["Isso", "mudou", "tudo", "na", "minha", "vida"];

/** Aba Legenda › Frase em destaque › Animação. */
export function PhraseMotionPanel({
  clip,
  ts,
  locked,
  onText,
}: {
  clip: Clip;
  ts: TextStyle;
  locked: boolean;
  onText: (patch: { phrase: LookPatch<PhraseLook> }, commit?: boolean) => void;
}) {
  const ph: PhraseLook = ts.phrase ?? {};
  const spec = normalizeMotion(
    ph.motion,
    ph.motion ? DEFAULT_PHRASE_MOTION : LEGACY_PHRASE_PRESET[ph.anim ?? ""] ?? DEFAULT_PHRASE_MOTION,
  );
  const accent = ph.emphColor ?? clip.style.accent ?? "#ff7713";
  const words = useMemo(() => SAMPLE_PHRASE.map((text, i) => ({ text, start: 0.3 + i * 0.24 })), []);
  const lines = groupLines(words, ph.perLine ?? PHRASE_DEFAULTS.perLine);
  return (
    <MotionEditor
      kind="phrase"
      spec={spec}
      disabled={locked}
      onChange={(s, commit) => onText({ phrase: { motion: s, anim: null } }, commit)}
      stage={(p) => (
        <MotionStage
          spec={p}
          lines={lines}
          align={ph.align ?? "center"}
          fontSize={Math.round(61 * (ph.scale ?? PHRASE_DEFAULTS.scale))}
          fontFamily={panelFontFamily(ph.font, "Poppins, Inter, sans-serif")}
          uppercase={ph.uppercase ?? true}
          accent={accent}
          emphWords={new Set(["0:2"])}
        />
      )}
    />
  );
}

/** Aba Hook › Animação. */
export function HookMotionPanel({
  clip,
  ts,
  locked,
  onText,
}: {
  clip: Clip;
  ts: TextStyle;
  locked: boolean;
  onText: (patch: { hook: LookPatch<HookLook> }, commit?: boolean) => void;
}) {
  const hook: HookLook = ts.hook ?? {};
  // Justificado também liga o motor novo no render (com o preset padrão).
  const spec = hook.motion || hook.align === "justify" ? { ...normalizeMotion(hook.motion, "mascara"), sync: "ritmo" as const } : null;
  const accent = hook.emphColor ?? clip.style.accent ?? "#ff7713";
  const src = clip.hook_lines.length ? clip.hook_lines : ["Hook do corte"];
  const lines = src.map((ln) => ln.split(/\s+/).filter(Boolean).map((text) => ({ text })));
  const legacy = { subir: "Clássica", fade: "Clássica (fade)", pop: "Clássica (pop)", nenhuma: "Clássica (seco)" }[hook.anim ?? "subir"];
  return (
    <MotionEditor
      kind="hook"
      spec={spec}
      legacyLabel={legacy}
      disabled={locked}
      onChange={(s, commit) => onText({ hook: { motion: s } }, commit)}
      stage={(p) => (
        <MotionStage
          spec={p}
          lines={lines}
          align={hook.align ?? "center"}
          fontSize={Math.round(62 * (hook.scale ?? 1))}
          fontFamily={panelFontFamily(hook.font, "Poppins, Inter, sans-serif")}
          uppercase={hook.uppercase ?? true}
          accent={accent}
          accentLine={lines.length - 1}
          height={Math.max(300, lines.length * 74 * (hook.scale ?? 1) + 120)}
        />
      )}
    />
  );
}
