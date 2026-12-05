import type React from "react";
import type { CaptionConfig, CaptionPresetId, EmphasisRole } from "../../types";
import type { CaptionGroup } from "../grouping";

export const PRESET_FONT_SCALE: Record<
  CaptionPresetId,
  { vertical: number; landscape: number }
> = {
  "widescreen-clean": { vertical: 1.54, landscape: 1.15 },
  "karaoke-rise": { vertical: 1.96, landscape: 1.32 },
  stacked: { vertical: 1.92, landscape: 1.30 },
  scatter: { vertical: 1.86, landscape: 1.28 },
  "editorial-spotlight": { vertical: 1.72, landscape: 1.22 },
};

export function resolvePresetFontSize(
  baseFontSize: number,
  aspectRatio: "16:9" | "9:16",
  presetId: CaptionPresetId,
  explicitConfigSize?: number,
): number {
  const mult =
    aspectRatio === "9:16"
      ? PRESET_FONT_SCALE[presetId].vertical
      : PRESET_FONT_SCALE[presetId].landscape;
  return Math.round((explicitConfigSize ?? baseFontSize) * mult);
}

export interface CaptionRendererProps {
  group: CaptionGroup;
  activeTokenIndex: number;
  currentSeconds: number;
  fps: number;
  frame: number;
  fontSize: number;
  config?: CaptionConfig;
  aspectRatio: "16:9" | "9:16";
}

export interface EmphasisPalette {
  solid: string;
  top: string;
  bottom: string;
  glow: string;
}

export function resolveEmphasisPalette(
  role?: EmphasisRole,
  config?: CaptionConfig,
): EmphasisPalette {
  if (role === "negation") {
    return {
      solid: "#ff6b57",
      top: "#ff9b89",
      bottom: "#dc2626",
      glow: "rgba(239, 68, 68, 0.36)",
    };
  }
  if (role === "contrast") {
    return {
      solid: "#fbbf24",
      top: "#fde68a",
      bottom: "#d97706",
      glow: "rgba(245, 158, 11, 0.34)",
    };
  }
  if (role === "number") {
    return {
      solid: "#7dd3fc",
      top: "#e0f2fe",
      bottom: "#0284c7",
      glow: "rgba(56, 189, 248, 0.34)",
    };
  }
  if (config?.accentColor) {
    return {
      solid: config.accentColor,
      top: config.accentColor,
      bottom: config.accentColor,
      glow: "rgba(251, 146, 60, 0.30)",
    };
  }
  return {
    solid: "#fb923c",
    top: "#fed7aa",
    bottom: "#ea580c",
    glow: "rgba(251, 146, 60, 0.36)",
  };
}

/** Aplica gradiente de tinta diretamente no elemento de texto inline-block (nunca no contêiner pai). */
export function inkGradientStyle(top: string, bottom: string): React.CSSProperties {
  if (top === bottom) {
    return {
      display: "inline-block",
      color: top,
    };
  }
  return {
    display: "inline-block",
    backgroundImage: `linear-gradient(180deg, ${top} 0%, ${bottom} 100%)`,
    WebkitBackgroundClip: "text",
    backgroundClip: "text",
    WebkitTextFillColor: "transparent",
    color: "transparent",
  };
}

export function tokenElapsedFrames(
  currentSeconds: number,
  tokenStart: number,
  fps: number,
): number {
  return (currentSeconds - tokenStart) * fps;
}
