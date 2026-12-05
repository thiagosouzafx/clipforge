import React from "react";
import {
  AbsoluteFill,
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

export interface CameraScene {
  startSeconds?: number; // Início da cena no sermão (tempo absoluto)
  endSeconds?: number;   // Fim da cena no sermão (tempo absoluto)
  startFrame?: number;   // Início da cena no clip (frame exato relativo à composição)
  endFrame?: number;     // Fim da cena no clip (frame exato relativo à composição)
  cameraX: number;       // Posição de centro horizontal fixa (sem pan contínuo)
  label?: string;        // Ex: "Convidada", "Host", "Plano Geral"
}

export interface PodcastFixedIndividualProps extends ClipReviewProps {
  staticCameraX?: number; // Posição estática padrão (ex: 815 para Dra. Bruna)
  scenes?: CameraScene[];  // Cenas com enquadramentos fixos e cortes secos
}

export const PodcastFixedIndividualComposition: React.FC<PodcastFixedIndividualProps> = (props) => {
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

  // Enquadramento Fixo Estático (Modo B):
  // Se houver cenas de câmera configuradas, seleciona o plano ativo no timestamp atual com CORTE SECO
  // Padrão Dra. Bruna Faria: 955.0px (rosto em X≈815 com crop window deslocada 140px: 815 + 140 = 955px,
  // invertendo o sentido para o lado correto com enquadramento estático)
  let activeCameraX = props.staticCameraX ?? 955.0;

  if (props.scenes && props.scenes.length > 0) {
    const matchedScene = props.scenes.find((s) => {
      if (s.startFrame !== undefined && s.endFrame !== undefined) {
        return frame >= s.startFrame && frame < s.endFrame;
      }
      if (s.startSeconds !== undefined && s.endSeconds !== undefined) {
        return currentSermonSeconds >= s.startSeconds && currentSermonSeconds < s.endSeconds;
      }
      return false;
    });
    if (matchedScene) {
      activeCameraX = matchedScene.cameraX;
    }
  }

  // Composição vertical 1080x1920 (9:16)
  // No canvas 1080x1920, altura é 1920 e largura proporcional do 16:9 é 1920 * (16/9) = 3413.33px
  const videoWidth = 1920 * (16 / 9); // 3413.33 px
  const scale = 1920 / 1080;          // 1.7777...
  const rawLeft = 540 - activeCameraX * scale;
  const videoLeft = Math.max(1080 - videoWidth, Math.min(0, rawLeft));

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#050811",
        overflow: "hidden",
        width: 1080,
        height: 1920,
      }}
    >
      {/* Camada de Vídeo Fixo (ZERO PAN durante o mesmo plano) */}
      <div
        style={{
          position: "absolute",
          top: 0,
          left: `${videoLeft}px`,
          width: `${videoWidth}px`,
          height: "100%",
        }}
      >
        <Video
          src={staticFile(props.videoSrc)}
          startFrom={startFromFrameInProxy}
          style={{
            width: "100%",
            height: "100%",
          }}
        />
      </div>

      {/* Camada Oficial de Gradiente Vertical de Contraste (2 paradas) */}
      <AbsoluteFill
        style={{
          background: CAPTION_PRESET.contrastGradient,
          pointerEvents: "none",
        }}
      />

      {/* Legendas Oficiais em Y = 1110px */}
      <SubtitlesOverlay
        segments={segments}
        currentSermonSeconds={currentSermonSeconds}
        showSubtitles={props.showSubtitles}
        fontSize={props.subtitleFontSize}
        aspectRatio="9:16"
        layoutMode="full_vertical"
        captionPreset={props.captionPreset}
        captionConfig={props.captionConfig}
        emphasisWords={props.emphasisWords}
        inPointSeconds={props.inPointSeconds}
        outPointSeconds={props.outPointSeconds}
      />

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
        aspectRatio="9:16"
      />
    </AbsoluteFill>
  );
};
