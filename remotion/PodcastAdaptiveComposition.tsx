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
import { PodcastAdaptiveProps } from "./types";
import { SubtitlesOverlay } from "./SubtitlesOverlay";
import { HudOverlay } from "./HudOverlay";
import { allSubtitlesMap } from "./subtitles/index";
import { ivpcastSegmentsMap, IVPCastSegment } from "./framing/ivpcast_segments";
import { CAPTION_PRESET } from "./styles/captionPreset";
import {Cover, Cutaway, EditAccent, ForegroundMatteLayer, pictureMotion} from "./EditTreatment";
import { OpeningHookOverlay, hookVisible } from "./OpeningHook";
import { isEditAccentActive } from "./captions";

interface NormalizedSegment {
  startFrame?: number;
  endFrame?: number;
  startSeconds: number;
  endSeconds: number;
  sourceShotType: "camera_aberta" | "camera_fechada" | string;
  activeSpeaker: "host" | "guest" | "guest_female" | string;
  speakerName: string;
  cameraX: number;
  topCameraX: number;
  topScale: number;
  topOffsetY: number;
  defaultLayout: "split" | "full_vertical" | string;
  label: string;
}

export const PodcastAdaptiveComposition: React.FC<PodcastAdaptiveProps> = (props) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  // Playhead relativo do corte
  const currentClipSeconds = frame / fps;
  const totalClipDurationSeconds = Math.max(0.1, props.outPointSeconds - props.inPointSeconds);

  // Timecode absoluto da gravação original
  const currentSermonSeconds = props.inPointSeconds + currentClipSeconds;

  // Offset no arquivo proxy
  const proxyOffsetSeconds = Math.max(0, props.inPointSeconds - props.proxyHeadroomStart);
  const startFromFrameInProxy = Math.round(proxyOffsetSeconds * fps);

  // Legendas oficiais sincronizadas (prioriza mapa remapeado se fornecido em montagem)
  const subtitlesList = props.subtitleSegments ?? (allSubtitlesMap[props.clipId] || []);

  // Obtenção dos segmentos de enquadramento (prioriza props.segments, fallback para ivpcastSegmentsMap)
  const rawSegments: any[] =
    props.segments ?? ivpcastSegmentsMap[props.clipId] ?? [];

  const normalizedSegments: NormalizedSegment[] = rawSegments.map((s: any) => ({
    startFrame: s.startFrame,
    endFrame: s.endFrame,
    startSeconds: s.startSeconds ?? s.start_seconds ?? 0,
    endSeconds: s.endSeconds ?? s.end_seconds ?? 0,
    sourceShotType: s.sourceShotType ?? s.source_shot_type ?? "camera_fechada",
    activeSpeaker: s.activeSpeaker ?? s.active_speaker ?? "unknown",
    speakerName: s.speakerName ?? s.speaker_name ?? s.activeSpeaker ?? s.active_speaker ?? "Falante",
    cameraX: s.cameraX ?? s.camera_x ?? 476.0,
    topCameraX: s.topCameraX ?? s.top_camera_x ?? s.cameraX ?? 476.0,
    topScale: s.topScale ?? s.top_scale ?? 1.40,
    topOffsetY: s.topOffsetY ?? s.top_offset_y ?? -80,
    defaultLayout: s.defaultLayout ?? s.default_layout ?? "full_vertical",
    label: s.label ?? "",
  }));

  // Identificação do segmento ativo no frame atual
  let activeSegment: NormalizedSegment | undefined = undefined;
  if (normalizedSegments.length > 0) {
    activeSegment = normalizedSegments.find((s) => {
      if (s.startFrame !== undefined && s.endFrame !== undefined) {
        return frame >= s.startFrame && frame < s.endFrame;
      }
      return currentSermonSeconds >= s.startSeconds - 0.005 && currentSermonSeconds < s.endSeconds - 0.005;
    });

    if (!activeSegment) {
      if (currentSermonSeconds <= normalizedSegments[0].startSeconds) {
        activeSegment = normalizedSegments[0];
      } else {
        activeSegment = normalizedSegments[normalizedSegments.length - 1];
      }
    }
  }

  // Identificação do tipo de câmera e layout:
  // - Câmera Aberta: SEMPRE MODO SPLIT (Topo: Falante Ativo com Zoom + Base: Geral 16:9)
  // - Câmera Fechada:
  //     - Se closedShotLayout === 'split': MODO SPLIT (Topo: Convidado Ativo + Base: Convidados 16:9)
  //     - Se closedShotLayout === 'full_vertical': MODO INDIVIDUAL FULL VERTICAL (1080x1920)
  const isCameraAberta =
    activeSegment?.sourceShotType === "camera_aberta" ||
    activeSegment?.sourceShotType === "wide_two_shot";

  const closedLayoutChoice = props.closedShotLayout ?? "full_vertical";
  const useSplitLayout = isCameraAberta || closedLayoutChoice === "split";
  const hasMatteOverlays = Boolean(props.mattingOverlays?.some((ov) => !ov.fallback && ov.matteSrc));

  // Dimensões do Modo Split (Modo C)
  const topHeight = Math.round(1920 * (props.topHeightPercent ?? 0.6833)); // ~1312px
  const bottomHeight = 1920 - topHeight;                                  // ~608px

  // =========================================================================
  // CENÁRIO 1: LAYOUT INDIVIDUAL FULL VERTICAL (1080x1920)
  // Utilizado na Câmera Fechada quando closedShotLayout === 'full_vertical'
  // Fechado só no falante ativo (Nicholas ou Aninha) sem painel inferior
  // =========================================================================
  if (!useSplitLayout) {
    const cameraX = activeSegment?.cameraX ?? 476.0;
    const videoWidth = 1920 * (16 / 9); // 3413.33px
    const scale = 1920 / 1080;          // 1.7777...
    const guestOffset = activeSegment?.activeSpeaker === "guest" || activeSegment?.activeSpeaker === "guest_female"
      ? (props.guestHorizontalOffsetPx ?? 0) : 0;
    const rawLeft = 540 - cameraX * scale + guestOffset;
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
        {/* Camada de Vídeo Fixo (100% da tela) */}
        <div
          style={{
            position: "absolute",
            top: 0,
            left: `${videoLeft}px`,
            ...pictureMotion(props.editStyle, frame),
            transformOrigin: `${540-videoLeft}px center`,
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

        {/* Gradiente Oficial de Contraste Vertical */}
        <AbsoluteFill
          style={{
            background: CAPTION_PRESET.contrastGradient,
            pointerEvents: "none",
            zIndex: 10,
          }}
        />

        {props.sfxSrc && <Audio src={staticFile(props.sfxSrc)} />}

        {/* Legendas Oficiais em Y = 1110px */}
        <SubtitlesOverlay
          segments={subtitlesList}
          currentSermonSeconds={currentSermonSeconds}
          showSubtitles={props.showSubtitles}
          fontSize={props.subtitleFontSize}
          aspectRatio="9:16"
          captionPreset={props.captionPreset}
          captionConfig={props.captionConfig}
          emphasisWords={props.emphasisWords}
          layoutMode="full_vertical"
          hookVisible={
            Boolean(props.openingHook) && hookVisible(frame, fps, durationInFrames)
          }
          accentVisible={isEditAccentActive(props.editStyle, frame)}
          inPointSeconds={props.inPointSeconds}
          outPointSeconds={props.outPointSeconds}
        />

        {props.sfxSrc && <Audio src={staticFile(props.sfxSrc)} />}

      {props.editStyle && <><Cutaway props={props}/><EditAccent edit={props.editStyle} mattingOverlays={props.mattingOverlays} /></>}
        <ForegroundMatteLayer
          overlays={props.mattingOverlays}
          innerStyle={{
            position: "absolute",
            top: 0,
            left: `${videoLeft}px`,
            ...pictureMotion(props.editStyle, frame),
            transformOrigin: `${540 - videoLeft}px center`,
            width: `${videoWidth}px`,
            height: "100%",
          }}
        />
      {frame === 0 && props.openingHook && <Cover props={props} />}
      {props.openingHook && <OpeningHookOverlay hook={props.openingHook} />}

        {/* HUD Técnico Condicional */}
        {props.showHud && (
          <>
            <div
              style={{
                position: "absolute",
                top: 24,
                left: 24,
                padding: "8px 16px",
                backgroundColor: "rgba(10, 16, 30, 0.88)",
                border: "1px solid rgba(56, 189, 248, 0.5)",
                borderRadius: "6px",
                color: "#38bdf8",
                fontFamily: "monospace",
                fontSize: "12px",
                fontWeight: 600,
                letterSpacing: "0.04em",
                lineHeight: "1.5",
                zIndex: 30,
              }}
            >
              <div>MODO: <strong>FECHADO SÓ NO FALANTE (FULL VERTICAL 9:16)</strong></div>
              <div style={{ color: "#f8fafc" }}>
                PLANO: CÂMERA FECHADA (2 CONVIDADOS) | FALANTE: <span style={{ color: "#fbbf24" }}>{activeSegment?.speakerName?.toUpperCase() ?? "CONVIDADO"}</span> (camX: {cameraX.toFixed(1)}px)
              </div>
            </div>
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
          </>
        )}
      </AbsoluteFill>
    );
  }

  // =========================================================================
  // CENÁRIO 2: MODO SPLIT (TOPO: FALANTE ATIVO + BASE: ÂNGULO COMPLETO 16:9)
  // Utilizado:
  // - Obrigatoriamente na Câmera Aberta (Host / Convidado / Convidada + Base Geral)
  // - Na Câmera Fechada quando closedShotLayout === 'split' (Convidado / Convidada + Base Convidados)
  // =========================================================================
  const speaker = activeSegment?.activeSpeaker ?? "guest";
  let cameraX = activeSegment?.topCameraX ?? activeSegment?.cameraX;
  if (!cameraX || cameraX <= 0) {
    if (isCameraAberta) {
      if (speaker === "host") cameraX = 355.0;
      else if (speaker === "guest_female") cameraX = 1752.0;
      else cameraX = 1546.0;
    } else {
      if (speaker === "guest_female") cameraX = 1391.0;
      else cameraX = 476.0;
    }
  }

  const topScale = activeSegment?.topScale ?? (isCameraAberta ? (speaker === "host" ? 1.55 : 1.75) : 1.40);
  const topOffsetY = activeSegment?.topOffsetY ?? (isCameraAberta ? -100 : -80);

  const showWideContext = isCameraAberta && speaker === "unknown";
  const topScaledWidth = 1920 * topScale;
  const topScaledHeight = 1080 * topScale;
  const guestOffset = speaker === "guest" || speaker === "guest_female"
    ? (props.guestHorizontalOffsetPx ?? 0) : 0;
  const topRawLeft = (1080 / 2) - (cameraX * topScale) + guestOffset;
  const topVideoLeft = Math.max(1080 - topScaledWidth, Math.min(0, topRawLeft));

  const shotLabel = isCameraAberta ? "CÂMERA ABERTA (3 PESSOAS)" : "CÂMERA FECHADA (2 CONVIDADOS)";
  const bottomLabel = isCameraAberta ? "PLANO GERAL 16:9 COMPLETO" : "PLANO CONVIDADOS 16:9 COMPLETO";

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#050811",
        overflow: "hidden",
        width: 1080,
        height: 1920,
      }}
    >
      {/* -----------------------------------------------------------------
          PAINEL SUPERIOR (~68% / 1312px): Falante Ativo com Zoom
         ----------------------------------------------------------------- */}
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
            top: `${topOffsetY}px`,
            left: `${topVideoLeft}px`,
            ...pictureMotion(props.editStyle, frame),
            transformOrigin: `${540-topVideoLeft}px center`,
            width: `${topScaledWidth}px`,
            height: `${topScaledHeight}px`,
            ...(showWideContext ? {inset:0, width:"100%", height:"100%", transform:"none"} : {}),
          }}
        >
          {hasMatteOverlays ? (
            <OffthreadVideo
              src={staticFile(props.videoSrc)}
              trimBefore={startFromFrameInProxy}
              style={{
                width: "100%",
                height: "100%",
                objectFit: showWideContext ? "contain" : "fill",
              }}
            />
          ) : (
            <Video
              src={staticFile(props.videoSrc)}
              startFrom={startFromFrameInProxy}
              style={{
                width: "100%",
                height: "100%",
                objectFit: showWideContext ? "contain" : "fill",
              }}
            />
          )}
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

        {/* HUD Técnico no Topo */}
        {props.showHud && (
          <div
            style={{
              position: "absolute",
              top: 24,
              left: 24,
              padding: "8px 16px",
              backgroundColor: "rgba(10, 16, 30, 0.88)",
              border: "1px solid rgba(56, 189, 248, 0.5)",
              borderRadius: "6px",
              color: "#38bdf8",
              fontFamily: "monospace",
              fontSize: "12px",
              fontWeight: 600,
              letterSpacing: "0.04em",
              lineHeight: "1.5",
              zIndex: 30,
            }}
          >
            <div>MODO: <strong>SPLIT (TOPO FECHADO + BASE 16:9 COMPLETA)</strong></div>
            <div style={{ color: "#f8fafc" }}>
              PLANO: {shotLabel} | FALANTE: <span style={{ color: "#fbbf24" }}>{activeSegment?.speakerName?.toUpperCase() ?? "FALANTE"}</span> (camX: {cameraX.toFixed(1)}px | scale: {topScale.toFixed(2)})
            </div>
          </div>
        )}
      </div>

      {/* -----------------------------------------------------------------
          DIVISÃO LIMPA (SEM LINHA CIANO, SEM GLOW, SEM SOMBRA)
          PAINEL INFERIOR (~32% / 608px): Ângulo Completo 16:9 Íntegro
         ----------------------------------------------------------------- */}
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
          muted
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
            {bottomLabel}
          </div>
        )}
      </div>

      {/* -----------------------------------------------------------------
          LEGENDAS PADRONIZADAS (CAPTION_PRESET) NA ZONA DE TRANSIÇÃO
         ----------------------------------------------------------------- */}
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
          segments={subtitlesList}
          currentSermonSeconds={currentSermonSeconds}
          showSubtitles={props.showSubtitles}
          fontSize={props.subtitleFontSize}
          aspectRatio="9:16"
          layoutMode="split_adaptive"
          captionPreset={props.captionPreset}
          captionConfig={props.captionConfig}
          emphasisWords={props.emphasisWords}
          hookVisible={
            Boolean(props.openingHook) && hookVisible(frame, fps, durationInFrames)
          }
          accentVisible={isEditAccentActive(props.editStyle, frame)}
          inPointSeconds={props.inPointSeconds}
          outPointSeconds={props.outPointSeconds}
          customTop={props.openingHook && hookVisible(frame, fps, durationInFrames) ? '0%' : props.splitSubtitleTop}
        />
      </div>

      {props.sfxSrc && <Audio src={staticFile(props.sfxSrc)} />}

      {props.editStyle && <><Cutaway props={props}/><EditAccent edit={props.editStyle} mattingOverlays={props.mattingOverlays} /></>}
      <ForegroundMatteLayer
        overlays={props.mattingOverlays}
        outerClipStyle={{ width: 1080, height: topHeight, top: 0, left: 0 }}
        innerStyle={{
          position: "absolute",
          top: `${topOffsetY}px`,
          left: `${topVideoLeft}px`,
          ...pictureMotion(props.editStyle, frame),
          transformOrigin: `${540 - topVideoLeft}px center`,
          width: `${topScaledWidth}px`,
          height: `${topScaledHeight}px`,
          ...(showWideContext ? { inset: 0, width: "100%", height: "100%", transform: "none" } : {}),
        }}
        objectFit={showWideContext ? "contain" : "fill"}
      />
      {frame === 0 && props.openingHook && <Cover props={props} />}
      {props.openingHook && <OpeningHookOverlay hook={props.openingHook} />}

      {/* HUD Técnico Completo */}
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
