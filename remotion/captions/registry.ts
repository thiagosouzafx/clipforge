import type React from "react";
import type {
  CaptionConfig,
  CaptionPresetId,
  EmphasisWord,
} from "../types";
import type { CaptionFontGroup } from "./fonts";
import type { GroupingOptions } from "./grouping";
import type { PreferredCaptionPosition } from "./safeArea";
import { EditorialSpotlight } from "./presets/EditorialSpotlight";
import { KaraokeRise } from "./presets/KaraokeRise";
import { ScatterLiterary } from "./presets/ScatterLiterary";
import { StackedEditorial } from "./presets/StackedEditorial";
import { WidescreenClean } from "./presets/WidescreenClean";
import {
  type CaptionRendererProps,
  resolvePresetFontSize,
} from "./presets/shared";

export interface CaptionPresetDefinition {
  id: CaptionPresetId;
  name: string;
  tagline: string;
  fontGroups: CaptionFontGroup[];
  preferredPosition: PreferredCaptionPosition;
  buildGroupingOptions: (params: {
    fontSize: number;
    maxWidthPx: number;
    config?: CaptionConfig;
    emphasisWords?: EmphasisWord[];
    minStartSec?: number;
    maxEndSec?: number;
  }) => GroupingOptions;
  Component: React.FC<CaptionRendererProps>;
}

