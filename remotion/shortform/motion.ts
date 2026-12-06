import type React from "react";
import { Easing } from "remotion";

/**
 * Motor de animação de texto (frase em destaque e hook). Uma especificação só, usada no render, na prévia ao vivo
 * do player e na miniatura do painel: o que se ajusta no inspector é exatamente o que sai no vídeo.
 *
 * Modelo: cada "unidade" (letra, palavra, linha ou bloco) entra vindo de um estado (from) até o repouso e sai do
 * repouso até outro estado (to). Repouso = sem deslocamento, escala 1, opacidade 1, sem desfoque.
 */

export type MotionUnit = "letra" | "palavra" | "linha" | "bloco";
export type MotionCurve = "suave" | "expo" | "preciso" | "ressalto" | "inout" | "linear";

/** Estado fora do repouso. y é em px (ou % da própria altura, com máscara). */
export interface MotionState {
  x?: number;
  y?: number;
  /** 1 = tamanho normal. */
  scale?: number;
  rot?: number;
  /** 0–1. */
  opacity?: number;
  /** px. */
  blur?: number;
  /** Espaçamento extra entre letras, em em. */
  track?: number;
}

export interface MotionPhase {
  /** ms. 0 = corte seco. */
  dur: number;
  curve: MotionCurve;
  /** De onde vem (entrada) ou para onde vai (saída). */
  state: MotionState;
  /** ms entre uma unidade e a próxima. */
  stagger: number;
  /** A unidade nasce/some atrás de uma linha (recorte): o y passa a ser % da altura dela. */
  mask?: boolean;
}

export interface MotionSpec {
  /** Preset de origem (para mostrar no painel; "custom" quando ajustado à mão). */
  preset?: string;
  unit: MotionUnit;
  /** Frase: "fala" = cada unidade entra quando é dita; "ritmo" = intervalo fixo. O hook sempre usa ritmo. */
  sync?: "fala" | "ritmo";
  in: MotionPhase;
  out: MotionPhase;
}

/** Curvas como bezier (mesmas na prévia e no render). A saída usa o espelho (acelera para sair). */
export const CURVES: Record<MotionCurve, { label: string; bz: [number, number, number, number] }> = {
  suave: { label: "Suave", bz: [0.33, 1, 0.68, 1] },
  expo: { label: "Expo", bz: [0.16, 1, 0.3, 1] },
  preciso: { label: "Preciso", bz: [0.22, 1, 0.36, 1] },
  ressalto: { label: "Ressalto", bz: [0.34, 1.56, 0.64, 1] },
  inout: { label: "Entra e sai", bz: [0.65, 0, 0.35, 1] },
  linear: { label: "Linear", bz: [0, 0, 1, 1] },
};

const easeCache = new Map<string, (t: number) => number>();
function ease(curve: MotionCurve, out: boolean): (t: number) => number {
  const key = `${curve}${out ? "o" : "i"}`;
  const hit = easeCache.get(key);
  if (hit) return hit;
  const [x1, y1, x2, y2] = (CURVES[curve] ?? CURVES.suave).bz;
  const fn = out ? Easing.bezier(1 - x2, 1 - y2, 1 - x1, 1 - y1) : Easing.bezier(x1, y1, x2, y2);
  easeCache.set(key, fn);
  return fn;
}

const REST: Required<MotionState> = { x: 0, y: 0, scale: 1, rot: 0, opacity: 1, blur: 0, track: 0 };
const full = (s: MotionState): Required<MotionState> => ({ ...REST, ...s });
const mix = (a: number, b: number, k: number) => a + (b - a) * k;
const clamp01 = (v: number) => Math.max(0, Math.min(1, v));

/**
 * Estado de uma unidade no instante `t` (s), sabendo quando a entrada dela começa e quando a saída começa.
 * Antes da entrada: estado "from". Depois da saída: estado "to".
 */
export function unitState(spec: MotionSpec, t: number, inStart: number, outStart: number): Required<MotionState> {
  const inAt = (tt: number): Required<MotionState> => {
    const from = full(spec.in.state);
    if (tt < inStart) return from;
    const d = Math.max(0.001, spec.in.dur / 1000);
    const k = spec.in.dur <= 0 ? 1 : ease(spec.in.curve, false)(Math.min(1, (tt - inStart) / d));
    return {
      x: mix(from.x, 0, k),
      y: mix(from.y, 0, k),
      scale: mix(from.scale, 1, k),
      rot: mix(from.rot, 0, k),
      opacity: clamp01(mix(from.opacity, 1, k)),
      blur: Math.max(0, mix(from.blur, 0, k)),
      track: mix(from.track, 0, k),
    };
  };
  if (t < outStart) return inAt(t);
  // A saída parte de onde a entrada estava (sem pulo quando a entrada ainda não tinha terminado).
  const a = inAt(outStart);
  const out = spec.out;
  const d = Math.max(0.001, out.dur / 1000);
  const k = out.dur <= 0 ? 1 : ease(out.curve, true)(Math.min(1, (t - outStart) / d));
  const to = { ...a, ...out.state } as Required<MotionState>;
  return {
    x: mix(a.x, to.x, k),
    y: mix(a.y, to.y, k),
    scale: mix(a.scale, to.scale, k),
    rot: mix(a.rot, to.rot, k),
    opacity: clamp01(mix(a.opacity, to.opacity, k)),
    blur: Math.max(0, mix(a.blur, to.blur, k)),
    track: mix(a.track, to.track, k),
  };
}

