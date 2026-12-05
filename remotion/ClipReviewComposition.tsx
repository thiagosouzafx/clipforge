import React from "react";
import {
  AbsoluteFill,
  Audio,
  OffthreadVideo,
  Video,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { ClipReviewProps } from "./types";
import { SubtitlesOverlay } from "./SubtitlesOverlay";
import { HudOverlay } from "./HudOverlay";
import { allSubtitlesMap } from "./subtitles/index";
import { CAPTION_PRESET } from "./styles/captionPreset";
import {Cover, Cutaway, EditAccent, ForegroundMatteLayer, pictureMotion} from "./EditTreatment";
import { OpeningHookOverlay } from "./OpeningHook";
import { isEditAccentActive, isHookOverlayVisible } from "./captions";
import { allTrackingData, getInterpolatedCameraX } from "./tracking/index";

export const ClipReviewComposition: React.FC<ClipReviewProps> = (props) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  // Current playhead in relative clip time
  const currentClipSeconds = frame / fps;
  const totalClipDurationSeconds = Math.max(0.1, props.outPointSeconds - props.inPointSeconds);

  // Absolute sermon playhead time
  const currentSermonSeconds = props.inPointSeconds + currentClipSeconds;

  // Offset inside the proxy file (which starts at proxyHeadroomStart in the sermon)
  const proxyOffsetSeconds = Math.max(0, props.inPointSeconds - props.proxyHeadroomStart);
  const startFromFrameInProxy = Math.round(proxyOffsetSeconds * fps);

  // Subtitle segments for this clip (prioritizes timeline-remapped segments if provided)
  const segments = props.subtitleSegments ?? (allSubtitlesMap[props.clipId] || []);

  const isVertical = props.aspectRatio === "9:16";

  // Regra Permanente ClipForge (Parte 2):
  // 1. O preview DEVE utilizar rigorosamente a mesma lógica visual e de enquadramento do render final.
  // 2. Nos planos individuais da convidada (Dra. Bruna): enquadramento estático puro (ZERO perseguição facial, ZERO jitter).
  // 3. Padrão canônico validado: staticCameraX = 955.0px (Dra. Bruna à esquerda com lead room preservado).
  // 4. Se scenes de corte de câmera forem fornecidas, realiza corte seco no frame exato.
  let camX = 960.0;
  if (isVertical) {
    if (props.staticCameraX !== undefined) {
      camX = props.staticCameraX;
    } else if (props.scenes && props.scenes.length > 0) {
      const matchedScene = props.scenes.find((s: any) => {
        if (s.startFrame !== undefined && s.endFrame !== undefined) {
          return frame >= s.startFrame && frame < s.endFrame;
        }
        if (s.startSeconds !== undefined && s.endSeconds !== undefined) {
          return currentSermonSeconds >= s.startSeconds && currentSermonSeconds < s.endSeconds;
        }
        return false;
      });
      camX = matchedScene ? matchedScene.cameraX : (props.staticCameraX ?? 955.0);
    } else {
      camX = 955.0;
    }
  }

  // In 1080x1920 canvas, video height is 1920 and width is 1920 * (16 / 9) = 3413.33px
  const videoWidth = 1920 * (16 / 9);
  const scale = 1920 / 1080;
  const rawLeft = 540 - camX * scale;
  const videoLeft = Math.max(1080 - videoWidth, Math.min(0, rawLeft));
  const hasMatteOverlays = Boolean(isVertical && props.mattingOverlays?.some((ov) => !ov.fallback && ov.matteSrc));

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#050811",
        overflow: "hidden",
      }}
    >
      {/* Background & Video Layer */}
      <AbsoluteFill
        style={{
          ...pictureMotion(props.editStyle, frame),
          overflow: "hidden",
        }}
      >
        {isVertical && !props.containSource ? (
          <div
            style={{
              position: "absolute",
              top: 0,
              left: `${videoLeft}px`,
              width: `${videoWidth}px`,
              height: "100%",
            }}
          >
            {hasMatteOverlays ? (
              <OffthreadVideo
                src={staticFile(props.videoSrc)}
                trimBefore={startFromFrameInProxy}
                style={{
                  width: "100%",
                  height: "100%",
                }}
              />
            ) : (
              <Video
                src={staticFile(props.videoSrc)}
                startFrom={startFromFrameInProxy}
                style={{
                  width: "100%",
                  height: "100%",
                }}
              />
            )}
          </div>
        ) : (
          <div
            style={{
              width: "100%",
              height: "100%",
              display: "flex",
              justifyContent: "center",
              alignItems: "center",
            }}
          >
            <Video
              src={staticFile(props.videoSrc)}
              startFrom={startFromFrameInProxy}
              style={{
                width: "100%",
                height: "100%",
                objectFit: "contain",
              }}
            />
          </div>
        )}
      </AbsoluteFill>

      {/* Camada Visual Independente: Gradiente Vertical para Contraste */}
      <AbsoluteFill
        style={{
          background: isVertical
            ? CAPTION_PRESET.contrastGradient
            : CAPTION_PRESET.contrastGradientLandscape,
          pointerEvents: "none",
          zIndex: 10,
        }}
      />

      {props.sfxSrc && <Audio src={staticFile(props.sfxSrc)} />}

      {/* Subtitles Layer compartilhada com safe area e preset */}
      <SubtitlesOverlay
        segments={segments}
        currentSermonSeconds={currentSermonSeconds}
        showSubtitles={props.showSubtitles}
        fontSize={props.subtitleFontSize}
        aspectRatio={props.aspectRatio}
        captionPreset={props.captionPreset}
        captionConfig={props.captionConfig}
        emphasisWords={props.emphasisWords}
        layoutMode={isVertical ? "full_vertical" : "landscape_16x9"}
        hookVisible={
          isVertical &&
          isHookOverlayVisible(frame, fps, durationInFrames, Boolean(props.openingHook))
        }
        accentVisible={isVertical && isEditAccentActive(props.editStyle, frame)}
        inPointSeconds={props.inPointSeconds}
        outPointSeconds={props.outPointSeconds}
      />

      {isVertical && props.editStyle && <><Cutaway props={props}/><EditAccent edit={props.editStyle} mattingOverlays={props.mattingOverlays} /></>}
      {isVertical && (
        <ForegroundMatteLayer
          overlays={props.mattingOverlays}
          outerStyle={pictureMotion(props.editStyle, frame)}
          innerStyle={
            !props.containSource
              ? { position: "absolute", top: 0, left: `${videoLeft}px`, width: `${videoWidth}px`, height: "100%" }
              : { width: "100%", height: "100%", display: "flex", justifyContent: "center", alignItems: "center" }
          }
          objectFit={props.containSource ? "contain" : "fill"}
        />
      )}
      {isVertical && frame === 0 && props.openingHook && <Cover props={props} />}
      {isVertical && props.openingHook && <OpeningHookOverlay hook={props.openingHook} />}

      {/* Technical HUD Overlay */}
      <HudOverlay
        clipId={props.clipId}
        title={props.title}
        version={props.version}
        adjudicatedVerdict={props.adjudicatedVerdict}
        currentSermonSeconds={currentSermonSeconds}
        currentClipSeconds={currentClipSeconds}
        totalClipDurationSeconds={totalClipDurationSeconds}
        currentFrame={frame}
        totalFrames={durationInFrames}
        inPointSeconds={props.inPointSeconds}
        outPointSeconds={props.outPointSeconds}
        proxyHeadroomStart={props.proxyHeadroomStart}
        proxyHeadroomEnd={props.proxyHeadroomEnd}
        showHud={props.showHud}
        aspectRatio={props.aspectRatio}
      />
    </AbsoluteFill>
  );
};
