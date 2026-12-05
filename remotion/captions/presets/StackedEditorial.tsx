import React from "react";
import { Easing, interpolate } from "remotion";
import { PencilOutline } from "../PencilOutline";
import { applyTextTransform } from "../measure";
import {
  type CaptionRendererProps,
  inkGradientStyle,
  resolveEmphasisPalette,
  resolvePresetFontSize,
  tokenElapsedFrames,
} from "./shared";

/**
 * Stacked Editorial:
 * combina conectivos leves menores em Poppins Regular, conteúdo principal em Poppins ExtraBold
 * com gradiente prateado diretamente no token, e ênfases curatoriais em Playfair Display Italic
 * com tinta laranja/cênica e contorno orgânico animado (PencilOutline).
 */
export const StackedEditorial: React.FC<CaptionRendererProps> = ({
  group,
  currentSeconds,
  fps,
  fontSize,
  config,
  aspectRatio,
}) => {
  const effectiveSize = resolvePresetFontSize(
    fontSize,
    aspectRatio,
    "stacked",
    config?.fontSize,
  );
  const textTransform = config?.textTransform ?? "none";
  const allowPencil = config?.showPencilOutline !== false;

  const firstEmphasisIdx = group.tokens.findIndex((t) => t.isEmphasis);
  let flatIdx = 0;

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: Math.round(effectiveSize * 0.1),
        textAlign: "center",
        filter: "drop-shadow(0 8px 24px rgba(0, 0, 0, 0.92))",
      }}
    >
      {group.lines.map((line, lineIdx) => (
        <div
          key={lineIdx}
          style={{
            display: "flex",
            flexWrap: "nowrap",
            justifyContent: "center",
            alignItems: "baseline",
            columnGap: Math.round(effectiveSize * 0.28),
            whiteSpace: "nowrap",
          }}
        >
          {line.map((token) => {
            const idx = flatIdx++;
            const isSegmentOnly = group.mode === "segment";
            const elapsed = tokenElapsedFrames(
              currentSeconds,
              isSegmentOnly ? group.displayStart : token.start,
              fps,
            );
            const isSpokenOrCurrent = isSegmentOnly || currentSeconds >= token.start;

            const reveal = isSegmentOnly
              ? interpolate(elapsed, [0, 6], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                  easing: Easing.out(Easing.cubic),
                })
              : interpolate(elapsed, [-1, 4], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                  easing: Easing.out(Easing.cubic),
                });

            const blurPx = isSpokenOrCurrent ? interpolate(reveal, [0, 1], [4, 0]) : 0;
            const yPx = isSpokenOrCurrent ? interpolate(reveal, [0, 1], [8, 0]) : 0;
            const opacity = isSpokenOrCurrent
              ? interpolate(reveal, [0, 1], [0.72, 1])
              : 0.64;

            const isHero = token.isEmphasis;
            const isConnective = !isHero && token.isConnective;
            const palette = isHero
              ? resolveEmphasisPalette(token.emphasisRole, config)
              : null;

            const showPencilHere =
              allowPencil && isHero && idx === firstEmphasisIdx && elapsed >= 0;

            const tokenFontFamily = isHero
              ? "'Playfair Display', Georgia, serif"
              : "'Poppins', sans-serif";
            const tokenFontStyle: "italic" | "normal" =
              isHero || isConnective ? "italic" : "normal";
            const tokenFontWeight = isHero ? 800 : isConnective ? 400 : 800;
            const tokenFontSize = isHero
              ? Math.round(effectiveSize * 1.24)
              : isConnective
                ? Math.round(effectiveSize * 0.74)
                : effectiveSize;

            const ink = palette
              ? inkGradientStyle(palette.top, palette.bottom)
              : isConnective
                ? {
                    display: "inline-block",
                    color: "#e2e8f0",
                  }
                : inkGradientStyle("#ffffff", "#cbd5e1");

            return (
              <span
                key={`${group.id}-${idx}`}
                style={{
                  position: "relative",
                  display: "inline-block",
                  opacity,
                  transform: `translateY(${yPx}px) scale(${isHero ? interpolate(reveal, [0, 1], [0.95, 1.04]) : 1})`,
                  filter: blurPx > 0.1 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
                  paddingInline: showPencilHere ? 10 : 0,
                  marginInline: showPencilHere ? 6 : 0,
                  zIndex: showPencilHere ? 2 : 1,
                }}
              >
                {showPencilHere && (
                  <PencilOutline
                    elapsedFrames={elapsed}
                    color={config?.outlineColor ?? palette?.solid ?? "#fb923c"}
                  />
                )}
                <span
                  style={{
                    fontFamily: tokenFontFamily,
                    fontStyle: tokenFontStyle,
                    fontWeight: tokenFontWeight,
                    fontSize: tokenFontSize,
                    lineHeight: 1.08,
                    letterSpacing: isHero
                      ? "-0.015em"
                      : isConnective
                        ? "0.01em"
                        : "-0.025em",
                    WebkitTextStroke: isConnective
                      ? "1px rgba(10, 14, 22, 0.55)"
                      : "2px rgba(10, 14, 22, 0.65)",
                    paintOrder: "stroke fill",
                    ...ink,
                  }}
                >
                  {applyTextTransform(token.text, textTransform)}
                </span>
              </span>
            );
          })}
        </div>
      ))}
    </div>
  );
};