/** Estado do bloco inteiro (para o que anda junto com ele, como o pill do hook). */
export function blockState(spec: MotionSpec, t: number, blockStart: number, blockEnd: number): Required<MotionState> {
  return unitState(spec, t, blockStart, Math.max(blockStart, blockEnd - spec.out.dur / 1000));
}

/** CSS do estado. Com máscara, y é % da altura da unidade (some atrás da borda do recorte). */
export function stateStyle(s: Required<MotionState>, mask: boolean): React.CSSProperties {
  const parts: string[] = [];
  if (s.x || s.y) parts.push(`translate(${s.x.toFixed(1)}px, ${mask ? `${s.y.toFixed(1)}%` : `${s.y.toFixed(1)}px`})`);
  if (s.scale !== 1) parts.push(`scale(${s.scale.toFixed(4)})`);
  if (s.rot) parts.push(`rotate(${s.rot.toFixed(2)}deg)`);
  return {
    display: "inline-block",
    opacity: s.opacity,
    transform: parts.length ? parts.join(" ") : undefined,
    filter: s.blur > 0.05 ? `blur(${s.blur.toFixed(2)}px)` : undefined,
    letterSpacing: s.track ? `${s.track.toFixed(3)}em` : undefined,
    willChange: "transform, opacity",
  };
}

/** Recorte da máscara: a unidade sobe de trás de uma borda invisível. */
export const MASK_STYLE: React.CSSProperties = {
  display: "inline-block",
  overflow: "hidden",
  verticalAlign: "bottom",
  // Folga para acentos e descendentes não serem cortados no repouso.
  padding: "0.08em 0.04em 0.12em",
  margin: "-0.08em -0.04em -0.12em",
};

const phase = (p: Partial<MotionPhase> & Pick<MotionPhase, "state">): MotionPhase => ({
  dur: 450,
  curve: "expo",
  stagger: 60,
  ...p,
});

/**
 * Presets: pontos de partida. Escolher um preset grava a especificação inteira; qualquer ajuste depois vira
 * "custom" a partir dele. Nomes descrevem o movimento, não o efeito de marketing.
 */
export const MOTION_PRESETS: Array<{ id: string; label: string; hint: string; spec: MotionSpec }> = [
  {
    id: "subida",
    label: "Subida",
    hint: "Cada palavra sobe curta e assenta, quando é dita",
    spec: {
      unit: "palavra",
      sync: "fala",
      in: phase({ dur: 520, curve: "expo", state: { y: 38, opacity: 0 } }),
      out: phase({ dur: 260, curve: "suave", stagger: 0, state: { opacity: 0, y: -12 } }),
    },
  },
  {
    id: "mascara",
    label: "Máscara",
    hint: "A linha nasce de trás de uma borda, como um título de cinema",
    spec: {
      unit: "linha",
      sync: "ritmo",
      in: phase({ dur: 700, curve: "preciso", stagger: 90, mask: true, state: { y: 105 } }),
      out: phase({ dur: 380, curve: "preciso", stagger: 50, mask: true, state: { y: -105 } }),
    },
  },
  {
    id: "foco",
    label: "Foco",
    hint: "Entra desfocada e ganha nitidez, levemente maior",
    spec: {
      unit: "palavra",
      sync: "fala",
      in: phase({ dur: 600, curve: "suave", state: { blur: 14, opacity: 0, scale: 1.08 } }),
      out: phase({ dur: 320, curve: "suave", stagger: 0, state: { blur: 10, opacity: 0 } }),
    },
  },
  {
    id: "abertura",
    label: "Abertura",
    hint: "O bloco entra com as letras afastadas e fecha o espaçamento",
    spec: {
      unit: "bloco",
      sync: "ritmo",
      in: phase({ dur: 900, curve: "expo", state: { track: 0.35, opacity: 0, blur: 6 } }),
      out: phase({ dur: 300, curve: "suave", stagger: 0, state: { opacity: 0, blur: 6 } }),
    },
  },
  {
    id: "batida",
    label: "Batida",
    hint: "Cada palavra chega grande e assenta rápido, no ritmo da fala",
    spec: {
      unit: "palavra",
      sync: "fala",
      in: phase({ dur: 300, curve: "expo", state: { scale: 1.6, opacity: 0 } }),
      out: phase({ dur: 220, curve: "suave", stagger: 0, state: { scale: 0.92, opacity: 0 } }),
    },
  },
  {
    id: "lateral",
    label: "Lateral",
    hint: "As linhas deslizam da esquerda em sequência",
    spec: {
      unit: "linha",
      sync: "ritmo",
      in: phase({ dur: 650, curve: "expo", stagger: 110, state: { x: -70, opacity: 0 } }),
      out: phase({ dur: 300, curve: "suave", stagger: 40, state: { x: 40, opacity: 0 } }),
    },
  },
  {
    id: "letras",
    label: "Letra a letra",
    hint: "As letras sobem em onda curta",
    spec: {
      unit: "letra",
      sync: "ritmo",
      in: phase({ dur: 420, curve: "expo", stagger: 22, mask: true, state: { y: 100 } }),
      out: phase({ dur: 260, curve: "suave", stagger: 8, state: { opacity: 0 } }),
    },
  },
  {
    id: "seco",
    label: "Seco",
    hint: "Sem animação: aparece e some no corte",
    spec: {
      unit: "bloco",
      sync: "ritmo",
      in: phase({ dur: 0, curve: "linear", stagger: 0, state: {} }),
      out: phase({ dur: 0, curve: "linear", stagger: 0, state: {} }),
    },
  },
];

