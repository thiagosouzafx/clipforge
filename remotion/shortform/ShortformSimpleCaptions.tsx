import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { measureTextWidth } from "../captions/measure";
import type { ShortformWord } from "./types";
import { applyLook, captionBox, useBlendPart, type CaptionLook } from "./textStyle";

interface SimpleLine {
  words: ShortformWord[];
  startMs: number;
  endMs: number;
}

function buildLines(
  words: ShortformWord[],
  maxWidthPx: number,
  fontFamily: string,
  fontSize: number,
  fontWeight: number | string,
  perLine = 4,
): SimpleLine[] {
  const lines: SimpleLine[] = [];
  let cur: ShortformWord[] = [];
  let curText = "";

  const flush = () => {
    if (!cur.length) return;
    lines.push({ words: cur, startMs: cur[0].startMs, endMs: cur[cur.length - 1].endMs });
    cur = [];
    curText = "";
  };

  for (const w of words) {
    const cand = curText ? `${curText} ${w.text}` : w.text;
    const width = measureTextWidth(cand, { fontFamily, fontSize, fontWeight });
    if (cur.length > 0 && (cur.length >= perLine || width > maxWidthPx)) {
      flush();
    }
    cur.push(w);
    curText = cur.map((x) => x.text).join(" ");
    if (/[.,!?…]$/.test(w.text) || w.breakAfter) flush();
  }
  flush();

  for (let i = 0; i < lines.length - 1; i++) {
    const gap = lines[i + 1].startMs - lines[i].endMs;
    if (gap > 0 && gap < 380) lines[i].endMs = lines[i + 1].startMs;
  }
  return lines;
}

export const ShortformSimpleCaptions: React.FC<{
  words: ShortformWord[];
  variant: "simples" | "serifada" | "classica";
  accent?: string;
  bottomPct?: number;
  look?: CaptionLook;
}> = ({ words, variant, accent = "#ff7713", bottomPct = 24, look }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const nowMs = (frame / fps) * 1000;
  const part = useBlendPart();

  const spec =
    variant === "serifada"
      ? { fontFamily: "'Lora', Georgia, serif", fontSize: 54, fontWeight: 700, fontStyle: "italic" as const }
      : variant === "classica"
      ? { fontFamily: "'Inter', sans-serif", fontSize: 48, fontWeight: 600, fontStyle: "normal" as const }
      : { fontFamily: "'Poppins', sans-serif", fontSize: 54, fontWeight: 700, fontStyle: "normal" as const };

  const lines = React.useMemo(
    () => buildLines(words, 880, spec.fontFamily, spec.fontSize, spec.fontWeight, look?.wordsPerLine ?? 4),
    [words, spec.fontFamily, spec.fontSize, spec.fontWeight, look?.wordsPerLine],
  );

  const active = lines.find((ln) => nowMs >= ln.startMs && nowMs <= ln.endMs);
  if (!active) return null;

  const p = interpolate(nowMs - active.startMs, [0, 120], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  return (
    <div
      style={{
        position: "absolute",
        left: 80,
        right: 80,
        bottom: `${bottomPct}%`,
        display: "flex",
        flexWrap: "wrap",
        justifyContent: "center",
        alignItems: "baseline",
        gap: "8px 14px",
        pointerEvents: "none",
        zIndex: 55,
        opacity: p,
        transform: `translateY(${((1 - p) * 10).toFixed(1)}px)`,
        ...(look ? captionBox(look, bottomPct, 80, `translateY(${((1 - p) * 10).toFixed(1)}px)`) : {}),
      }}
    >
      {active.words.map((w, i) => {
        const spoken = nowMs >= w.startMs;
        const emphasized = Boolean(w.emphasized);
        return (
          <span
            key={i}
            style={applyLook({
              fontFamily: spec.fontFamily,
              fontSize: emphasized ? Math.round(spec.fontSize * 1.1) : spec.fontSize,
              fontWeight: emphasized ? 900 : spec.fontWeight,
              fontStyle: emphasized && variant !== "classica" ? "italic" : spec.fontStyle,
              textTransform: variant === "classica" ? "uppercase" : "none",
              letterSpacing: variant === "classica" ? 1.6 : 0,
              color: emphasized ? accent : spoken ? "#FFFFFF" : "rgba(255,255,255,0.72)",
              textShadow:
                variant === "simples" && spoken && emphasized
                  ? `0 4px 18px ${accent}66, 0 3px 14px rgba(0,0,0,0.92)`
                  : "0 3px 16px rgba(0,0,0,0.92)",
              lineHeight: 1.16,
            }, look, { emph: emphasized, glowColor: emphasized ? accent : "#FFFFFF", part })}
          >
            {w.text}
          </span>
        );
      })}
    </div>
  );
};
