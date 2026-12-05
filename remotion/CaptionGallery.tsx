import React from "react";
import {
  AbsoluteFill,
  Audio,
  Composition,
  Folder,
  OffthreadVideo,
  Sequence,
  Video,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { SubtitlesOverlay } from "./SubtitlesOverlay";
import {
  ALL_CAPTION_PRESETS,
  PRIMARY_CAPTION_PRESETS,
  getCaptionPreset,
  isEditAccentActive,
  isHookOverlayVisible,
  useCaptionFonts,
} from "./captions";
import { allSubtitlesMap } from "./subtitles/index";
import { CAPTION_PRESET } from "./styles/captionPreset";
import type {
  CaptionConfig,
  CaptionPresetId,
  EditStyle,
  EmphasisWord,
  OpeningHook,
  SubtitleSegment,
} from "./types";

export interface CaptionGalleryExample {
  clipId: string;
  videoSrc: string;
  proxyHeadroomStart: number;
  proxyHeadroomEnd: number;
  inPointSeconds: number;
  outPointSeconds: number;
  staticCameraX?: number;
  openingHook?: OpeningHook;
  editStyle?: EditStyle;
  captionConfig?: CaptionConfig;
  emphasisWords?: EmphasisWord[];
  demoSegments?: SubtitleSegment[];
}

const FALLBACK_SEGMENTS: SubtitleSegment[] = [
  {
    id: 0,
    start: 0.2,
    end: 3.1,
    text: "Eu não disse que ia parar",
    words: [
      { word: "Eu", start: 0.2, end: 0.44, probability: 0.99 },
      { word: "não", start: 0.46, end: 0.86, probability: 0.99 },
      { word: "disse", start: 0.9, end: 1.32, probability: 0.99 },
      { word: "que", start: 1.35, end: 1.56, probability: 0.99 },
      { word: "ia", start: 1.6, end: 1.88, probability: 0.99 },
      { word: "parar", start: 1.94, end: 2.55, probability: 0.99 },
    ],
  },
  {
    id: 1,
    start: 3.15,
    end: 6.2,
    text: "e não vou desistir agora.",
    words: [
      { word: "e", start: 3.15, end: 3.36, probability: 0.98 },
      { word: "não", start: 3.4, end: 3.74, probability: 0.98 },
      { word: "vou", start: 3.78, end: 4.05, probability: 0.98 },
      { word: "desistir", start: 4.12, end: 4.78, probability: 0.98 },
      { word: "agora.", start: 5.28, end: 5.98, probability: 0.98 },
    ],
  },
];

// Destaca SOMENTE a primeira ocorrência de "não" (segmentId 0, wordIndex 1) e "desistir"
const FALLBACK_EMPHASIS: EmphasisWord[] = [
  {
    segmentId: 0,
    wordIndex: 1,
    word: "não",
    sourceStart: 0.46,
    role: "negation",
  },
  {
    segmentId: 1,
    wordIndex: 3,
    word: "desistir",
    sourceStart: 4.12,
    role: "core",
  },
];

interface CaptionStageProps {
  presetId?: CaptionPresetId;
  example?: CaptionGalleryExample;
  muted?: boolean;
  showBadge?: boolean;
  useOffthreadVideo?: boolean;
}

const CaptionStage: React.FC<CaptionStageProps> = ({
  presetId = "widescreen-clean",
  example,
  muted = false,
  showBadge = true,
  useOffthreadVideo = false,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  useCaptionFonts(["all"]);

  const presetDef = getCaptionPreset(presetId);
  const inPoint = example?.inPointSeconds ?? 0;
  const outPoint = example?.outPointSeconds ?? 6.4;
  const currentSeconds = inPoint + frame / fps;

  const segments: SubtitleSegment[] =
    example?.demoSegments ??
    (example?.clipId ? allSubtitlesMap[example.clipId] || [] : FALLBACK_SEGMENTS);
  const emphasisWords = example ? example.emphasisWords : FALLBACK_EMPHASIS;

  const hookShown = isHookOverlayVisible(
    frame,
    fps,
    durationInFrames,
    Boolean(example?.openingHook),
  );
  const accentShown = isEditAccentActive(example?.editStyle, frame);

  const camX = example?.staticCameraX ?? 955.0;
  const videoWidth = 1920 * (16 / 9);
  const scale = 1920 / 1080;
  const videoLeft = Math.max(1080 - videoWidth, Math.min(0, 540 - camX * scale));
  const proxyOffsetFrames = example
    ? Math.max(0, Math.round((inPoint - example.proxyHeadroomStart) * fps))
    : 0;

  return (
    <AbsoluteFill style={{ backgroundColor: "#060911", overflow: "hidden" }}>
      {example ? (
        <div
          style={{
            position: "absolute",
            top: 0,
            left: `${videoLeft}px`,
            width: `${videoWidth}px`,
            height: "100%",
          }}
        >
          {useOffthreadVideo ? (
            <OffthreadVideo
              src={staticFile(example.videoSrc)}
              trimBefore={proxyOffsetFrames}
              muted={muted}
              style={{ width: "100%", height: "100%" }}
            />
          ) : (
            <Video
              src={staticFile(example.videoSrc)}
              startFrom={proxyOffsetFrames}
              muted={muted}
              style={{ width: "100%", height: "100%" }}
            />
          )}
        </div>
      ) : (
        <AbsoluteFill
          style={{
            background:
              "radial-gradient(ellipse at 35% 32%, #293548 0%, #111827 58%, #070b14 100%)",
          }}
        />
      )}

      <AbsoluteFill
        style={{
          background: CAPTION_PRESET.contrastGradient,
          pointerEvents: "none",
        }}
      />

      <SubtitlesOverlay
        segments={segments}
        currentSermonSeconds={currentSeconds}
        showSubtitles={true}
        fontSize={CAPTION_PRESET.layout.vertical.defaultFontSize}
        aspectRatio="9:16"
        captionPreset={presetId}
        captionConfig={example?.captionConfig}
        emphasisWords={emphasisWords}
        layoutMode="full_vertical"
        hookVisible={hookShown}
        accentVisible={accentShown}
        inPointSeconds={inPoint}
        outPointSeconds={outPoint}
      />

      {showBadge && (
        <div
          style={{
            position: "absolute",
            top: 56,
            left: 56,
            display: "inline-flex",
            flexDirection: "column",
            gap: 4,
            padding: "12px 18px",
            borderRadius: 12,
            background: "rgba(9, 13, 24, 0.78)",
            border: "1px solid rgba(255, 255, 255, 0.16)",
            zIndex: 90,
          }}
        >
          <span
            style={{
              fontFamily: "'Inter', sans-serif",
              fontSize: 18,
              fontWeight: 700,
              letterSpacing: "0.08em",
              textTransform: "uppercase",
              color: "#fb923c",
            }}
          >
            PRESET · {presetDef.id}
          </span>
          <span
            style={{
              fontFamily: "'Poppins', sans-serif",
              fontSize: 28,
              fontWeight: 700,
              color: "#f8fafc",
            }}
          >
            {presetDef.name}
          </span>
        </div>
      )}
    </AbsoluteFill>
  );
};

const CaptionSequentialReel: React.FC<{ example?: CaptionGalleryExample }> = ({
  example,
}) => {
  const { fps } = useVideoConfig();
  const durSec = example
    ? Math.max(4, example.outPointSeconds - example.inPointSeconds)
    : 6.4;
  const segmentFrames = Math.max(90, Math.round(durSec * fps));

  return (
    <AbsoluteFill style={{ backgroundColor: "#060911" }}>
      {PRIMARY_CAPTION_PRESETS.map((presetId, index) => (
        <Sequence
          key={presetId}
          from={index * segmentFrames}
          durationInFrames={segmentFrames}
        >
          <CaptionStage presetId={presetId} example={example} />
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};

const CaptionComparisonGrid: React.FC<{ example?: CaptionGalleryExample }> = ({
  example,
}) => {
  const { fps } = useVideoConfig();
  useCaptionFonts(["all"]);
  const proxyOffsetFrames = example
    ? Math.max(0, Math.round((example.inPointSeconds - example.proxyHeadroomStart) * fps))
    : 0;

  return (
    <AbsoluteFill style={{ backgroundColor: "#05070e" }}>
      {example && (
        <Audio src={staticFile(example.videoSrc)} trimBefore={proxyOffsetFrames} />
      )}
      {PRIMARY_CAPTION_PRESETS.map((presetId, idx) => {
        const col = idx % 2;
        const row = Math.floor(idx / 2);
        return (
          <div
            key={presetId}
            style={{
              position: "absolute",
              left: col * 540,
              top: row * 960,
              width: 540,
              height: 960,
              overflow: "hidden",
              boxSizing: "border-box",
              border: "1px solid rgba(255, 255, 255, 0.14)",
            }}
          >
            <div
              style={{
                width: 1080,
                height: 1920,
                transform: "scale(0.5)",
                transformOrigin: "top left",
              }}
            >
              <CaptionStage
                presetId={presetId}
                example={example}
                muted={true}
                useOffthreadVideo={true}
                showBadge={true}
              />
            </div>
          </div>
        );
      })}
    </AbsoluteFill>
  );
};

export const CaptionGallery: React.FC<{ example?: CaptionGalleryExample }> = ({
  example,
}) => {
  const fps = 30;
  const clipFrames = example
    ? Math.max(60, Math.round((example.outPointSeconds - example.inPointSeconds) * fps))
    : 192;

  return (
    <Folder name="Estilos-de-Legenda">
      {ALL_CAPTION_PRESETS.map((presetId) => (
        <Composition
          key={presetId}
          id={`legenda-${presetId}`}
          component={CaptionStage}
          fps={fps}
          width={1080}
          height={1920}
          durationInFrames={clipFrames}
          defaultProps={{ presetId, example }}
        />
      ))}
      <Composition
        id="amostra-quatro-legendas"
        component={CaptionSequentialReel}
        fps={fps}
        width={1080}
        height={1920}
        durationInFrames={clipFrames * PRIMARY_CAPTION_PRESETS.length}
        defaultProps={{ example }}
      />
      <Composition
        id="comparacao-quatro-legendas"
        component={CaptionComparisonGrid}
        fps={fps}
        width={1080}
        height={1920}
        durationInFrames={clipFrames}
        defaultProps={{ example }}
      />
    </Folder>
  );
};