export const presetSpec = (id: string): MotionSpec => {
  const p = MOTION_PRESETS.find((x) => x.id === id) ?? MOTION_PRESETS[0];
  return JSON.parse(JSON.stringify({ ...p.spec, preset: p.id })) as MotionSpec;
};

/** Frase sem motion salvo usa o preset equivalente à animação antiga. Hook sem motion mantém a entrada antiga. */
export const DEFAULT_PHRASE_MOTION = "subida";
export const LEGACY_PHRASE_PRESET: Record<string, string> = {
  palavra: "batida",
  subir: "subida",
  pop: "batida",
  fade: "foco",
  impacto: "batida",
};
export const DEFAULT_HOOK_MOTION = "mascara";

/** Normaliza uma especificação vinda do JSON (campos faltando = preset de origem ou padrão). */
export function normalizeMotion(m: Partial<MotionSpec> | undefined, fallback: string): MotionSpec {
  const base = presetSpec(m?.preset && m.preset !== "custom" ? m.preset : fallback);
  if (!m) return base;
  return {
    preset: m.preset ?? base.preset,
    unit: m.unit ?? base.unit,
    sync: m.sync ?? base.sync,
    in: { ...base.in, ...(m.in ?? {}), state: { ...(m.in?.state ?? base.in.state) } },
    out: { ...base.out, ...(m.out ?? {}), state: { ...(m.out?.state ?? base.out.state) } },
  };
}

/** Unidades de texto com o instante de entrada de cada uma. */
export interface MotionWord {
  text: string;
  /** s; usado quando sync = "fala". */
  start?: number;
}

/**
 * Agenda as unidades de um bloco de linhas: quando cada uma entra e sai.
 * blockStart/blockEnd: quando o bloco aparece e quando a saída precisa terminar.
 */
export function scheduleUnits(
  spec: MotionSpec,
  lines: MotionWord[][],
  blockStart: number,
  blockEnd: number,
): { line: number; word: number; char: number; inStart: number; outStart: number }[] {
  type U = { line: number; word: number; char: number; spoken: number };
  const units: U[] = [];
  lines.forEach((ln, li) => {
    if (spec.unit === "linha") units.push({ line: li, word: -1, char: -1, spoken: ln[0]?.start ?? blockStart });
    else
      ln.forEach((w, wi) => {
        if (spec.unit === "palavra") units.push({ line: li, word: wi, char: -1, spoken: w.start ?? blockStart });
        else if (spec.unit === "letra")
          Array.from(w.text).forEach((_, ci) => units.push({ line: li, word: wi, char: ci, spoken: w.start ?? blockStart }));
      });
  });
  if (spec.unit === "bloco") units.push({ line: -1, word: -1, char: -1, spoken: blockStart });
  const n = units.length;
  const inSt = spec.in.stagger / 1000;
  const outSt = spec.out.stagger / 1000;
  const outDur = spec.out.dur / 1000;
  const speech = spec.sync === "fala" && spec.unit !== "bloco";
  // Letra na fala: a palavra entra quando é dita e as letras dela em onda (stagger) a partir dali.
  let charIdx = 0;
  let lastWord = "";
  return units.map((u, i) => {
    let inStart: number;
    if (speech) {
      const wk = `${u.line}:${u.word}`;
      if (wk !== lastWord) {
        lastWord = wk;
        charIdx = 0;
      }
      inStart = Math.max(blockStart, u.spoken) + (u.char >= 0 ? charIdx++ * inSt : 0);
    } else inStart = blockStart + i * inSt;
    const outStart = blockEnd - outDur - (n - 1 - i) * outSt;
    return { line: u.line, word: u.word, char: u.char, inStart, outStart: Math.max(inStart, outStart) };
  });
}
