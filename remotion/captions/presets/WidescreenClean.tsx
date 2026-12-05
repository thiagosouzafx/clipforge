import React from "react";
import { Easing, interpolate } from "remotion";
import { applyTextTransform } from "../measure";
import {
  type CaptionRendererProps,
  resolveEmphasisPalette,
  resolvePresetFontSize,
  tokenElapsedFrames,
} from "./shared";

/**
 * Widescreen Clean: preserva a tipografia Widescreen Ex SemiBold para cultos e relatos sóbrios,
 * com agrupamento por fôlego, sombra óptica limpa e destaque cromático discreto nas ênfases.
 */
export const WidescreenClean: React.FC<CaptionRendererProps> = ({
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
    "widescreen-clean",
    config?.fontSize,
  );
  const textTransform = config?.textTransform ?? "uppercase";
  const groupElapsed = tokenElapsedFrames(currentSeconds, group.displayStart, fps);
  const enter = interpolate(groupElapsed, [0, 5], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  let flatIdx = 0;
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: Math.round(effectiveSize * 0.22),
        opacity: enter,
        transform: `translateY(${(1 - enter) * 8}px)`,
        textAlign: "center",
        filter: "drop-shadow(0 4px 16px rgba(0, 0, 0, 0.92))",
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
            columnGap: Math.round(effectiveSize * 0.36),
            whiteSpace: "nowrap",
          }}
        >
          {line.map((token) => {
            const idx = flatIdx++;
            const isSegmentOnly = group.mode === "segment";
            const isCurrent = !isSegmentOnly && idx === activeTokenIndex;
            const isSpoken = !isSegmentOnly && idx <= activeTokenIndex;
            const wordElapsed = tokenElapsedFrames(currentSeconds, token.start, fps);
            const rise = isSegmentOnly
              ? 0
              : interpolate(wordElapsed, [0, 3], [0, 1], {
                  extrapolateLeft: "clamp",
                  extrapolateRight: "clamp",
                });

            const palette = token.isEmphasis
              ? resolveEmphasisPalette(token.emphasisRole, config)
              : null;

            const color = palette
              ? isSpoken || isSegmentOnly
                ? palette.solid
                : "#fde6d2"
              : isCurrent || isSegmentOnly
                ? "#ffffff"
                : isSpoken
                  ? "#f4f1ea"
                  : "rgba(244, 241, 234, 0.66)";

            const scale = token.isEmphasis
              ? isCurrent
                ? 1.07
                : 1.03
              : isCurrent
                ? 1.02
                : 1.0;

            return (
              <span
                key={`${group.id}-${idx}`}
                style={{
                  display: "inline-block",
                  fontFamily: "'Widescreen Ex SemiBold', sans-serif",
                  fontWeight: token.isEmphasis ? 700 : 600,
                  fontSize: effectiveSize,
                  lineHeight: 1.22,
                  letterSpacing: "0.04em",
                  color,
                  WebkitTextStroke: "0.8px rgba(10, 14, 22, 0.55)",
                  textShadow: palette
                    ? `0 2px 12px ${palette.glow}, 0 2px 8px rgba(0,0,0,0.9)`
                    : "0 2px 8px rgba(0, 0, 0, 0.9)",
                  transform: `translateY(${isCurrent ? -2 * rise : 0}px) scale(${scale})`,
                  transformOrigin: "center bottom",
                  marginInline: token.isEmphasis ? 4 : 0,
                }}
              >
                {applyTextTransform(token.text, textTransform)}
              </span>
            );
          })}
        </div>
      ))}
    </div>
  );
};
