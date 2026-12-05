import React from "react";
import {
  AbsoluteFill,
  Video,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { SubtitlesOverlay } from "./SubtitlesOverlay";
import { allSubtitlesMap } from "./subtitles/index";
import { CAPTION_PRESET } from "./styles/captionPreset";
import type {
  CaptionConfig,
  CaptionPresetId,
  EmphasisWord,
} from "./types";

export interface TrimPresentationPreview {
  showSubtitles?: boolean;
  subtitleFontSize?: number;
  captionPreset?: CaptionPresetId;
  captionConfig?: CaptionConfig;
  emphasisWords?: EmphasisWord[];
}

// A régua inteira representa o proxy, inclusive as duas margens de contexto.
export const TrimPreview: React.FC<{
  clipId: string;
  videoSrc: string;
  headroomStart: number;
  presentation?: TrimPresentationPreview;
}> = ({ clipId, videoSrc, headroomStart, presentation }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const currentSermonSeconds = headroomStart + frame / fps;

  return (
    <AbsoluteFill showInTimeline={false} style={{ backgroundColor: "#050811" }}>
      <Video
        showInTimeline={false}
        src={staticFile(videoSrc)}
        style={{ width: "100%", height: "100%", objectFit: "contain" }}
      />
      <AbsoluteFill
        showInTimeline={false}
        style={{
          background: CAPTION_PRESET.contrastGradientLandscape,
          pointerEvents: "none",
        }}
      />
      <SubtitlesOverlay
        segments={allSubtitlesMap[clipId] || []}
        currentSermonSeconds={currentSermonSeconds}
        showSubtitles={presentation?.showSubtitles ?? true}
        fontSize={presentation?.subtitleFontSize ?? 24}
        aspectRatio="16:9"
        layoutMode="trim_16x9"
        captionPreset={presentation?.captionPreset}
        captionConfig={presentation?.captionConfig}
        emphasisWords={presentation?.emphasisWords}
      />
      <div
        style={{
          position: "absolute",
          top: 12,
          left: 16,
          color: "white",
          background: "rgba(0,0,0,.72)",
          padding: "6px 12px",
          borderRadius: 6,
          fontSize: 18,
          fontFamily: "Inter, system-ui, sans-serif",
        }}
      >
        {clipId} · fonte {currentSermonSeconds.toFixed(2)}s · arraste a faixa CORTE na linha do tempo
      </div>
    </AbsoluteFill>
  );
};
