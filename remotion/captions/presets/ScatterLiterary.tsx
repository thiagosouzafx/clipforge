import React from "react";
import { Easing, interpolate, spring } from "remotion";
import { applyTextTransform } from "../measure";
import {
  type CaptionRendererProps,
  resolveEmphasisPalette,
  resolvePresetFontSize,
  tokenElapsedFrames,
} from "./shared";

/**
 * Scatter Literary: serifa literária em Lora com cadência orgânica determinística e destaque
 * cromático/cinético nas marcações editoriais sem jamais esmagar o espaçamento das palavras vizinhas.
 */
export const ScatterLiterary: React.FC<CaptionRendererProps> = ({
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
    "scatter",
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
        gap: Math.round(effectiveSize * 0.24),
        textAlign: "center",
        filter: "drop-shadow(0 6px 20px rgba(0, 0, 0, 0.94))",
      }}
    >
      {group.lines.map((line, lineIdx) => {
        const lineDrift = lineIdx % 2 === 0 ? -10 : 10;
        return (
          <div
            key={lineIdx}
            style={{
              display: "flex",
              flexWrap: "nowrap",
              justifyContent: "center",
              alignItems: "baseline",
              columnGap: Math.round(effectiveSize * 0.34),
              transform: `translateX(${lineDrift}px)`,
              whiteSpace: "nowrap",
            }}
          >
            {line.map((token) => {
              const idx = flatIdx++;
              const isSegmentOnly = group.mode === "segment";
              const isActiveOrPast = isSegmentOnly || idx <= activeTokenIndex;
              const isCurrent = !isSegmentOnly && idx === activeTokenIndex;

              const elapsed = Math.max(
                0,
                tokenElapsedFrames(
                  currentSeconds,
                  isSegmentOnly ? group.displayStart : token.start,
                  fps,
                ),
              );

              const seed = token.segmentId * 31 + token.wordIndex * 17 + idx;
              const jitterY = Math.sin(seed * 12.9898) * 3.0;

              const reveal = isActiveOrPast
                ? interpolate(elapsed, [0, 6], [0, 1], {
                    extrapolateLeft: "clamp",
                    extrapolateRight: "clamp",
                    easing: Easing.out(Easing.cubic),
                  })
                : 0;

              const heroPop =
                token.isEmphasis && isActiveOrPast
                  ? spring({
                      frame: elapsed,
                      fps,
                      config: { damping: 13, stiffness: 220, mass: 0.7 },
                    })
                  : 0;

              const blurPx =
                token.isEmphasis && isActiveOrPast
                  ? interpolate(reveal, [0, 1], [8, 0])
                  : 0;

              const scale = token.isEmphasis
                ? interpolate(heroPop, [0, 1], [0.92, 1.08])
                : isCurrent
                  ? 1.03
                  : 1.0;

              const palette = token.isEmphasis
                ? resolveEmphasisPalette(token.emphasisRole, config)
                : null;

              const color = palette
                ? isActiveOrPast
                  ? palette.top
                  : "rgba(254, 215, 170, 0.65)"
                : isActiveOrPast
                  ? "#faf7f0"
                  : "rgba(250, 247, 240, 0.56)";

              return (
                <span
                  key={`${group.id}-${idx}`}
                  style={{
                    display: "inline-block",
                    fontFamily: "'Lora', Georgia, serif",
                    fontStyle: token.isEmphasis ? "italic" : "normal",
                    fontWeight: token.isEmphasis ? 700 : 600,
                    fontSize: token.isEmphasis
                      ? Math.round(effectiveSize * 1.24)
                      : effectiveSize,
                    lineHeight: 1.16,
                    letterSpacing: token.isEmphasis ? "-0.01em" : "0.01em",
                    color,
                    WebkitTextStroke: "1.4px rgba(8, 12, 20, 0.58)",
                    paintOrder: "stroke fill",
                    textShadow: palette
                      ? `0 3px 16px ${palette.glow}, 0 2px 10px rgba(0,0,0,0.95)`
                      : "0 2px 10px rgba(0, 0, 0, 0.95)",
                    opacity: isActiveOrPast ? 1 : 0.58,
                    filter: blurPx > 0.15 ? `blur(${blurPx.toFixed(1)}px)` : undefined,
                    transform: `translateY(${jitterY.toFixed(1)}px) scale(${scale.toFixed(3)})`,
                    transformOrigin: "center bottom",
                    marginInline: token.isEmphasis
                      ? Math.round(effectiveSize * 0.24)
                      : 0,
                  }}
                >
                  {applyTextTransform(token.text, textTransform)}
                </span>
              );
            })}
          </div>
        );
      })}
    </div>
  );
};
