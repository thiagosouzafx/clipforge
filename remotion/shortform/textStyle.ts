import React, { createContext, useContext, useEffect, useState } from "react";
import { continueRender, delayRender } from "remotion";
import { fontSrc } from "../fontSrc";
import type { MotionSpec } from "./motion";

/**
 * Ajustes de tipografia do painel (presentation.textStyle → editData.hook.look / captionConfig.look).
 * Todo campo é opcional: ausente = visual atual do estilo escolhido (nada muda no que já foi aprovado).
 */
export interface TextLook {
  /** Caminho relativo a public/fonts (ex.: "poppins/Poppins-Black.ttf"). */
  font?: string;
  /** Fonte das palavras de ênfase (legenda) ou da linha de destaque (hook). */
  emphFont?: string;
  uppercase?: boolean;
  shadow?: boolean;
  /** Contorno em px (0 = sem contorno). */
  stroke?: number;
  glow?: boolean;
  box?: boolean;
  /** 0–1. */
  boxOpacity?: number;
  /** Cor da ênfase / linha de destaque. */
  emphColor?: string;
  /** Modo de mesclagem (mix-blend-mode) do texto base e da ênfase / linha de destaque. */
  blend?: BlendMode;
  emphBlend?: BlendMode;
}

export type BlendMode =
  | "normal" | "multiply" | "screen" | "overlay" | "darken" | "lighten" | "color-dodge" | "color-burn"
  | "hard-light" | "soft-light" | "difference" | "exclusion" | "hue" | "saturation" | "color" | "luminosity";

/** Frase em destaque (seleção na transcrição → "Frase"): estilo próprio, maior, com animação própria. */
export interface PhraseLook extends TextLook {
  /** Cor das palavras da frase (as com ênfase usam emphColor). */
  color?: string;
  /** Tamanho em relação à legenda normal (1 = igual). */
  scale?: number;
  /** Base do bloco, em % da altura (como a legenda). */
  y?: number;
  /** Legado (antes do motor de animação); vale só sem `motion`. */
  anim?: PhraseAnim;
  /** Animação granular (presets viram ajustes). */
  motion?: Partial<MotionSpec>;
  align?: "left" | "center" | "right" | "justify";
  /** Palavras por linha. */
  perLine?: number;
}

export type PhraseAnim = "palavra" | "subir" | "pop" | "fade" | "impacto";
export const PHRASE_DEFAULTS = { scale: 1.35, anim: "palavra" as PhraseAnim, color: "#FFFFFF", perLine: 3 };

/**
 * Camadas de mesclagem: com blend definido, o texto é desenhado duas vezes (uma camada para a parte base e outra
 * para a ênfase), cada uma com o próprio mix-blend-mode e a outra parte invisível no mesmo lugar. Mesclar no
 * elemento da palavra não funciona: o contêiner da legenda (z-index, transform) isola o grupo e a palavra só
 * mesclaria com o fundo transparente dele, não com o vídeo.
 */
export type BlendPart = "all" | "base" | "emph";
const BlendPartContext = createContext<BlendPart>("all");
export const useBlendPart = () => useContext(BlendPartContext);

export const BlendLayers: React.FC<{
  blend?: BlendMode;
  emphBlend?: BlendMode;
  zIndex: number;
  children: React.ReactNode;
}> = ({ blend, emphBlend, zIndex, children }) => {
  const b = blend && blend !== "normal" ? blend : undefined;
  const e = emphBlend && emphBlend !== "normal" ? emphBlend : undefined;
  if (!b && !e) return React.createElement(React.Fragment, null, children);
  const layer = (part: BlendPart, mode: BlendMode | undefined) =>
    React.createElement(
      "div",
      { key: part, style: { position: "absolute", inset: 0, pointerEvents: "none", zIndex, mixBlendMode: mode ?? "normal" } },
      React.createElement(BlendPartContext.Provider, { value: part }, children),
    );
  if (b === e) return layer("all", b);
  return React.createElement(React.Fragment, null, layer("base", b), layer("emph", e));
};

