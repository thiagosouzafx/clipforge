export interface TextMeasureStyle {
  fontFamily: string;
  fontSize: number;
  fontWeight: number | string;
  fontStyle?: "normal" | "italic";
  letterSpacing?: number;
  textTransform?: "none" | "uppercase";
}

let cachedContext: CanvasRenderingContext2D | null | undefined;

function getMeasureContext(): CanvasRenderingContext2D | null {
  if (cachedContext !== undefined) {
    return cachedContext;
  }
  if (typeof document === "undefined") {
    cachedContext = null;
    return null;
  }
  const canvas = document.createElement("canvas");
  cachedContext = canvas.getContext("2d");
  return cachedContext;
}

export function applyTextTransform(
  text: string,
  transform?: "none" | "uppercase",
): string {
  return transform === "uppercase" ? text.toUpperCase() : text;
}

/** Mede em pixels a largura real renderizada usando Canvas2D (com letter-spacing explícito). */
export function measureTextWidth(text: string, style: TextMeasureStyle): number {
  const display = applyTextTransform(text, style.textTransform);
  if (!display) {
    return 0;
  }
  const tracking = style.letterSpacing ?? 0;
  const ctx = getMeasureContext();
  if (!ctx) {
    // Fallback determinístico caso executado fora do DOM (ex.: testes Node puros).
    const avgGlyphRatio = style.textTransform === "uppercase" ? 0.62 : 0.54;
    return (
      display.length * style.fontSize * avgGlyphRatio +
      Math.max(0, display.length - 1) * tracking
    );
  }
  const fontStyle = style.fontStyle ?? "normal";
  ctx.font = `${fontStyle} ${style.fontWeight} ${style.fontSize}px ${style.fontFamily}`;
  const rawWidth = ctx.measureText(display).width;
  return rawWidth + Math.max(0, display.length - 1) * tracking;
}
