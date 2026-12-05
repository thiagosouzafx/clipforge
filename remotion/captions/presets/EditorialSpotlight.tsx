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
 * Editorial Spotlight: demonstração adicional da extensibilidade do registro de presets.
 * Tipografia limpa em Inter com vidro translúcido suave no bloco e foco preciso na palavra enfatizada.
 */
export const EditorialSpotlight: React.FC<CaptionRendererProps> = ({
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
    "editorial-spotlight",
    config?.fontSize,
  );
  const textTransform = config?.textTransform ?? "none";

  const groupElapsed = tokenElapsedFrames(currentSeconds, group.displayStart, fps);
  const blockIn = interpolate(groupElapsed, [0, 5], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });

  let flatIdx = 0;
  return (
    <div
      style={{
        display: "inline-flex",
        flexDirection: "column",
        alignItems: "center",
        gap: Math.round(effectiveSize * 0.16),
        padding: `${Math.round(effectiveSize * 0.28)}px ${Math.round(effectiveSize * 0.54)}px`,
        borderRadius: 16,
        background: "rgba(12, 17, 29, 0.56)",
        border: "1px solid rgba(255, 255, 255, 0.12)",
        boxShadow: "0 12px 32px rgba(0, 0, 0, 0.42)",
        opacity: blockIn,
        transform: `translateY(${(1 - blockIn) * 8}px)`,
        textAlign: "center",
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
            const isSpoken = isSegmentOnly || idx <= activeTokenIndex;
            const isCurrent = !isSegmentOnly && idx === activeTokenIndex;
            const wordElapsed = Math.max(
              0,
              tokenElapsedFrames(
                currentSeconds,
                isSegmentOnly ? group.displayStart : token.start,
                fps,
              ),
            );
            const pop =
              isSpoken && token.isEmphasis
                ? spring({
                    frame: wordElapsed,
                    fps,
                    config: { damping: 16, stiffness: 250, mass: 0.7 },
                  })
                : 0;
            const palette = token.isEmphasis
              ? resolveEmphasisPalette(token.emphasisRole, config)
              : null;

            return (
              <span
                key={`${group.id}-${idx}`}
                style={{
                  position: "relative",
                  display: "inline-block",
                  fontFamily: "'Inter', system-ui, sans-serif",
                  fontWeight: token.isEmphasis ? 800 : 700,
                  fontSize: effectiveSize,
                  lineHeight: 1.2,
                  letterSpacing: "-0.02em",
                  color: palette
                    ? isSpoken
                      ? palette.solid
                      : "rgba(255, 255, 255, 0.65)"
                    : isCurrent || isSegmentOnly
                      ? "#ffffff"
                      : isSpoken
                        ? "#e2e8f0"
                        : "rgba(226, 232, 240, 0.50)",
                  transform: `scale(${
                    token.isEmphasis ? interpolate(pop, [0, 1], [1.0, 1.1]) : isCurrent ? 1.03 : 1
                  })`,
                  transformOrigin: "center bottom",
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