/** Esconde (sem tirar do layout) a parte que não é desta camada. */
export function partVisibility(part: BlendPart, emph: boolean): React.CSSProperties {
  if (part === "all") return {};
  return (part === "emph") === emph ? {} : { visibility: "hidden" };
}

/** Legenda: posição (y = distância da base, em % da altura), alinhamento, largura, escala e palavras por linha. */
export interface CaptionLook extends TextLook {
  y?: number;
  align?: "left" | "center" | "right";
  maxWidth?: number;
  scale?: number;
  wordsPerLine?: number;
}

export interface HookLook extends TextLook {
  /** justify: cada linha ocupa a largura do bloco (só com o motor de animação). */
  align?: "left" | "center" | "right" | "justify";
  /** Topo do bloco do hook, em % da altura. */
  y?: number;
  /** Largura máxima do bloco, em % da largura. */
  maxWidth?: number;
  scale?: number;
  /** Entrada (s) e saída (s) do hook na linha do tempo do corte. */
  startSec?: number;
  endSec?: number;
  /** Entrada antiga (cortes sem `motion`). */
  anim?: "subir" | "fade" | "pop" | "nenhuma";
  /** Animação granular do hook (entrada e saída, por linha, palavra, letra ou bloco). */
  motion?: Partial<MotionSpec>;
  /** Pill acima/abaixo do hook. */
  labelShow?: boolean;
  labelPos?: "above" | "below";
  labelBg?: string;
  labelColor?: string;
  labelFont?: string;
  labelUppercase?: boolean;
  /** Esconde a legenda (e as frases em destaque) enquanto o hook está na tela. Padrão: legenda aparece. */
  hideCaptions?: boolean;
}

/** Capa (thumbnail): campos ausentes herdam do hook. */
export interface CoverLook extends Omit<HookLook, "startSec" | "endSec" | "anim" | "motion"> {
  /** Zoom da imagem (1 = quadro do vídeo). */
  imgScale?: number;
  /** Deslocamento da imagem, em % do quadro. */
  imgX?: number;
  imgY?: number;
  /** Força do degradê de leitura (0 = sem, 1 = padrão). */
  shade?: number;
}

/** Safe area 9:16 (1080×1920): margens laterais e as faixas das interfaces sociais. */
export const SAFE_AREA = { topPct: 6.5, bottomPct: 18.5, sidePct: 8.3 };

export const HOOK_DEFAULTS = { y: 7, maxWidth: 88, scale: 1, align: "center" as const, anim: "subir" as const };

const slug = (p: string) => "cf-" + p.replace(/[^a-zA-Z0-9]+/g, "-").replace(/^-|-$/g, "").toLowerCase();

/** Nome da família CSS registrada para uma fonte de public/fonts, com fallback. */
export function fontFamilyFor(path: string | undefined, fallback: string): string {
  return path ? `'${slug(path)}', ${fallback}` : fallback;
}

const loaded = new Map<string, Promise<void>>();

function loadFont(path: string): Promise<void> {
  const hit = loaded.get(path);
  if (hit) return hit;
  const p = (async () => {
    if (typeof FontFace === "undefined" || typeof document === "undefined") return;
    const face = new FontFace(slug(path), fontSrc(path), { weight: "100 900" });
    try {
      document.fonts.add(await face.load());
    } catch (err) {
      console.warn(`[ClipForge Fonts] Falha ao carregar ${path}:`, err);
    }
  })();
  loaded.set(path, p);
  return p;
}

