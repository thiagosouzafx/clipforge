import React from "react";
import { Easing, interpolate, spring } from "remotion";
import { applyTextTransform } from "../measure";
import {
  type CaptionRendererProps,
  inkGradientStyle,
  resolveEmphasisPalette,
  resolvePresetFontSize,
  tokenElapsedFrames,
} from "./shared";

/**
 * Karaoke Rise: entrada cinética palavra a palavra com deslocamento vertical elástico,
 * sem caixas retrôs de pílula, mantendo alinhamento estrito pela linha de base e sublinhado dinâmico.
 */
export const KaraokeRise: React.FC<CaptionRendererProps> = ({
  group,
  activeTokenIndex,
  currentSeconds,
  fps,
  fontSize,
  config,
  aspectRatio,
}) => {
  const effectiveSize = resolvePresetFontSize(
    fontSize,
    aspectRatio,
    "karaoke-rise",
    config?.fontSize,
  );
  const textTransform = config?.textTransform ?? "none";

  let flatIdx = 0;
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: Math.round(effectiveSize * 0.16),
        textAlign: "center",
        filter: "drop-shadow(0 6px 20px rgba(0, 0, 0, 0.92))",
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
            columnGap: Math.round(effectiveSize * 0.30),
            whiteSpace: "nowrap",
          }}
        >
          {line.map((token) => {
            const idx = flatIdx++;
            const isSegmentOnly = group.mode === "segment";
            const wordElapsed = Math.max(
              0,
              tokenElapsedFrames(
                currentSeconds,
                isSegmentOnly ? group.displayStart : token.start,
                fps,
              ),
            );
            const hasStarted = isSegmentOnly || currentSeconds >= token.start;
            const isCurrent = !isSegmentOnly && idx === activeTokenIndex;

            const pop = hasStarted
              ? spring({
                  frame: wordElapsed,
                  fps,
                  config: { damping: 14, stiffness: 260, mass: 0.65 },
                })
              : 0;

            const yOffset = interpolate(pop, [0, 1], [10, 0]);
            const palette = token.isEmphasis
              ? resolveEmphasisPalette(token.emphasisRole, config)
              : null;

            const baseScale = token.isEmphasis ? 1.1 : isCurrent ? 1.04 : 1.0;
            const animScale = interpolate(pop, [0, 1], [0.92, baseScale]);

            const underlineProgress =
              token.isEmphasis && hasStarted
                ? interpolate(wordElapsed, [0, 7], [0, 1], {
                    extrapolateLeft: "clamp",
                    extrapolateRight: "clamp",
                    easing: Easing.out(Easing.cubic),
                  })
                : 0;

            const textStyle: React.CSSProperties = !hasStarted
              ? {
                  display: "inline-block",
                  color: "rgba(248, 250, 252, 0.52)",
                }
              : palette
                ? inkGradientStyle(palette.top, palette.bottom)
                : isCurrent
                  ? inkGradientStyle("#ffffff", "#e2e8f0")
                  : {
                      display: "inline-block",
                      color: "#f8fafc",
                    };

            return (
              <span
                key={`${group.id}-${idx}`}
                style={{
                  position: "relative",
                  display: "inline-block",
                  transform: `translateY(${yOffset}px) scale(${animScale})`,
                  transformOrigin: "center bottom",
                  marginInline: token.isEmphasis ? Math.round(effectiveSize * 0.14) : 0,
                }}
              >
                <span
                  style={{
                    fontFamily: "'Poppins', sans-serif",
                    fontWeight: token.isEmphasis ? 900 : 800,
                    fontSize: token.isEmphasis
                      ? Math.round(effectiveSize * 1.06)
                      : effectiveSize,
                    lineHeight: 1.14,
                    letterSpacing: "-0.02em",
                    WebkitTextStroke: "2.4px rgba(8, 12, 20, 0.72)",
                    paintOrder: "stroke fill",
                    ...textStyle,
                  }}
                >
                  {applyTextTransform(token.text, textTransform)}
                </span>
                {palette && (
                  <span
                    style={{
                      position: "absolute",
                      left: "2%",
                      right: "2%",
                      bottom: -3,
                      height: 4,
                      borderRadius: 99,
                      background: `linear-gradient(90deg, ${palette.top}, ${palette.bottom})`,
                      transformOrigin: "left center",
                      transform: `scaleX(${underlineProgress})`,
                      boxShadow: `0 0 12px ${palette.glow}`,
                    }}
                  />
                )}
              </span>
            );
          })}
        </div>
      ))}
    </div>
  );
};
