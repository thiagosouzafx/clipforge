import React from "react";
import { applyLook, useBlendPart, type TextLook } from "./textStyle";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import type { ShortformWord } from "./types";

interface ScatterPair {
  words: ShortformWord[];
  startMs: number;
  endMs: number;
  slot: { leftPct: number; topPct: number; rotDeg: number };
}

const SLOTS = [
  { leftPct: 12, topPct: 68, rotDeg: -2.2 },
  { leftPct: 48, topPct: 72, rotDeg: 1.8 },
  { leftPct: 16, topPct: 76, rotDeg: 1.2 },
  { leftPct: 50, topPct: 66, rotDeg: -1.6 },
];

function groupScatter(words: ShortformWord[]): ScatterPair[] {
  const out: ScatterPair[] = [];
  for (let i = 0; i < words.length; ) {
    // Par de palavras; quebra antes de uma frase em destaque (breakAfter) para não juntar o antes e o depois.
    const pair = words[i].breakAfter ? words.slice(i, i + 1) : words.slice(i, i + 2);
    i += pair.length;
    if (!pair.length) continue;
    const startMs = pair[0].startMs;
    const nextMs = words[i]?.startMs;
    const endMs = nextMs
      ? Math.max(pair[pair.length - 1].endMs, Math.min(nextMs + 120, startMs + 2200))
      : pair[pair.length - 1].endMs + 450;
    out.push({ words: pair, startMs, endMs, slot: SLOTS[out.length % SLOTS.length] });
  }
  return out;
}

export const ShortformScatterCaptions: React.FC<{
  words: ShortformWord[];
  accent?: string;
  look?: TextLook;
}> = ({ words, accent = "#ff7713", look }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const nowMs = (frame / fps) * 1000;
  const part = useBlendPart();
  const pairs = React.useMemo(() => groupScatter(words), [words]);

  return (
    <>
      {pairs.map((pair, idx) => {
        if (nowMs < pair.startMs || nowMs > pair.endMs) return null;
        const ageMs = nowMs - pair.startMs;
        const remMs = pair.endMs - nowMs;
        const enterOp = interpolate(ageMs, [0, 140], [0, 1], { extrapolateRight: "clamp" });
        const exitOp = interpolate(remMs, [0, 180], [0, 1], { extrapolateRight: "clamp" });
        const scale = interpolate(ageMs, [0, 180], [0.92, 1], {
          extrapolateRight: "clamp",
          easing: Easing.out(Easing.cubic),
        });
        return (
          <div
            key={idx}
            style={{
              position: "absolute",
              left: `${pair.slot.leftPct}%`,
              top: `${pair.slot.topPct}%`,
              transform: `rotate(${pair.slot.rotDeg}deg) scale(${scale.toFixed(3)})`,
              opacity: Math.min(enterOp, exitOp),
              pointerEvents: "none",
              zIndex: 55,
              display: "flex",
              gap: 14,
              alignItems: "baseline",
              textShadow: look?.shadow === false ? "none" : "0 4px 18px rgba(0,0,0,0.88)",
            }}
          >
            {pair.words.map((w, wi) => (
              <span
                key={wi}
                style={applyLook(
                  {
                    fontFamily: "'Lora', Georgia, serif",
                    fontStyle: w.emphasized ? "italic" : wi % 2 === 1 ? "italic" : "normal",
                    fontWeight: w.emphasized ? 700 : 600,
                    fontSize: w.emphasized ? 62 : 52,
                    color: w.emphasized ? accent : "#F7F4ED",
                    lineHeight: 1.08,
                  },
                  look && { ...look, shadow: undefined },
                  { emph: Boolean(w.emphasized), glowColor: w.emphasized ? accent : "#FFFFFF", part },
                )}
              >
                {w.text}
              </span>
            ))}
          </div>
        );
      })}
    </>
  );
};