/** Carrega as fontes escolhidas no painel antes do frame (delayRender no render final). */
export function useLookFonts(paths: Array<string | undefined>): boolean {
  const list = Array.from(new Set(paths.filter((x): x is string => Boolean(x)))).sort();
  const key = list.join("|");
  const [readyKey, setReadyKey] = useState<string | null>(list.length ? null : "");
  useEffect(() => {
    if (!list.length) {
      setReadyKey("");
      return;
    }
    const handle = delayRender(`Fontes do painel: ${key}`);
    let alive = true;
    Promise.all(list.map(loadFont))
      .then(() => alive && setReadyKey(key))
      .finally(() => continueRender(handle));
    return () => {
      alive = false;
    };
  }, [key]);
  return readyKey === key;
}

/**
 * Caixa da legenda: base em % (padrão do estilo quando ausente), margens pela largura e alinhamento,
 * escala com origem na base (o texto cresce para cima, como hoje).
 */
export function captionBox(
  look: CaptionLook | undefined,
  bottomPct: number,
  side: number,
  extraTransform = "",
  width = 1080,
): React.CSSProperties {
  const align = look?.align ?? "center";
  let left = side;
  let right = side;
  if (look?.maxWidth !== undefined) {
    const w = Math.min((look.maxWidth / 100) * width, width - 2 * side);
    if (align === "center") left = right = (width - w) / 2;
    else if (align === "left") right = width - side - w;
    else left = width - side - w;
  }
  const scale = look?.scale ?? 1;
  const origin = align === "left" ? "0% 100%" : align === "right" ? "100% 100%" : "50% 100%";
  return {
    bottom: `${look?.y ?? bottomPct}%`,
    left,
    right,
    justifyContent: align === "left" ? "flex-start" : align === "right" ? "flex-end" : "center",
    textAlign: align,
    transform: `${extraTransform} ${scale !== 1 ? `scale(${scale})` : ""}`.trim() || undefined,
    transformOrigin: origin,
  };
}

/** Aplica o look sobre o estilo base de uma palavra/linha. Campos ausentes preservam o base. */
export function applyLook(
  base: React.CSSProperties,
  look: TextLook | undefined,
  opts: { emph?: boolean; glowColor?: string; allowBox?: boolean; part?: BlendPart } = {},
): React.CSSProperties {
  if (!look) return { ...base, ...partVisibility(opts.part ?? "all", Boolean(opts.emph)) };
  const out: React.CSSProperties = { ...base };
  const fallback = (base.fontFamily as string) || "sans-serif";
  const font = opts.emph && look.emphFont ? look.emphFont : look.font;
  if (font) {
    out.fontFamily = fontFamilyFor(font, fallback);
    // Fonte própria: o arquivo define o peso/itálico; não sintetiza negrito/itálico por cima.
    out.fontStyle = "normal";
  }
  if (look.uppercase !== undefined) out.textTransform = look.uppercase ? "uppercase" : "none";
  const shadows: string[] = [];
  if (look.glow) {
    const c = opts.glowColor || "#FFFFFF";
    shadows.push(`0 0 18px ${c}CC`, `0 0 42px ${c}88`);
  }
  if (look.shadow !== false && base.textShadow) shadows.push(String(base.textShadow));
  else if (look.shadow === true && !base.textShadow) shadows.push("0 4px 18px rgba(0,0,0,0.9)");
  out.textShadow = shadows.length ? shadows.join(", ") : "none";
  if (look.stroke !== undefined) {
    if (look.stroke > 0) {
      out.WebkitTextStroke = `${look.stroke}px rgba(8,10,16,0.95)`;
      out.paintOrder = "stroke fill";
    } else {
      out.WebkitTextStroke = "0px transparent";
    }
  }
  if (look.box && opts.allowBox !== false) {
    out.background = `rgba(10,12,18,${(look.boxOpacity ?? 0.7).toFixed(2)})`;
    out.padding = "2px 12px";
    out.borderRadius = 8;
    out.boxDecorationBreak = "clone";
    out.WebkitBoxDecorationBreak = "clone";
  }
  return { ...out, ...partVisibility(opts.part ?? "all", Boolean(opts.emph)) };
}