const REGISTRY: Record<CaptionPresetId, CaptionPresetDefinition> = {
  "widescreen-clean": {
    id: "widescreen-clean",
    name: "Widescreen Clean",
    tagline: "Cultos e narrativas sóbrias · movimento discreto e fôlego editorial",
    fontGroups: ["widescreen"],
    preferredPosition: "bottom",
    buildGroupingOptions: ({
      fontSize,
      maxWidthPx,
      config,
      emphasisWords,
      minStartSec,
      maxEndSec,
    }) => {
      const size = resolvePresetFontSize(
        fontSize,
        "9:16",
        "widescreen-clean",
        config?.fontSize,
      );
      const transform = config?.textTransform ?? "uppercase";
      return {
        maxWidthPx: maxWidthPx * 0.96,
        maxLines: config?.maxLines ?? 2,
        maxWordsPerGroup: 5,
        maxCharsPerLine: config?.maxCharsPerLine ?? 26,
        emphasisWords,
        minStartSec,
        maxEndSec,
        baseMeasureStyle: {
          fontFamily: "'Widescreen Ex SemiBold', sans-serif",
          fontSize: size,
          fontWeight: 600,
          letterSpacing: size * 0.04,
          textTransform: transform,
        },
        emphasisMeasureStyle: {
          fontFamily: "'Widescreen Ex SemiBold', sans-serif",
          fontSize: Math.round(size * 1.08),
          fontWeight: 700,
          letterSpacing: size * 0.04,
          textTransform: transform,
        },
      };
    },
    Component: WidescreenClean,
  },
  "karaoke-rise": {
    id: "karaoke-rise",
    name: "Karaoke Rise",
    tagline: "Ritmo moderno palavra por frame · spring vertical limpo sem caixas retrô",
    fontGroups: ["poppins"],
    preferredPosition: "lower-middle",
    buildGroupingOptions: ({
      fontSize,
      maxWidthPx,
      config,
      emphasisWords,
      minStartSec,
      maxEndSec,
    }) => {
      const size = resolvePresetFontSize(
        fontSize,
        "9:16",
        "karaoke-rise",
        config?.fontSize,
      );
      const transform = config?.textTransform ?? "none";
      return {
        maxWidthPx: maxWidthPx * 0.92,
        maxLines: config?.maxLines ?? 2,
        maxWordsPerGroup: 5,
        maxCharsPerLine: config?.maxCharsPerLine ?? 22,
        emphasisWords,
        minStartSec,
        maxEndSec,
        baseMeasureStyle: {
          fontFamily: "'Poppins', sans-serif",
          fontSize: size,
          fontWeight: 800,
          letterSpacing: -size * 0.02,
          textTransform: transform,
        },
        emphasisMeasureStyle: {
          fontFamily: "'Poppins', sans-serif",
          fontSize: Math.round(size * 1.24),
          fontWeight: 900,
          letterSpacing: -size * 0.02,
          textTransform: transform,
        },
      };
    },
    Component: KaraokeRise,
  },
  stacked: {
    id: "stacked",
    name: "Stacked",
    tagline: "Hierarquia editorial multi-fonte · conectivos sutis e ênfase em serifa itálica",
    fontGroups: ["poppins", "playfair"],
    preferredPosition: "lower-middle",
    buildGroupingOptions: ({
      fontSize,
      maxWidthPx,
      config,
      emphasisWords,
      minStartSec,
      maxEndSec,
    }) => {
      const size = resolvePresetFontSize(
        fontSize,
        "9:16",
        "stacked",
        config?.fontSize,
      );
      const transform = config?.textTransform ?? "none";
      return {
        maxWidthPx: maxWidthPx * 0.90,
        maxLines: config?.maxLines ?? 3,
        maxWordsPerGroup: 6,
        maxCharsPerLine: config?.maxCharsPerLine ?? 22,
        emphasisWords,
        minStartSec,
        maxEndSec,
        baseMeasureStyle: {
          fontFamily: "'Poppins', sans-serif",
          fontSize: size,
          fontWeight: 800,
          letterSpacing: -size * 0.025,
          textTransform: transform,
        },
        connectiveMeasureStyle: {
          fontFamily: "'Poppins', sans-serif",
          fontSize: Math.round(size * 0.74),
          fontWeight: 400,
          fontStyle: "italic",
          letterSpacing: size * 0.01,
          textTransform: transform,
        },
        emphasisMeasureStyle: {
          fontFamily: "'Playfair Display', Georgia, serif",
          fontSize: Math.round(size * 1.32),
          fontWeight: 800,
          fontStyle: "italic",
          letterSpacing: -size * 0.015,
          textTransform: transform,
        },
      };
    },
    Component: StackedEditorial,
  },
  scatter: {
    id: "scatter",
    name: "Scatter",
    tagline: "Cadência literária orgânica em serifa Lora · foco dramático nas marcações",
    fontGroups: ["lora"],
    preferredPosition: "center",
    buildGroupingOptions: ({
      fontSize,
      maxWidthPx,
      config,
      emphasisWords,
      minStartSec,
      maxEndSec,
    }) => {
      const size = resolvePresetFontSize(
        fontSize,
        "9:16",
        "scatter",
        config?.fontSize,
      );
      const transform = config?.textTransform ?? "none";
      return {
        maxWidthPx: maxWidthPx * 0.88,
        maxLines: config?.maxLines ?? 2,
        maxWordsPerGroup: 5,
        maxCharsPerLine: config?.maxCharsPerLine ?? 22,
        emphasisWords,
        minStartSec,
        maxEndSec,
        baseMeasureStyle: {
          fontFamily: "'Lora', Georgia, serif",
          fontSize: size,
          fontWeight: 600,
          letterSpacing: size * 0.01,
          textTransform: transform,
        },
        emphasisMeasureStyle: {
          fontFamily: "'Lora', Georgia, serif",
          fontSize: Math.round(size * 1.38),
          fontWeight: 700,
          fontStyle: "italic",
          letterSpacing: -size * 0.01,
          textTransform: transform,
        },
      };
    },
    Component: ScatterLiterary,
  },
  "editorial-spotlight": {
    id: "editorial-spotlight",
    name: "Editorial Spotlight",
    tagline: "Neo-grotesco em Inter · vidro translúcido limpo e foco cirúrgico",
    fontGroups: ["inter"],
    preferredPosition: "bottom",
    buildGroupingOptions: ({
      fontSize,
      maxWidthPx,
      config,
      emphasisWords,
      minStartSec,
      maxEndSec,
    }) => {
      const size = resolvePresetFontSize(
        fontSize,
        "9:16",
        "editorial-spotlight",
        config?.fontSize,
      );
      const transform = config?.textTransform ?? "none";
      return {
        maxWidthPx: maxWidthPx * 0.88,
        maxLines: config?.maxLines ?? 2,
        maxWordsPerGroup: 5,
        maxCharsPerLine: config?.maxCharsPerLine ?? 24,
        emphasisWords,
        minStartSec,
        maxEndSec,
        baseMeasureStyle: {
          fontFamily: "'Inter', system-ui, sans-serif",
          fontSize: size,
          fontWeight: 700,
          letterSpacing: -size * 0.02,
          textTransform: transform,
        },
        emphasisMeasureStyle: {
          fontFamily: "'Inter', system-ui, sans-serif",
          fontSize: Math.round(size * 1.12),
          fontWeight: 800,
          letterSpacing: -size * 0.02,
          textTransform: transform,
        },
      };
    },
    Component: EditorialSpotlight,
  },
};

export const PRIMARY_CAPTION_PRESETS: CaptionPresetId[] = [
  "widescreen-clean",
  "karaoke-rise",
  "stacked",
  "scatter",
];

export const ALL_CAPTION_PRESETS: CaptionPresetId[] = [
  "widescreen-clean",
  "karaoke-rise",
  "stacked",
  "scatter",
  "editorial-spotlight",
];

export function getCaptionPreset(
  presetId?: CaptionPresetId,
): CaptionPresetDefinition {
  if (presetId && presetId in REGISTRY) {
    return REGISTRY[presetId];
  }
  return REGISTRY["widescreen-clean"];
}

export function listCaptionPresets(): CaptionPresetDefinition[] {
  return ALL_CAPTION_PRESETS.map((id) => REGISTRY[id]);
}
