import { isOut } from "../lib";
import { AlignCenter, AlignLeft, AlignRight, ChevronDown, RotateCcw, TextAlignJustify } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { BlendMode, CaptionLook, Clip, FontInfo, GoogleFamily, HookLook, LookPatch, PhraseLook, TextLook, TextStyle, TextStylePatch } from "../api";
import { api } from "../api";
import { cn } from "../lib";
import { SAFE_AREA, HOOK_DEFAULTS, PHRASE_DEFAULTS } from "../../../remotion/shortform/textStyle";
import { Button } from "./ui/button";

/** O que cada estilo realmente tem: fontes (1 ou 2), efeitos suportados e o visual padrão. */
interface Caps {
  fonts: [string] | [string, string];
  box: boolean;
  stroke: boolean;
  /** Valores padrão do estilo (para o estado dos toggles quando o corte não definiu nada). */
  def: { uppercase: boolean; shadow: boolean; stroke: number; glow: boolean };
}

const CAPTION_CAPS: Record<string, Caps> = {
  karaoke: { fonts: ["Poppins Black"], box: true, stroke: true, def: { uppercase: false, shadow: true, stroke: 0, glow: false } },
  stacked: { fonts: ["Poppins", "Playfair Italic"], box: false, stroke: true, def: { uppercase: false, shadow: true, stroke: 0, glow: false } },
  scatter: { fonts: ["Lora"], box: true, stroke: true, def: { uppercase: false, shadow: true, stroke: 0, glow: false } },
  simples: { fonts: ["Poppins Bold"], box: true, stroke: true, def: { uppercase: false, shadow: true, stroke: 0, glow: false } },
  serifada: { fonts: ["Lora Italic"], box: true, stroke: true, def: { uppercase: false, shadow: true, stroke: 0, glow: false } },
  classica: { fonts: ["Inter"], box: true, stroke: true, def: { uppercase: true, shadow: true, stroke: 0, glow: false } },
};

export const HOOK_CAPS: Record<string, Caps> = {
  outline: { fonts: ["Poppins Black"], box: true, stroke: true, def: { uppercase: true, shadow: true, stroke: 3, glow: false } },
  card: { fonts: ["Poppins Black"], box: false, stroke: false, def: { uppercase: true, shadow: false, stroke: 0, glow: false } },
  realce: { fonts: ["Poppins Black"], box: false, stroke: false, def: { uppercase: true, shadow: false, stroke: 0, glow: false } },
  misto: { fonts: ["Poppins Black", "Playfair Italic"], box: true, stroke: true, def: { uppercase: true, shadow: true, stroke: 0, glow: false } },
};

const fam = (path: string) => `cfp-${path.replace(/[^a-zA-Z0-9]+/g, "-")}`;
/** Família CSS de uma fonte de public/fonts já carregada no painel (para as prévias). */
export const panelFontFamily = (path: string | undefined, fallback: string) => (path ? `'${fam(path)}', ${fallback}` : fallback);
const loadedFonts = new Set<string>();

/** Carrega as fontes de public/fonts no painel, para o nome aparecer na própria fonte. */
function useFontFaces(fonts: FontInfo[]) {
  const [, setTick] = useState(0);
  useEffect(() => {
    let alive = true;
    Promise.all(
      fonts
        .filter((f) => !loadedFonts.has(f.path))
        .map(async (f) => {
          loadedFonts.add(f.path);
          try {
            const face = new FontFace(fam(f.path), `url('/fonts/${f.path}'), url('/fonts/substituta/${f.path}')`, {
              weight: "100 900",
            });
            document.fonts.add(await face.load());
          } catch {
            /* fonte inválida: fica com a fonte da UI */
          }
        }),
    ).then(() => alive && setTick((t) => t + 1));
    return () => {
      alive = false;
    };
  }, [fonts]);
}

