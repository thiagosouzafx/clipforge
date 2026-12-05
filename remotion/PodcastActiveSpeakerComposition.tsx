import React from "react";
import {
  AbsoluteFill,
  Video,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { PodcastActiveSpeakerProps, ActiveSpeakerScene } from "./types";
import { SubtitlesOverlay } from "./SubtitlesOverlay";
import { HudOverlay } from "./HudOverlay";
import { allSubtitlesMap } from "./subtitles/index";
import { CAPTION_PRESET } from "./styles/captionPreset";

export const PodcastActiveSpeakerComposition: React.FC<PodcastActiveSpeakerProps> = (props) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  // Playhead relativo do corte
  const currentClipSeconds = frame / fps;
  const totalClipDurationSeconds = Math.max(0.1, props.outPointSeconds - props.inPointSeconds);

  // Timecode absoluto da gravação
  const currentSermonSeconds = props.inPointSeconds + currentClipSeconds;

  // Offset no arquivo proxy
  const proxyOffsetSeconds = Math.max(0, props.inPointSeconds - props.proxyHeadroomStart);
  const startFromFrameInProxy = Math.round(proxyOffsetSeconds * fps);

  // Legendas
  const segments = allSubtitlesMap[props.clipId] || [];

  // Dimensões do Canvas Vertical (1080x1920)
  // Top: ~68.33% (~1312px) - Falante ativo recortado e ampliado
  // Bottom: ~31.67% (607.5px) - Plano geral 16:9 completo sem cortes
  const topHeight = Math.round(1920 * (props.topHeightPercent ?? 0.6833)); // 1312px
  const bottomHeight = 1920 - topHeight;                                  // 608px

  // Dimensões do plano geral 16:9 na base (1080 de largura x 607.5 de altura)
  // 1080 / (16/9) = 607.5px. Exato!

  // Resolução do Falante Ativo no Topo:
  // Cenas ativas com decisão temporal e corte seco
  const scenes: ActiveSpeakerScene[] = props.speakerScenes || [];
  let currentSpeaker: "guest" | "host" | "wide" = "wide";
  let activeCameraX = props.guestCameraX ?? 955.0;

  if (scenes.length > 0) {
    const matched = scenes.find((s) => {
      if (s.startFrame !== undefined && s.endFrame !== undefined) {
        return frame >= s.startFrame && frame < s.endFrame;
      }
      if (s.startSeconds !== undefined && s.endSeconds !== undefined) {
        return currentSermonSeconds >= s.startSeconds && currentSermonSeconds < s.endSeconds;
      }
      return false;
    });

    if (matched) {
      currentSpeaker = matched.speaker;
      activeCameraX = matched.cameraX;
    }
  } else if (props.staticCameraX !== undefined) {
    activeCameraX = props.staticCameraX;
    currentSpeaker = "guest";
  }

  // Escala para enquadramento ampliado no topo (busto + rosto, sem pan)
  // Para cobrir 1080x1312 mantendo proporção de 16:9 (1920x1080):
  // Altura proporcional mínima é 1312/1080 = 1.215. Usamos 1.40 a 1.50 para enquadramento confortável
  const topScale = props.topCropScale ?? 1.45;
  const topScaledWidth = 1920 * topScale;   // ~2784px
  const topScaledHeight = 1080 * topScale;  // ~1566px

  // Deslocamento horizontal no topo para focar no falante ativo:
  // activeCameraX na escala original 1920
  const topRawLeft = (1080 / 2) - (activeCameraX * topScale);
  const topVideoLeft = Math.max(1080 - topScaledWidth, Math.min(0, topRawLeft));
  const topOffsetY = props.topCropOffsetY ?? -110; // Mantém headroom natural

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#050811",
        overflow: "hidden",
        width: 1080,
        height: 1920,
      }}
    >
      {/* =========================================================================
          PARTE SUPERIOR (~68% / 1312px): Falante Ativo Ampliado (Corte Seco)
         ========================================================================= */}
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          width: 1080,
          height: `${topHeight}px`,
          overflow: "hidden",
          backgroundColor: "#080c18",
        }}
      >
        <div
          style={{
            position: "absolute",
            top: currentSpeaker === "wide" ? 0 : topOffsetY,
            left: currentSpeaker === "wide" ? 0 : topVideoLeft,
            width: currentSpeaker === "wide" ? 1080 : topScaledWidth,
            height: currentSpeaker === "wide" ? topHeight : topScaledHeight,
          }}
        >
          <Video
            src={staticFile(props.videoSrc)}
            startFrom={startFromFrameInProxy}
            style={{
              width: "100%",
              height: "100%",
              objectFit: currentSpeaker === "wide" ? "contain" : "fill",
            }}
          />
        </div>

        {/* Gradiente sutil inferior no topo para legibilidade das legendas */}
        <div
          style={{
            position: "absolute",
            bottom: 0,
            left: 0,
            width: "100%",
            height: "220px",
            background: "linear-gradient(to top, rgba(5,8,17,0.92) 0%, rgba(5,8,17,0.5) 60%, transparent 100%)",
            pointerEvents: "none",
          }}
        />

        {/* Badge do Falante Ativo (HUD visual) */}
        {props.showHud && (
          <div
            style={{
              position: "absolute",
              top: 24,
              left: 24,
              padding: "6px 14px",
              backgroundColor: "rgba(10, 16, 30, 0.85)",
              border: "1px solid rgba(56, 189, 248, 0.4)",
              borderRadius: "6px",
              color: "#38bdf8",
              fontFamily: "monospace",
              fontSize: "13px",
              fontWeight: 600,
              letterSpacing: "0.05em",
              zIndex: 30,
            }}
          >
            FALANTE ATIVO: {currentSpeaker === "guest" ? "DRA. BRUNA (CONVIDADA)" : currentSpeaker === "host" ? "ALEXANDER (HOST)" : "PLANO GERAL"} (camX: {activeCameraX.toFixed(0)}px)
          </div>
        )}
      </div>

      {/* =========================================================================
          DIVISÃO LIMPA ENTRE TOPO E BASE (sem linha decorativa, glow ou sombra)
         ========================================================================= */}

      {/* =========================================================================
          PARTE INFERIOR (~32% / 608px): Plano Geral 16:9 Completo Rigoroso
         ========================================================================= */}
      <div
        style={{
          position: "absolute",
          top: `${topHeight}px`,
          left: 0,
          width: 1080,
          height: `${bottomHeight}px`,
          overflow: "hidden",
          backgroundColor: "#000000",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <Video
          src={staticFile(props.videoSrc)}
          startFrom={startFromFrameInProxy}
          style={{
            width: "1080px",
            height: "607.5px",
            objectFit: "cover",
          }}
        />

        {props.showHud && (
          <div
            style={{
              position: "absolute",
              bottom: 16,
              right: 16,
              padding: "4px 10px",
              backgroundColor: "rgba(0, 0, 0, 0.75)",
              border: "1px solid rgba(255, 255, 255, 0.2)",
              borderRadius: "4px",
              color: "#94a3b8",
              fontFamily: "monospace",
              fontSize: "11px",
              letterSpacing: "0.05em",
            }}
          >
            PLANO GERAL (16:9 ÍNTEGRO NO MESMO INSTANTE)
          </div>
        )}
      </div>

      {/* =========================================================================
          CAMADA DE LEGENDAS PADRONIZADA (CAPTION_PRESET)
          Posicionada na zona de transição limpa (entre topo e divisor)
         ========================================================================= */}
      <div
        style={{
          position: "absolute",
          top: `${topHeight - 200}px`,
          left: 0,
          width: "100%",
          height: "190px",
          pointerEvents: "none",
          zIndex: 40,
        }}
      >
        <SubtitlesOverlay
          segments={segments}
          currentSermonSeconds={currentSermonSeconds}
          showSubtitles={props.showSubtitles}
          fontSize={props.subtitleFontSize}
          aspectRatio="9:16"
          layoutMode="split_adaptive"
          customTop="50%"
          captionPreset={props.captionPreset}
          captionConfig={props.captionConfig}
          emphasisWords={props.emphasisWords}
          inPointSeconds={props.inPointSeconds}
          outPointSeconds={props.outPointSeconds}
        />
      </div>

      {/* =========================================================================
          HUD TÉCNICO COMPLETO
         ========================================================================= */}
      {props.showHud && (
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
          aspectRatio="9:16"
        />
      )}
    </AbsoluteFill>
  );
};
