import React, { useMemo } from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";
import {
  areaSegura,
  buildCaptionGroups,
  findActiveCaptionGroup,
  getCaptionPreset,
  type SafeAreaLayoutMode,
  useCaptionFonts,
} from "./captions";
import type {
  CaptionConfig,
  CaptionPresetId,
  EmphasisWord,
  SubtitleSegment,
} from "./types";

export interface SubtitlesOverlayProps {
  segments: SubtitleSegment[];
  currentSermonSeconds: number;
  showSubtitles: boolean;
  fontSize: number;
  aspectRatio: "16:9" | "9:16";
  customTop?: string;
  captionPreset?: CaptionPresetId;
  captionConfig?: CaptionConfig;
  emphasisWords?: EmphasisWord[];
  layoutMode?: SafeAreaLayoutMode;
  hookVisible?: boolean;
  accentVisible?: boolean;
  inPointSeconds?: number;
  outPointSeconds?: number;
}

export const SubtitlesOverlay: React.FC<SubtitlesOverlayProps> = ({
  segments,
  currentSermonSeconds,
  showSubtitles,
  fontSize,
  aspectRatio,
  customTop,
  captionPreset = "widescreen-clean",
  captionConfig,
  emphasisWords,
  layoutMode,
  hookVisible = false,
  accentVisible = false,
  inPointSeconds,
  outPointSeconds,
}) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const preset = getCaptionPreset(captionPreset);
  const fontsReady = useCaptionFonts(preset.fontGroups);

  const safeArea = useMemo(
    () =>
      areaSegura({
        width,
        height,
        aspectRatio,
        layoutMode,
        customTop,
        hookVisible,
        accentVisible,
        preferredPosition: captionConfig?.position ?? "auto",
        presetPreferredPosition: preset.preferredPosition,
      }),
    [
      width,
      height,
      aspectRatio,
      layoutMode,
      customTop,
      hookVisible,
      accentVisible,
      captionConfig?.position,
      preset.preferredPosition,
    ],
  );

  const effectiveBaseFontSize =
    captionConfig?.fontSize ??
    (aspectRatio === "9:16" && height < width ? fontSize : fontSize);

  const groups = useMemo(() => {
    const groupingOptions = preset.buildGroupingOptions({
      fontSize: effectiveBaseFontSize,
      maxWidthPx: safeArea.maxWidthPx,
      config: captionConfig,
      emphasisWords,
      minStartSec: inPointSeconds,
      maxEndSec: outPointSeconds,
    });
    return buildCaptionGroups(segments, groupingOptions);
  }, [
    preset,
    effectiveBaseFontSize,
    safeArea.maxWidthPx,
    captionConfig,
    emphasisWords,
    inPointSeconds,
    outPointSeconds,
    segments,
    fontsReady,
  ]);

  if (!showSubtitles) {
    return null;
  }

  const active = findActiveCaptionGroup(groups, currentSermonSeconds);
  if (!active) {
    return null;
  }

  const PresetRenderer = preset.Component;

  return (
    <div style={safeArea.containerStyle}>
      <PresetRenderer
        group={active.group}
        activeTokenIndex={active.activeTokenIndex}
        currentSeconds={currentSermonSeconds}
        fps={fps}
        frame={frame}
        fontSize={effectiveBaseFontSize}
        config={captionConfig}
        aspectRatio={aspectRatio}
      />
    </div>
  );
};