function FontPicker({
  fonts,
  value,
  fallback,
  disabled,
  onChange,
}: {
  fonts: FontInfo[];
  value?: string;
  fallback: string;
  disabled: boolean;
  onChange: (path: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [found, setFound] = useState<GoogleFamily[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open || q.trim().length < 2) {
      setFound([]);
      return;
    }
    let alive = true;
    const t = setTimeout(() => {
      api
        .googleFonts(q.trim())
        .then((r) => alive && setFound(r.families.slice(0, 12)))
        .catch(() => alive && setFound([]));
    }, 250);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [q, open]);
  const pickGoogle = async (family: string, weight: number) => {
    setBusy(`${family} ${weight}`);
    setErr(null);
    try {
      const r = await api.googleFontGet(family, weight);
      setFontList(r.fonts);
      onChange(r.path);
      setOpen(false);
      setQ("");
    } catch (e) {
      setErr(`Não consegui baixar ${family}: ${(e as Error).message}`);
    } finally {
      setBusy(null);
    }
  };
  useEffect(() => {
    if (!open) return;
    const close = (e: PointerEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    window.addEventListener("pointerdown", close);
    return () => window.removeEventListener("pointerdown", close);
  }, [open]);
  const cur = fonts.find((f) => f.path === value);
  return (
    <div ref={ref} className="relative min-w-0 flex-1">
      <button
        disabled={disabled}
        onClick={() => setOpen(!open)}
        className="flex h-8 w-full items-center justify-between gap-2 rounded-[6px] border border-border bg-bg px-2 text-left text-[13px] text-fg hover:border-muted disabled:opacity-50"
      >
        <span className="truncate" style={cur ? { fontFamily: fam(cur.path) } : undefined}>
          {cur ? cur.label : <span className="text-muted">Padrão · {fallback}</span>}
        </span>
        <ChevronDown className="size-3.5 shrink-0 text-muted" />
      </button>
      {open && (
        <ul className="absolute z-20 mt-1 max-h-80 w-full min-w-[260px] overflow-y-auto rounded-[6px] border border-border bg-surface py-1">
          <li className="px-2 pb-1">
            <input
              autoFocus
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Buscar no Google Fonts…"
              className="h-8 w-full rounded-[6px] border border-border bg-bg px-2 text-[12px] text-fg outline-none focus:border-muted"
            />
          </li>
          {found.map((g) => (
            <li key={g.family} className="px-2 py-1">
              <div className="truncate text-[13px] text-fg">
                {g.family} <span className="text-[11px] text-muted">· Google Fonts</span>
              </div>
              <div className="mt-0.5 flex flex-wrap gap-1">
                {g.weights.map((w) => (
                  <button
                    key={w}
                    disabled={!!busy}
                    onClick={() => void pickGoogle(g.family, w)}
                    className="h-6 rounded-[4px] border border-border px-1.5 text-[11px] text-muted hover:border-muted hover:text-fg disabled:opacity-50"
                  >
                    {busy === `${g.family} ${w}` ? "baixando…" : w}
                  </button>
                ))}
              </div>
            </li>
          ))}
          {err && <li className="px-2 py-1 text-[11px] text-red-400">{err}</li>}
          {found.length > 0 && <li className="mx-2 my-1 border-t border-border" />}
          <li>
            <button
              className={cn("block h-8 w-full px-2 text-left text-[12px] text-muted hover:bg-surface-2", !value && "text-fg")}
              onClick={() => {
                onChange(null);
                setOpen(false);
              }}
            >
              Padrão do estilo · {fallback}
            </button>
          </li>
          {fonts.map((f) => (
            <li key={f.path}>
              <button
                className={cn(
                  "block h-9 w-full truncate px-2 text-left text-[16px] text-fg hover:bg-surface-2",
                  f.path === value && "bg-surface-2 text-accent",
                )}
                style={{ fontFamily: fam(f.path) }}
                onClick={() => {
                  onChange(f.path);
                  setOpen(false);
                }}
              >
                {f.label}
              </button>
            </li>
          ))}
          <li className="border-t border-border px-2 pt-1.5 pb-1 text-[11px] leading-4 text-muted">
            Fonte do Google: busque acima, ela é baixada na hora. Fonte local (arquivo, ex.: a da marca): solte o .ttf
            em public/fonts e recarregue.
          </li>
        </ul>
      )}
    </div>
  );
}

function Chip({ on, disabled, onClick, children }: { on: boolean; disabled: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button
      disabled={disabled}
      onClick={onClick}
      aria-pressed={on}
      className={cn(
        "h-7 rounded-[6px] border px-2.5 text-[12px] transition-colors disabled:opacity-50",
        on ? "border-accent bg-surface-2 text-fg" : "border-border text-muted hover:text-fg",
      )}
    >
      {children}
    </button>
  );
}

export function Slider({
  label,
  value,
  min,
  max,
  step,
  fmt,
  disabled,
  onChange,
  onCommit,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  fmt: (v: number) => string;
  disabled: boolean;
  onChange: (v: number) => void;
  onCommit?: () => void;
}) {
  return (
    <label className="grid grid-cols-[88px_1fr_44px] items-center gap-2 text-[12px]">
      <span className="text-muted">{label}</span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(Number(e.target.value))}
        onPointerUp={onCommit}
        className="accent-[#F5A524]"
      />
      <span className="text-right text-fg tabular-nums">{fmt(value)}</span>
    </label>
  );
}

export function Segmented<T extends string>({
  value,
  options,
  disabled,
  onChange,
}: {
  value: T;
  options: { id: T; label: ReactNode; title?: string }[];
  disabled: boolean;
  onChange: (v: T) => void;
}) {
  return (
    <div className="flex h-7 overflow-hidden rounded-[6px] border border-border">
      {options.map((o, i) => (
        <button
          key={o.id}
          title={o.title}
          disabled={disabled}
          onClick={() => onChange(o.id)}
          className={cn(
            "flex flex-1 items-center justify-center px-2 text-[12px] disabled:opacity-50",
            i > 0 && "border-l border-border",
            value === o.id ? "bg-surface-2 text-fg" : "text-muted hover:text-fg",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

const ACCENT_SWATCHES = ["#ff7713", "#F5A524", "#FFFFFF", "#3FB0FF", "#FF4D6D", "#7CFF6B"];

/** Modos de mesclagem, nos nomes que editores de vídeo em português usam. */
const BLEND_OPTIONS: { id: BlendMode; label: string }[] = [
  { id: "normal", label: "Normal" },
  { id: "multiply", label: "Multiplicação" },
  { id: "screen", label: "Tela" },
  { id: "overlay", label: "Sobrepor" },
  { id: "soft-light", label: "Luz suave" },
  { id: "hard-light", label: "Luz forte" },
  { id: "color-dodge", label: "Subexposição de cor" },
  { id: "color-burn", label: "Superexposição de cor" },
  { id: "darken", label: "Escurecer" },
  { id: "lighten", label: "Clarear" },
  { id: "difference", label: "Diferença" },
  { id: "exclusion", label: "Exclusão" },
  { id: "hue", label: "Matiz" },
  { id: "saturation", label: "Saturação" },
  { id: "color", label: "Cor" },
  { id: "luminosity", label: "Luminosidade" },
];

function BlendSelect({ value, disabled, onChange }: { value?: BlendMode; disabled: boolean; onChange: (v: BlendMode | null) => void }) {
  return (
    <select
      value={value ?? "normal"}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value === "normal" ? null : (e.target.value as BlendMode))}
      className="h-7 w-full rounded-[6px] border border-border bg-bg px-1.5 text-[12px] text-fg hover:border-muted focus:border-accent focus:outline-none disabled:opacity-50"
    >
      {BLEND_OPTIONS.map((o) => (
        <option key={o.id} value={o.id}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

/** Bloco de tipografia (hook ou legenda): fontes, caixa alta e efeitos, só os que o estilo suporta. */
export function TypoBlock<L extends TextLook>({
  title,
  caps,
  look,
  fonts,
  accent,
  disabled,
  onChange,
  blendLabels,
}: {
  title?: string;
  /** Rótulos das duas partes que mesclam separadas (ex.: Palavras / Ênfase). */
  blendLabels: [string, string];
  caps: Caps;
  look: L;
  fonts: FontInfo[];
  accent: string;
  disabled: boolean;
  onChange: (patch: LookPatch<L>, commit?: boolean) => void;
}) {
  const up = look.uppercase ?? caps.def.uppercase;
  const shadow = look.shadow ?? caps.def.shadow;
  const stroke = look.stroke ?? caps.def.stroke;
  const glow = look.glow ?? caps.def.glow;
  const box = Boolean(look.box);
  const color = look.emphColor ?? accent;
  const set = (p: LookPatch<TextLook>, commit = true) => onChange(p as LookPatch<L>, commit);
  return (
    <div className="space-y-2">
      {title && <div className="text-[12px] text-muted">{title}</div>}
      <div className="flex items-center gap-2">
        {caps.fonts.length === 2 && <span className="w-12 shrink-0 text-[12px] text-muted">Base</span>}
        <FontPicker fonts={fonts} value={look.font} fallback={caps.fonts[0]} disabled={disabled} onChange={(v) => set({ font: v })} />
      </div>
      {caps.fonts.length === 2 && (
        <div className="flex items-center gap-2">
          <span className="w-12 shrink-0 text-[12px] text-muted">Ênfase</span>
          <FontPicker fonts={fonts} value={look.emphFont} fallback={caps.fonts[1]} disabled={disabled} onChange={(v) => set({ emphFont: v })} />
        </div>
      )}
      <div className="flex flex-wrap gap-1.5">
        <Chip on={up} disabled={disabled} onClick={() => set({ uppercase: !up })}>
          Caixa alta
        </Chip>
        <Chip on={shadow} disabled={disabled} onClick={() => set({ shadow: !shadow })}>
          Sombra
        </Chip>
        {caps.stroke && (
          <Chip on={stroke > 0} disabled={disabled} onClick={() => set({ stroke: stroke > 0 ? 0 : 3 })}>
            Contorno
          </Chip>
        )}
        <Chip on={glow} disabled={disabled} onClick={() => set({ glow: !glow })}>
          Brilho
        </Chip>
        {caps.box && (
          <Chip on={box} disabled={disabled} onClick={() => set({ box: !box })}>
            Fundo
          </Chip>
        )}
      </div>
      {caps.stroke && stroke > 0 && (
        <Slider label="Contorno" value={stroke} min={1} max={10} step={0.5} fmt={(v) => `${v} px`} disabled={disabled}
          onChange={(v) => set({ stroke: v }, false)} onCommit={() => set({}, true)} />
      )}
      {caps.box && box && (
        <Slider label="Opacidade" value={look.boxOpacity ?? 0.7} min={0.1} max={1} step={0.05} fmt={(v) => `${Math.round(v * 100)}%`}
          disabled={disabled} onChange={(v) => set({ boxOpacity: v }, false)} onCommit={() => set({}, true)} />
      )}
      <div className="grid grid-cols-[88px_1fr] items-center gap-2 text-[12px]">
        <span className="text-muted">Destaque</span>
        <div className="flex items-center gap-1.5">
          {ACCENT_SWATCHES.map((c) => (
            <button
              key={c}
              disabled={disabled}
              onClick={() => set({ emphColor: c.toLowerCase() === accent.toLowerCase() ? null : c })}
              aria-label={`Cor ${c}`}
              className={cn("size-5 rounded-[4px] border", color.toLowerCase() === c.toLowerCase() ? "border-fg" : "border-border")}
              style={{ background: c }}
            />
          ))}
          <input
            type="color"
            value={color}
            disabled={disabled}
            onChange={(e) => set({ emphColor: e.target.value }, false)}
            onBlur={() => set({}, true)}
            className="h-5 w-6 cursor-pointer border-0 bg-transparent p-0"
            aria-label="Outra cor"
          />
        </div>
      </div>
      <Row label={`Mesclar · ${blendLabels[0]}`}>
        <BlendSelect value={look.blend} disabled={disabled} onChange={(v) => set({ blend: v })} />
      </Row>
      <Row label={`Mesclar · ${blendLabels[1]}`}>
        <BlendSelect value={look.emphBlend} disabled={disabled} onChange={(v) => set({ emphBlend: v })} />
      </Row>
    </div>
  );
}

export type Positioning = "hook" | "captions" | "phrase" | null;

export interface TextHandlers {
  /** Prévia imediata; commit=true grava (com debounce) no plano. */
  onText: (patch: TextStylePatch, commit?: boolean) => void;
  /** Texto do pill (openingHook.label). */
  onLabel: (label: string) => void;
  /** Liga as guias de safe area e o arraste do hook ou da legenda no player. */
  onPositioning: (p: Positioning) => void;
}

/** Legenda padrão: base em % por estilo (sem hook na tela; com hook a composição sobe para 25%). */
export const CAPTION_DEFAULT_Y = 22;
const CAPTION_POS = new Set(["karaoke", "stacked", "simples", "serifada", "classica"]);
const CAPTION_WPL: Record<string, number> = { karaoke: 3, simples: 4, serifada: 4, classica: 4 };

/** Altura estimada dos blocos (em % de 1920) para a guia e o aviso de sobreposição. */
export const hookHeightPct = (lines: number, scale: number, pill: boolean) => (((pill ? 38 : 0) + lines * 66) * scale * 100) / 1920;
export const captionHeightPct = (captions: string, scale: number) =>
  ((captions === "stacked" ? 3 * 74 : 2 * 72) * scale * 100) / 1920;

const BG_SWATCHES = ["#0A0E16", "#FFFFFF", "#ff7713", "#F5A524", "#3FB0FF", "#FF4D6D"];
const TEXT_SWATCHES = ["#FFFFFF", "#0B0E14", "#ff7713", "#F5A524"];

function Swatches({ value, options, disabled, onPick }: { value?: string; options: string[]; disabled: boolean; onPick: (c: string | null) => void }) {
  return (
    <div className="flex items-center gap-1.5">
      <button
        disabled={disabled}
        onClick={() => onPick(null)}
        className={cn("h-5 rounded-[4px] border px-1 text-[11px]", !value ? "border-fg text-fg" : "border-border text-muted")}
      >
        Padrão
      </button>
      {options.map((c) => (
        <button
          key={c}
          disabled={disabled}
          onClick={() => onPick(c)}
          aria-label={`Cor ${c}`}
          className={cn("size-5 rounded-[4px] border", value?.toLowerCase() === c.toLowerCase() ? "border-fg" : "border-border")}
          style={{ background: c }}
        />
      ))}
      <input
        type="color"
        value={value ?? options[0]}
        disabled={disabled}
        onChange={(e) => onPick(e.target.value)}
        className="h-5 w-6 cursor-pointer border-0 bg-transparent p-0"
        aria-label="Outra cor"
      />
    </div>
  );
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[88px_1fr] items-center gap-2 text-[12px]">
      <span className="text-muted">{label}</span>
      {children}
    </div>
  );
}

function Collapsible({ title, summary, open, onToggle, children }: { title: string; summary: string; open: boolean; onToggle: () => void; children: ReactNode }) {
  return (
    <div className="rounded-[6px] border border-border">
      <button onClick={onToggle} className="flex h-8 w-full items-center justify-between px-3 text-[12px] text-fg" aria-expanded={open}>
        {title}
        <span className="flex items-center gap-2 text-muted">
          {open ? "arraste na prévia" : summary}
          <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} />
        </span>
      </button>
      {open && <div className="space-y-2.5 border-t border-border px-3 py-3">{children}</div>}
    </div>
  );
}

const ALIGN_OPTS = [
  { id: "left" as const, label: <AlignLeft className="size-3.5" />, title: "Esquerda" },
  { id: "center" as const, label: <AlignCenter className="size-3.5" />, title: "Centro" },
  { id: "right" as const, label: <AlignRight className="size-3.5" />, title: "Direita" },
];
/** Hook e frase: também justificado (cada linha ocupa a largura do bloco). */
export const ALIGN_OPTS_J = [...ALIGN_OPTS, { id: "justify" as const, label: <TextAlignJustify className="size-3.5" />, title: "Justificado" }];

export function PillEditor({
  clip,
  hook,
  fonts,
  disabled,
  setHook,
  onLabel,
}: {
  clip: Clip;
  hook: HookLook;
  fonts: FontInfo[];
  disabled: boolean;
  setHook: (p: LookPatch<HookLook>, commit?: boolean) => void;
  onLabel: (l: string) => void;
}) {
  const [text, setText] = useState(clip.hook_label ?? "");
  useEffect(() => setText(clip.hook_label ?? ""), [clip.id, clip.hook_label]);
  const show = hook.labelShow !== false && Boolean(clip.hook_label);
  const commitText = () => text.trim() !== (clip.hook_label ?? "") && onLabel(text.trim());
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <span className="text-[12px] text-muted">Pill do hook</span>
        <label className="flex cursor-pointer items-center gap-1.5 text-[12px] text-fg">
          <input
            type="checkbox"
            className="accent-[#F5A524]"
            checked={show}
            disabled={disabled || !clip.hook_label}
            onChange={(e) => setHook({ labelShow: e.target.checked ? null : false })}
          />
          Mostrar
        </label>
      </div>
      <input
        value={text}
        maxLength={48}
        disabled={disabled}
        placeholder="Texto do pill (ex.: IVP · CULTO 29/11)"
        onChange={(e) => setText(e.target.value)}
        onBlur={commitText}
        onKeyDown={(e) => e.key === "Enter" && commitText()}
        className="h-8 w-full rounded-[6px] border border-border bg-bg px-2 text-[12px] text-fg focus:border-accent focus:outline-none"
      />
      {show && (
        <>
          <Row label="Posição">
            <Segmented
              value={hook.labelPos ?? "above"}
              disabled={disabled}
              onChange={(v) => setHook({ labelPos: v === "above" ? null : v })}
              options={[
                { id: "above", label: "Acima do hook" },
                { id: "below", label: "Abaixo" },
              ]}
            />
          </Row>
          <Row label="Fonte">
            <div className="flex items-center gap-1.5">
              <FontPicker fonts={fonts} value={hook.labelFont} fallback="Poppins" disabled={disabled} onChange={(v) => setHook({ labelFont: v })} />
              <Chip on={hook.labelUppercase !== false} disabled={disabled} onClick={() => setHook({ labelUppercase: hook.labelUppercase === false ? null : false })}>
                AA
              </Chip>
            </div>
          </Row>
          <Row label="Fundo">
            <Swatches value={hook.labelBg} options={BG_SWATCHES} disabled={disabled} onPick={(c) => setHook({ labelBg: c })} />
          </Row>
          <Row label="Texto">
            <Swatches value={hook.labelColor} options={TEXT_SWATCHES} disabled={disabled} onPick={(c) => setHook({ labelColor: c })} />
          </Row>
        </>
      )}
    </div>
  );
}

const PHRASE_CAPS: Caps = {
  fonts: ["Poppins Black", "Poppins Black"],
  box: true,
  stroke: true,
  def: { uppercase: true, shadow: true, stroke: 0, glow: false },
};

/** Carrega a lista de fontes uma vez por sessão do painel (e de novo quando uma fonte do Google é baixada). */
let fontsCache: Promise<FontInfo[]> | null = null;
const fontListeners = new Set<(f: FontInfo[]) => void>();
function setFontList(list: FontInfo[]) {
  fontsCache = Promise.resolve(list);
  fontListeners.forEach((fn) => fn(list));
}
export function useFonts(): FontInfo[] {
  const [fonts, setFonts] = useState<FontInfo[]>([]);
  useEffect(() => {
    fontsCache ??= fetch("/api/fonts")
      .then((r) => r.json())
      .then((d) => (d.fonts ?? []) as FontInfo[])
      .catch(() => []);
    let alive = true;
    void fontsCache.then((f) => alive && setFonts(f));
    fontListeners.add(setFonts);
    return () => {
      alive = false;
      fontListeners.delete(setFonts);
    };
  }, []);
  useFontFaces(fonts);
  return fonts;
}

/** Bloco "Posição" recolhível: aberto, liga as guias e o arraste no player; fecha ao trocar de corte ou de aba. */
function usePositioning(clipId: string, handlers: TextHandlers) {
  const [open, setOpen] = useState<Positioning>(null);
  useEffect(() => handlers.onPositioning(open), [open]);
  useEffect(() => setOpen(null), [clipId]);
  useEffect(() => () => handlers.onPositioning(null), []);
  return [open, setOpen] as const;
}

export const isLocked = (clip: Clip, busy: boolean) => busy || isOut(clip.status) || clip.status === "renderizado" || !clip.dressed;

/** Aba Hook: tipografia, mesclagem, pill e posição do hook. */
export function HookTextPanel({ clip, ts, busy, handlers }: { clip: Clip; ts: TextStyle; busy: boolean; handlers: TextHandlers }) {
  const fonts = useFonts();
  const [open, setOpen] = usePositioning(clip.id, handlers);
  const locked = isLocked(clip, busy);
  const hookCaps = clip.hook_lines.length > 0 ? HOOK_CAPS[clip.style.headline] : undefined;
  const hook: HookLook = ts.hook ?? {};
  const accent = clip.style.accent || "#ff7713";
  const setHook = (p: LookPatch<HookLook>, commit = true) => handlers.onText({ hook: p }, commit);
  if (!hookCaps) return null;
  const y = hook.y ?? HOOK_DEFAULTS.y;
  return (
    <div className="space-y-5">
      {!clip.dressed && <p className="text-[12px] text-muted">Disponível depois do dress deste corte.</p>}
      <TypoBlock title="Letra" caps={hookCaps} look={hook} fonts={fonts} accent={accent} disabled={locked} onChange={setHook}
        blendLabels={["linhas", "destaque"]} />
      <Collapsible
        title="Posição e tempo"
        summary={`${Math.round(y)}% · ${hook.align ?? "center"}`}
        open={open === "hook"}
        onToggle={() => setOpen(open === "hook" ? null : "hook")}
      >
        <Row label="Âncora">
          <Segmented
            value={y < 25 ? "topo" : y < 52 ? "centro" : "base"}
            disabled={locked}
            onChange={(v) => setHook({ y: v === "topo" ? HOOK_DEFAULTS.y : v === "centro" ? 38 : 58 })}
            options={[
              { id: "topo", label: "Topo" },
              { id: "centro", label: "Centro" },
              { id: "base", label: "Base" },
            ]}
          />
        </Row>
        <Slider label="Vertical" value={y} min={SAFE_AREA.topPct} max={66} step={0.5} fmt={(v) => `${Math.round(v)}%`}
          disabled={locked} onChange={(v) => setHook({ y: v }, false)} onCommit={() => setHook({}, true)} />
        <Row label="Alinhar">
          <Segmented value={hook.align ?? "center"} disabled={locked} onChange={(v) => setHook({ align: v === "center" ? null : v })} options={ALIGN_OPTS_J} />
        </Row>
        <Slider label="Largura" value={hook.maxWidth ?? HOOK_DEFAULTS.maxWidth} min={40} max={HOOK_DEFAULTS.maxWidth} step={1}
          fmt={(v) => `${v}%`} disabled={locked} onChange={(v) => setHook({ maxWidth: v }, false)} onCommit={() => setHook({}, true)} />
        <Slider label="Tamanho" value={hook.scale ?? 1} min={0.6} max={1.6} step={0.05} fmt={(v) => `${Math.round(v * 100)}%`}
          disabled={locked} onChange={(v) => setHook({ scale: v }, false)} onCommit={() => setHook({}, true)} />
        <Slider label="Entra em" value={hook.startSec ?? 0} min={0} max={5} step={0.1} fmt={(v) => `${v.toFixed(1)} s`}
          disabled={locked} onChange={(v) => setHook({ startSec: v || null }, false)} onCommit={() => setHook({}, true)} />
        <Slider label="Sai em" value={hook.endSec ?? 4.2} min={1} max={12} step={0.1} fmt={(v) => `${v.toFixed(1)} s`}
          disabled={locked} onChange={(v) => setHook({ endSec: v }, false)} onCommit={() => setHook({}, true)} />
        <button
          disabled={locked}
          onClick={() => setHook({ y: null, align: null, maxWidth: null, scale: null, startSec: null, endSec: null })}
          className="flex items-center gap-1 text-[12px] text-muted hover:text-fg disabled:opacity-50"
        >
          <RotateCcw className="size-3" /> Posição padrão
        </button>
      </Collapsible>
      <PillEditor clip={clip} hook={hook} fonts={fonts} disabled={locked} setHook={setHook} onLabel={handlers.onLabel} />
    </div>
  );
}

/** Aba Legenda: tipografia, mesclagem e posição da legenda (com o aviso de sobreposição ao hook). */
export function CaptionTextPanel({ clip, ts, busy, handlers }: { clip: Clip; ts: TextStyle; busy: boolean; handlers: TextHandlers }) {
  const fonts = useFonts();
  const [open, setOpen] = usePositioning(clip.id, handlers);
  const locked = isLocked(clip, busy);
  const hookOn = clip.hook_lines.length > 0 && Boolean(HOOK_CAPS[clip.style.headline]);
  const capCaps = CAPTION_CAPS[clip.style.captions];
  const hook: HookLook = ts.hook ?? {};
  const cap: CaptionLook = ts.captions ?? {};
  const accent = clip.style.accent || "#ff7713";
  const setCap = (p: LookPatch<CaptionLook>, commit = true) => handlers.onText({ captions: p }, commit);
  if (!capCaps) return null;
  const y = hook.y ?? HOOK_DEFAULTS.y;
  const capY = cap.y ?? CAPTION_DEFAULT_Y;
  const pillOn = hook.labelShow !== false && Boolean(clip.hook_label);
  const hookBottom = y + hookHeightPct(clip.hook_lines.length, hook.scale ?? 1, pillOn);
  const capTop = 100 - (cap.y ?? (hookOn ? 25 : CAPTION_DEFAULT_Y)) - captionHeightPct(clip.style.captions, cap.scale ?? 1);
  const capBottomEdge = 100 - (cap.y ?? 25);
  const overlap = Boolean(hookOn && !hook.hideCaptions && CAPTION_POS.has(clip.style.captions) && capTop < hookBottom && capBottomEdge > y);
  const wpl = CAPTION_WPL[clip.style.captions];
  const hideDuringHook = Boolean(hook.hideCaptions);
  return (
    <div className="space-y-5">
      {!clip.dressed && <p className="text-[12px] text-muted">Disponível depois do dress deste corte.</p>}
      {hookOn && (
        <label className="flex cursor-pointer items-start gap-2 text-[12px] text-fg">
          <input
            type="checkbox"
            className="mt-0.5 accent-[#F5A524]"
            checked={hideDuringHook}
            disabled={locked}
            onChange={(e) => handlers.onText({ hook: { hideCaptions: e.target.checked ? true : null } })}
          />
          <span>
            Ocultar a legenda enquanto o hook está na tela
            <span className="block text-muted">Ela volta quando o hook sai ({(hook.endSec ?? 4.2).toFixed(1)} s).</span>
          </span>
        </label>
      )}
      <TypoBlock title="Letra" caps={capCaps} look={cap} fonts={fonts} accent={accent} disabled={locked} onChange={setCap}
        blendLabels={["palavras", "ênfase"]} />
      {CAPTION_POS.has(clip.style.captions) && (
        <Collapsible
          title="Posição"
          summary={`${Math.round(capY)}% da base · ${cap.align ?? "center"}`}
          open={open === "captions"}
          onToggle={() => setOpen(open === "captions" ? null : "captions")}
        >
          <Row label="Âncora">
            <Segmented
              value={capY < 30 ? "base" : capY < 52 ? "centro" : "topo"}
              disabled={locked}
              onChange={(v) => setCap({ y: v === "base" ? null : v === "centro" ? 42 : 66 })}
              options={[
                { id: "topo", label: "Topo" },
                { id: "centro", label: "Centro" },
                { id: "base", label: "Base" },
              ]}
            />
          </Row>
          <Slider label="Altura" value={capY} min={SAFE_AREA.bottomPct - 8} max={80} step={0.5} fmt={(v) => `${Math.round(v)}%`}
            disabled={locked} onChange={(v) => setCap({ y: v }, false)} onCommit={() => setCap({}, true)} />
          <Row label="Alinhar">
            <Segmented value={cap.align ?? "center"} disabled={locked} onChange={(v) => setCap({ align: v === "center" ? null : v })} options={ALIGN_OPTS} />
          </Row>
          <Slider label="Largura" value={cap.maxWidth ?? 86} min={40} max={86} step={1} fmt={(v) => `${v}%`}
            disabled={locked} onChange={(v) => setCap({ maxWidth: v }, false)} onCommit={() => setCap({}, true)} />
          <Slider label="Tamanho" value={cap.scale ?? 1} min={0.6} max={1.6} step={0.05} fmt={(v) => `${Math.round(v * 100)}%`}
            disabled={locked} onChange={(v) => setCap({ scale: v }, false)} onCommit={() => setCap({}, true)} />
          {wpl && (
            <Slider label="Palavras" value={cap.wordsPerLine ?? wpl} min={1} max={6} step={1} fmt={(v) => `${v}/tela`}
              disabled={locked} onChange={(v) => setCap({ wordsPerLine: v === wpl ? null : v }, false)} onCommit={() => setCap({}, true)} />
          )}
          <button
            disabled={locked}
            onClick={() => setCap({ y: null, align: null, maxWidth: null, scale: null, wordsPerLine: null })}
            className="flex items-center gap-1 text-[12px] text-muted hover:text-fg disabled:opacity-50"
          >
            <RotateCcw className="size-3" /> Posição padrão
          </button>
        </Collapsible>
      )}
      {overlap && (
        <p className="rounded-[6px] border border-accent/40 bg-accent/10 px-3 py-2 text-[12px] text-fg">
          A legenda encosta no hook enquanto ele está na tela. Suba o hook, desça a legenda ou reduza o tamanho.
        </p>
      )}
    </div>
  );
}

/** Frase em destaque: estilo das frases marcadas na transcrição (tecla F). */
export function PhraseTextPanel({ clip, ts, busy, handlers }: { clip: Clip; ts: TextStyle; busy: boolean; handlers: TextHandlers }) {
  const fonts = useFonts();
  const [open, setOpen] = usePositioning(clip.id, handlers);
  const locked = isLocked(clip, busy);
  const ph: PhraseLook = ts.phrase ?? {};
  const phY = ph.y ?? ts.captions?.y ?? CAPTION_DEFAULT_Y;
  const accent = clip.style.accent || "#ff7713";
  const setPh = (p: LookPatch<PhraseLook>, commit = true) => handlers.onText({ phrase: p }, commit);
  return (
    <div className="space-y-3">
      <p className="text-[12px] text-muted">
        Selecione uma frase na transcrição e aperte <kbd className="rounded-[3px] border border-border px-1 text-fg">F</kbd>. Ela sai da
        legenda normal e entra maior, com o visual abaixo. Vale para todas as frases marcadas deste corte.
      </p>
      <Collapsible
        title="Posição"
        summary={`${Math.round(phY)}% da base · ${ph.align ?? "center"}`}
        open={open === "phrase"}
        onToggle={() => setOpen(open === "phrase" ? null : "phrase")}
      >
        <Row label="Âncora">
          <Segmented
            value={phY < 30 ? "base" : phY < 52 ? "centro" : "topo"}
            disabled={locked}
            onChange={(v) => setPh({ y: v === "base" ? null : v === "centro" ? 42 : 66 })}
            options={[
              { id: "topo", label: "Topo" },
              { id: "centro", label: "Centro" },
              { id: "base", label: "Base" },
            ]}
          />
        </Row>
        <Slider label="Altura" value={phY} min={SAFE_AREA.bottomPct - 8} max={80} step={0.5}
          fmt={(v) => `${Math.round(v)}%`} disabled={locked} onChange={(v) => setPh({ y: v }, false)} onCommit={() => setPh({}, true)} />
        <Row label="Alinhar">
          <Segmented value={ph.align ?? "center"} disabled={locked} onChange={(v) => setPh({ align: v === "center" ? null : v })} options={ALIGN_OPTS_J} />
        </Row>
        <Slider label="Palavras/linha" value={ph.perLine ?? PHRASE_DEFAULTS.perLine} min={1} max={8} step={1}
          fmt={(v) => String(v)} disabled={locked}
          onChange={(v) => setPh({ perLine: v === PHRASE_DEFAULTS.perLine ? null : v }, false)} onCommit={() => setPh({}, true)} />
        <Slider label="Tamanho" value={ph.scale ?? PHRASE_DEFAULTS.scale} min={1} max={2.2} step={0.05}
          fmt={(v) => `${Math.round(v * 100)}%`} disabled={locked} onChange={(v) => setPh({ scale: v }, false)} onCommit={() => setPh({}, true)} />
        <button
          disabled={locked}
          onClick={() => setPh({ y: null, align: null, perLine: null, scale: null })}
          className="flex items-center gap-1 text-[12px] text-muted hover:text-fg disabled:opacity-50"
        >
          <RotateCcw className="size-3" /> Posição padrão
        </button>
      </Collapsible>
      <Row label="Cor">
        <Swatches value={ph.color} options={TEXT_SWATCHES} disabled={locked} onPick={(c) => setPh({ color: c })} />
      </Row>
      <TypoBlock caps={PHRASE_CAPS} look={ph} fonts={fonts} accent={accent} disabled={locked} onChange={setPh}
        blendLabels={["frase", "ênfase"]} />
    </div>
  );
}
