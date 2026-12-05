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

export interface PodcastTwoPersonProps extends ClipReviewProps {
  guestCenterOriginalX?: number; // Posição X da convidada no frame original 1920x1080 (padrão: 1530)
  hostCenterOriginalX?: number;  // Posição X do host no frame original 1920x1080 (padrão: 340)
}

export const PodcastTwoPersonComposition: React.FC<PodcastTwoPersonProps> = (props) => {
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

  // Dimensões físicas para composição vertical 1080x1920 dividida ao meio (1080 x 960 cada metade)
  // No frame original 1920x1080, usamos escala proporcional de 1.35 para cobrir 1080x960 sem distorção e sem barras pretas:
  const scale = 1.35;
  const scaledWidth = 1920 * scale;   // 2592 px
  const scaledHeight = 1080 * scale;  // 1458 px

  // Posições X dos participantes na fonte 1920x1080:
  // Host Alexander (esquerda na fonte): X ≈ 340
  // Convidada Dra. Bruna Faria (direita na fonte): X ≈ 1530
  const hostOrigX = props.hostCenterOriginalX ?? 340.0;
  const guestOrigX = props.guestCenterOriginalX ?? 1530.0;

  // Deslocamento horizontal para o Host na metade SUPERIOR (1080x960):
  const hostRawLeft = 540 - (hostOrigX * scale);
  const hostLeft = Math.max(1080 - scaledWidth, Math.min(0, hostRawLeft));

  // Deslocamento horizontal para a Convidada na metade INFERIOR (1080x960):
  const guestRawLeft = 540 - (guestOrigX * scale);
  const guestLeft = Math.max(1080 - scaledWidth, Math.min(0, guestRawLeft));

  // Deslocamento vertical para manter enquadramento natural de busto/cabeça
  const hostTop = -120;
  const guestTop = -140;

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#050811",
        overflow: "hidden",
        width: 1080,
        height: 1920,
      }}
    >
      {/* METADE SUPERIOR: Host Alexander (da esquerda da fonte original) */}
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          width: 1080,
          height: 960,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            position: "absolute",
            top: `${hostTop}px`,
            left: `${hostLeft}px`,
            width: `${scaledWidth}px`,
            height: `${scaledHeight}px`,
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
      </div>

      {/* METADE INFERIOR: Convidada Dra. Bruna Faria (da direita da fonte original) */}
      <div
        style={{
          position: "absolute",
          top: 960,
          left: 0,
          width: 1080,
          height: 960,
          overflow: "hidden",
        }}
      >
        <div
          style={{
            position: "absolute",
            top: `${guestTop}px`,
            left: `${guestLeft}px`,
            width: `${scaledWidth}px`,
            height: `${scaledHeight}px`,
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
      </div>

      {/* FAIXA CENTRAL DE LEGENDAS (Apresentação simples, sem divisores decorativos, linhas ou sombras) */}
      <SubtitlesOverlay
        segments={segments}
        currentSermonSeconds={currentSermonSeconds}
        showSubtitles={props.showSubtitles}
        fontSize={props.subtitleFontSize}
        aspectRatio="9:16"
        layoutMode="split_two_person"
        customTop="960px"
        captionPreset={props.captionPreset}
        captionConfig={props.captionConfig}
        emphasisWords={props.emphasisWords}
        inPointSeconds={props.inPointSeconds}
        outPointSeconds={props.outPointSeconds}
      />

      {/* HUD TÉCNICO OVERLAY */}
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
