import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  OffthreadVideo,
  Sequence,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { useCaptionFonts } from "../captions/fonts";
import { BehindWordsOverlay, CoverOverlay, CutFlashes, HookIntro, InsertsOverlay, SplitFrameOverlay } from "./ShortformCustomGraphics";
import { ShortformScatterCaptions } from "./ShortformScatterCaptions";
import { ShortformSimpleCaptions } from "./ShortformSimpleCaptions";
import { ShortformStackedCaptions } from "./ShortformStackedCaptions";
import {
  BlendLayers,
  PHRASE_DEFAULTS,
  applyLook,
  captionBox,
  useBlendPart,
  useLookFonts,
  type CaptionLook,
  type HookLook,
  type PhraseLook,
} from "./textStyle";
import type { ShortformEditData, ShortformProps, ShortformTrackPoint, ShortformWord, StackedCue } from "./types";

const KaraokeCaptions: React.FC<{
  words: ShortformWord[];
  accent?: string;
  bottomPct?: number;
  look?: CaptionLook;
}> = ({ words, accent = "#ff7713", bottomPct = 24, look }) => {
  const perLine = look?.wordsPerLine ?? 3;
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const part = useBlendPart();
  const nowMs = (frame / fps) * 1000;

  const lines = React.useMemo(() => {
    const out: Array<{ words: ShortformWord[]; startMs: number; endMs: number }> = [];
    let cur: ShortformWord[] = [];
    for (const w of words) {
      cur.push(w);
      if (cur.length >= perLine || /[.,!?…]$/.test(w.text)) {
        out.push({ words: cur, startMs: cur[0].startMs, endMs: cur[cur.length - 1].endMs + 240 });
        cur = [];
      }
    }
    if (cur.length) {
      out.push({ words: cur, startMs: cur[0].startMs, endMs: cur[cur.length - 1].endMs + 320 });
    }
    return out;
  }, [words, perLine]);

  const active = lines.find((ln) => nowMs >= ln.startMs && nowMs <= ln.endMs);
  if (!active) return null;

  return (
    <div
      style={{
        position: "absolute",
        left: 72,
        right: 72,
        bottom: `${bottomPct}%`,
        display: "flex",
        flexWrap: "wrap",
        justifyContent: "center",
        alignItems: "baseline",
        gap: "8px 18px",
        pointerEvents: "none",
        zIndex: 55,
        ...(look ? captionBox(look, bottomPct, 72) : {}),
      }}
    >
      {active.words.map((w, idx) => {
        const startFrame = Math.round((w.startMs / 1000) * fps);
        const p = interpolate(frame, [startFrame, startFrame + 7], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
          easing: Easing.out(Easing.cubic),
        });
        const isCurrent = nowMs >= w.startMs && nowMs <= w.endMs + 90;
        const emphasized = Boolean(w.emphasized);
        return (
          <span
            key={idx}
            style={applyLook({
              fontFamily: "'Poppins', sans-serif",
              fontWeight: 900,
              fontSize: emphasized ? 68 : 61,
              lineHeight: 1.08,
              color: emphasized ? accent : isCurrent ? "#FFFFFF" : "rgba(255,255,255,0.88)",
              opacity: p,
              // Só sobe ao entrar; sem "scale" na palavra falada (o encolher depois dela era o tranco feio).
              transform: `translateY(${((1 - p) * 34).toFixed(1)}px)`,
              textShadow: emphasized
                ? `0 5px 24px ${accent}77, 0 4px 16px rgba(0,0,0,0.92)`
                : "0 5px 20px rgba(0,0,0,0.92)",
            }, look, { emph: emphasized, glowColor: emphasized ? accent : "#FFFFFF", part })}
          >
            {w.text}
          </span>
        );
      })}
    </div>
  );
};

type Phrase = { start: number; end: number };
const PHRASE_TAIL_SEC = 0.35;
const wordMidSec = (w: ShortformWord) => (w.startMs + w.endMs) / 2000;
const inPhrase = (w: ShortformWord, ph: Phrase) => wordMidSec(w) >= ph.start - 0.02 && wordMidSec(w) <= ph.end + 0.02;

/** Frase em destaque: some da legenda normal e entra com estilo, tamanho, cor, mesclagem e animação próprios. */
const PhraseCaptions: React.FC<{
  phrases: Phrase[];
  words: ShortformWord[];
  accent: string;
  bottomPct: number;
  look?: PhraseLook;
}> = ({ phrases, words, accent, bottomPct, look }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const part = useBlendPart();
  const tSec = frame / fps;
  const ph = phrases.find((p) => tSec >= p.start - 0.05 && tSec <= p.end + PHRASE_TAIL_SEC);
  if (!ph) return null;
  const list = words.filter((w) => inPhrase(w, ph));
  if (!list.length) return null;
  const anim = look?.anim ?? PHRASE_DEFAULTS.anim;
  const size = Math.round(61 * (look?.scale ?? PHRASE_DEFAULTS.scale));
  const startF = Math.round(ph.start * fps);
  const f = frame - startF;
  const enter = spring({ frame: f, fps, config: { damping: 14, stiffness: 190, mass: 0.7 } });
  const exit = interpolate(tSec, [ph.end + PHRASE_TAIL_SEC - 0.2, ph.end + PHRASE_TAIL_SEC], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  let blockOp = 1;
  let blockT = "";
  if (anim === "subir") {
    blockOp = Math.min(1, f / 5);
    blockT = `translateY(${((1 - enter) * 60).toFixed(1)}px)`;
  } else if (anim === "pop") {
    blockOp = Math.min(1, f / 3);
    blockT = `scale(${(0.7 + 0.3 * enter).toFixed(3)})`;
  } else if (anim === "fade") {
    blockOp = interpolate(f, [0, 8], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  } else if (anim === "impacto") {
    const k = interpolate(f, [0, 5], [1.35, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.out(Easing.cubic) });
    const amp = f < 9 ? 8 * (1 - f / 9) : 0;
    blockOp = Math.min(1, (f + 1) / 2);
    blockT = `translate(${(Math.sin(f * 2.7) * amp).toFixed(1)}px, ${(Math.cos(f * 2.1) * amp * 0.6).toFixed(1)}px) scale(${k.toFixed(3)})`;
  }
  const box = captionBox(look as CaptionLook | undefined, bottomPct, 72, blockT);
  return (
    <div
      style={{
        position: "absolute",
        left: 72,
        right: 72,
        bottom: `${look?.y ?? bottomPct}%`,
        display: "flex",
        flexWrap: "wrap",
        justifyContent: "center",
        alignItems: "baseline",
        gap: "6px 20px",
        pointerEvents: "none",
        zIndex: 56,
        opacity: Math.min(blockOp, exit),
        ...box,
        // A escala da frase é o tamanho da fonte (look.scale), não um transform no bloco.
        transform: blockT || undefined,
        transformOrigin: "50% 100%",
      }}
    >
      {list.map((w, i) => {
        const emph = Boolean(w.emphasized);
        let op = 1;
        let t = "";
        if (anim === "palavra") {
          const wf = frame - Math.round((w.startMs / 1000) * fps);
          const pop = spring({ frame: wf, fps, config: { damping: 13, stiffness: 220, mass: 0.6 } });
          op = wf < 0 ? 0 : Math.min(1, (wf + 1) / 3);
          t = `translateY(${((1 - pop) * 26).toFixed(1)}px) scale(${(0.72 + 0.28 * Math.min(1, pop)).toFixed(3)})`;
        }
        return (
          <span
            key={i}
            style={{
              display: "inline-block",
              opacity: op,
              transform: t || undefined,
              transformOrigin: "50% 100%",
              ...applyLook(
                {
                  fontFamily: "'Poppins', sans-serif",
                  fontWeight: 900,
                  fontSize: size,
                  lineHeight: 1.04,
                  textTransform: "uppercase",
                  color: emph ? look?.emphColor ?? accent : look?.color ?? PHRASE_DEFAULTS.color,
                  textShadow: "0 6px 26px rgba(0,0,0,0.9)",
                },
                look,
                { emph, glowColor: emph ? look?.emphColor ?? accent : look?.color ?? "#FFFFFF", part },
              ),
            }}
          >
            {w.text}
          </span>
        );
      })}
    </div>
  );
};

function interpolateTrackX(track: ShortformTrackPoint[] | undefined, tSec: number): number | null {
  if (!track || !track.length) return null;
  if (tSec <= track[0].t) return track[0].cx * 1920;
  if (tSec >= track[track.length - 1].t) return track[track.length - 1].cx * 1920;
  for (let i = 0; i < track.length - 1; i++) {
    const a = track[i];
    const b = track[i + 1];
    if (tSec >= a.t && tSec <= b.t) {
      const span = Math.max(0.001, b.t - a.t);
      const u = (tSec - a.t) / span;
      return (a.cx + (b.cx - a.cx) * u) * 1920;
    }
  }
  return 960;
}

function interpolateTrackY(track: ShortformTrackPoint[] | undefined, tSec: number): number | null {
  if (!track || !track.length) return null;
  const cy = (p: ShortformTrackPoint) => (typeof p.cy === "number" ? p.cy : 0.4);
  if (tSec <= track[0].t) return cy(track[0]);
  if (tSec >= track[track.length - 1].t) return cy(track[track.length - 1]);
  for (let i = 0; i < track.length - 1; i++) {
    const a = track[i];
    const b = track[i + 1];
    if (tSec >= a.t && tSec <= b.t) {
      const u = (tSec - a.t) / Math.max(0.001, b.t - a.t);
      return cy(a) + (cy(b) - cy(a)) * u;
    }
  }
  return null;
}

type ZoomCut = NonNullable<ShortformEditData["zoomCuts"]>[number];

/** Zoom ativo neste frame (ou null). */
function activeZoom(tSec: number, editData: ShortformEditData): ZoomCut | null {
  for (const zc of editData.zoomCuts || []) if (tSec >= zc.start && tSec <= zc.end) return zc;
  return null;
}

const EMPH_EASING = {
  suave: Easing.out(Easing.cubic),
  linear: Easing.linear,
  forte: Easing.out(Easing.exp),
  elastico: Easing.out(Easing.back(1.7)),
} as const;
const CLAMP = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
const IMPACT_SEC = 0.12;
const SHAKE_SEC = 0.28;

/** Fator de zoom de uma ênfase neste instante, conforme o efeito escolhido no painel. */
export function emphasisScale(tSec: number, zc: ZoomCut, fps: number): number {
  const target = zc.scale || 1.1;
  const t = tSec - zc.start;
  const left = zc.end - tSec;
  const seco = zc.curve === "seco";
  const frameSec = 1 / fps;
  const inSec = Math.max(frameSec, (zc.inMs ?? (seco ? 0 : 250)) / 1000);
  const easing = EMPH_EASING[zc.easing || "suave"] ?? EMPH_EASING.suave;
  switch (zc.effect || "pulso") {
    case "fixo":
      return target;
    case "entrada":
      return interpolate(t, [0, inSec], [1, target], { ...CLAMP, easing });
    case "empurrao":
      // Aproximação lenta pelo trecho inteiro (a intensidade é o ponto final).
      return interpolate(t, [0, Math.max(inSec, zc.end - zc.start)], [1, target], { ...CLAMP, easing: Easing.inOut(Easing.sin) });
    case "impacto": {
      const over = 1 + (target - 1) * 1.35;
      if (t < IMPACT_SEC) return interpolate(t, [0, Math.min(IMPACT_SEC, Math.max(frameSec, inSec))], [1, over], { ...CLAMP, easing: Easing.out(Easing.cubic) });
      return interpolate(t, [IMPACT_SEC, IMPACT_SEC + 0.2], [over, target], { ...CLAMP, easing: Easing.out(Easing.cubic) });
    }
    default: {
      const zIn = interpolate(t, [0, seco ? frameSec : inSec], [1, target], { ...CLAMP, easing });
      const zOut = interpolate(left, [0, seco ? frameSec : 0.22], [1, target], CLAMP);
      return Math.min(zIn, zOut);
    }
  }
}

/** Tremor curto do efeito "impacto" (px no quadro 1080×1920). */
function emphasisShake(tSec: number, editData: ShortformEditData): { x: number; y: number } {
  const zc = activeZoom(tSec, editData);
  if (!zc || zc.effect !== "impacto") return { x: 0, y: 0 };
  const t = tSec - zc.start;
  if (t < 0 || t > SHAKE_SEC) return { x: 0, y: 0 };
  const amp = 9 * (1 - t / SHAKE_SEC);
  return { x: Math.sin(t * 95) * amp, y: Math.cos(t * 71) * amp * 0.6 };
}

function computeDynamicScale(frame: number, fps: number, durationInFrames: number, editData: ShortformEditData): number {
  const elems = editData.elements || editData.style?.elements || {};
  const tSec = frame / fps;
  let scale = 1.0;

  if (elems.zoomAuto !== false) {
    scale += interpolate(frame, [0, Math.max(60, durationInFrames)], [0, 0.045], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
  }

  // A lista já vem filtrada pelo modo (off / todas as emendas / só trechos marcados) no edit-data.
  const zc = activeZoom(tSec, editData);
  if (zc) scale *= emphasisScale(tSec, zc, fps);
  void elems;
  return scale;
}

/** Vídeo da composição: um arquivo único (render) ou a sequência de trechos do proxy (prévia ao vivo). */
const SourceVideo: React.FC<{
  props: ShortformProps;
  startFromFrame: number;
  style: React.CSSProperties;
}> = ({ props, startFromFrame, style }) => {
  const { fps } = useVideoConfig();
  const segments = props.segments;
  if (!segments || !segments.length) {
    return <OffthreadVideo src={staticFile(props.videoSrc)} trimBefore={startFromFrame} style={style} />;
  }
  const audio = props.audioSegments && props.audioSegments.length ? props.audioSegments : null;
  // Fronteiras em frames acumulando segundos (não durações arredondadas), para imagem e áudio somarem igual.
  const place = (list: { durSec: number }[]) => {
    let acc = 0;
    return list.map((seg) => {
      const from = Math.round(acc * fps);
      acc += seg.durSec;
      return { from, dur: Math.max(1, Math.round(acc * fps) - from) };
    });
  };
  const vPos = place(segments);
  const aPos = audio ? place(audio) : [];
  return (
    <>
      {segments.map((seg, i) => (
        <Sequence key={`v${i}`} from={vPos[i].from} durationInFrames={vPos[i].dur} premountFor={fps}>
          <OffthreadVideo src={seg.src} trimBefore={Math.round(seg.fromSec * fps)} style={style} muted={Boolean(audio)} />
        </Sequence>
      ))}
      {audio?.map((seg, i) => (
        <Sequence key={`a${i}`} from={aPos[i].from} durationInFrames={aPos[i].dur} premountFor={fps}>
          <Audio src={seg.src} trimBefore={Math.round(seg.fromSec * fps)} />
        </Sequence>
      ))}
    </>
  );
};

export const ShortformComposition: React.FC<ShortformProps> = (props) => {
  const fontsReady = useCaptionFonts(["poppins", "playfair", "lora", "inter", "widescreen"]);
  const frame = useCurrentFrame();
  const { fps, durationInFrames, width, height } = useVideoConfig();

  const editData: ShortformEditData = props.editData || {};
  const styleCfg = editData.style || {};
  const elems = editData.elements || styleCfg.elements || {};
  const accent = editData.captionConfig?.accent || editData.hook?.accent || styleCfg.accent || "#ff7713";
  const capLook = editData.captionConfig?.look as CaptionLook | undefined;
  const hookLook = editData.hook?.look as HookLook | undefined;
  const capAccent = capLook?.emphColor || accent;
  const phraseLook = editData.phraseLook as PhraseLook | undefined;
  const phrases = Array.isArray(editData.phrases) ? editData.phrases : [];
  const lookFontsReady = useLookFonts([
    capLook?.font, capLook?.emphFont, hookLook?.font, hookLook?.emphFont, hookLook?.labelFont, phraseLook?.font, phraseLook?.emphFont,
  ]);
  const capStyle = (editData.captionStyle || styleCfg.captions || "karaoke") as string;
  const allWords: ShortformWord[] = Array.isArray(props.captions) ? props.captions : [];
  // As palavras de uma frase em destaque saem da legenda normal (a frase entra no lugar delas).
  const words = React.useMemo(
    () => (phrases.length ? allWords.filter((w) => !phrases.some((ph) => inPhrase(w, ph))) : allWords),
    [allWords, phrases],
  );
  const cues: StackedCue[] = Array.isArray(props.cues) ? props.cues : [];

  const proxyOffsetSec = Math.max(0, (props.inPointSeconds || 0) - (props.proxyHeadroomStart || 0));
  const startFromFrame = Math.round(proxyOffsetSec * fps);
  const clipSec = frame / fps;

  let camX = props.staticCameraX ?? 955;
  if (Array.isArray(props.scenes) && props.scenes.length) {
    const activeScene = props.scenes.find((s: any) => frame >= s.startFrame && frame < s.endFrame);
    if (activeScene) camX = activeScene.cameraX;
  } else if (elems.tracking && Array.isArray(props.track) && props.track.length) {
    const tracked = interpolateTrackX(props.track, clipSec);
    if (tracked !== null) camX = tracked;
  }

  const dynScale = computeDynamicScale(frame, fps, durationInFrames, editData);
  const shake = emphasisShake(clipSec, editData);
  const zoomTransform = `translate(${shake.x.toFixed(1)}px, ${shake.y.toFixed(1)}px) scale(${dynScale.toFixed(4)})`;
  const cover = Boolean(props.coverMode);
  const videoWidth169 = 1920 * (16 / 9);
  const scale169 = 1920 / 1080;
  const rawLeft = 540 - camX * scale169;
  const videoLeft = Math.max(1080 - videoWidth169, Math.min(0, rawLeft));
  // Fonte horizontal sem plano manual: com enquadramento automático (track) recorta no rosto; sem ele, centro.
  const autoFraming = Boolean(elems.tracking && Array.isArray(props.track) && props.track.length);
  const usePortraitContain = Boolean(props.isPortraitSource || (props.containSource && !autoFraming));

  // Ponto de ancoragem do zoom (% do quadro 9:16). Rosto: posição do tracking na imagem enquadrada.
  const zoomOrigin = (() => {
    const zc = activeZoom(clipSec, editData);
    const a = zc?.anchor;
    if (!zc || !a) return "50% 42%";
    if (a === "center") return "50% 50%";
    if (a === "upper") return "50% 33%";
    if (a === "free") return `${zc.x ?? 50}% ${zc.y ?? 40}%`;
    const tx = interpolateTrackX(props.track, clipSec);
    const ty = interpolateTrackY(props.track, clipSec);
    if (tx === null) return "50% 33%";
    const fx = usePortraitContain ? (tx / 1920) * 100 : ((videoLeft + tx * scale169) / 1080) * 100;
    const fy = ty === null ? 33 : Math.max(15, Math.min(70, ty * 100));
    return `${Math.max(10, Math.min(90, fx)).toFixed(1)}% ${fy.toFixed(1)}%`;
  })();

  const hasMatte = Array.isArray(props.mattingOverlays) && props.mattingOverlays.some((m: any) => !m.fallback && m.matteSrc);
  const activeCueInsert = (editData.splitInserts || []).find((c) => clipSec >= c.start && clipSec <= c.end);
  const activeSplitVid = (editData.splitVideos || []).find((c) => clipSec >= c.start && clipSec <= c.end);
  const activeSplitSrc = activeSplitVid?.src || activeCueInsert?.src;
  // Flash + whoosh só com o elemento "Flash nos cortes" ligado, e espaçados (>= 3 s): as
  // micro-emendas da remoção de pausas nunca piscam em sequência.
  const cutFrames = React.useMemo(() => {
    if (elems.flashCut !== true) return [];
    const cand =
      Array.isArray(editData.zoomCuts) && editData.zoomCuts.length
        ? editData.zoomCuts.map((z) => Math.round(z.start * fps))
        : Array.isArray(props.cutFrames)
          ? props.cutFrames
          : [];
    const out: number[] = [];
    for (const f of cand) {
      if (f > 0 && (!out.length || f - out[out.length - 1] >= 3 * fps)) out.push(f);
    }
    return out;
  }, [props.cutFrames, elems.flashCut, editData.zoomCuts, fps]);

  const hookActive = Boolean(
    editData.hook?.enabled !== false &&
      editData.hook?.text &&
      editData.hook?.style !== "none" &&
      clipSec <= (hookLook?.endSec ?? (editData.hook?.endSec || 4.2)),
  );
  const captionBottomPct = hookActive ? 25 : 22;
  const phraseActive = phrases.some((ph) => clipSec >= ph.start - 0.05 && clipSec <= ph.end + PHRASE_TAIL_SEC);

  return (
    <AbsoluteFill style={{ backgroundColor: "#06080F", overflow: "hidden", opacity: fontsReady && lookFontsReady ? 1 : 0.99 }}>
      <AbsoluteFill
        style={{
          transform: zoomTransform,
          transformOrigin: zoomOrigin,
          overflow: "hidden",
        }}
      >
        {usePortraitContain ? (
          <SourceVideo props={props} startFromFrame={startFromFrame} style={{ width, height, objectFit: "cover" }} />
        ) : (
          <div style={{ position: "absolute", top: 0, left: `${videoLeft}px`, width: `${videoWidth169}px`, height: "100%" }}>
            <SourceVideo props={props} startFromFrame={startFromFrame} style={{ width: "100%", height: "100%" }} />
          </div>
        )}
      </AbsoluteFill>

      {!cover && Array.isArray(editData.behind) && editData.behind.length > 0 && (
        <BehindWordsOverlay entries={editData.behind} accent={accent} />
      )}

      {hasMatte &&
        props.mattingOverlays!.map((ov: any, i: number) =>
          ov.fallback || !ov.matteSrc ? null : (
            <Sequence key={i} from={ov.startFrame} durationInFrames={Math.max(1, ov.endFrame - ov.startFrame)}>
              <AbsoluteFill
                style={{
                  transform: zoomTransform,
                  transformOrigin: zoomOrigin,
                  zIndex: 22,
                  pointerEvents: "none",
                }}
              >
                <div style={{ position: "absolute", top: 0, left: `${videoLeft}px`, width: `${videoWidth169}px`, height: "100%" }}>
                  <OffthreadVideo src={staticFile(ov.matteSrc)} style={{ width: "100%", height: "100%" }} transparent />
                </div>
              </AbsoluteFill>
            </Sequence>
          ),
        )}

      {!cover && (<>
      <SplitFrameOverlay
        mode={editData.split?.mode}
        accent={accent}
        activeCue={activeCueInsert?.label}
        activeSrc={activeSplitSrc}
      />
      {Array.isArray(editData.inserts) && editData.inserts.length > 0 && (
        <InsertsOverlay entries={editData.inserts} />
      )}
      <AbsoluteFill
        style={{
          background:
            // Só na base, atrás das legendas. Sem vinheta no topo: o hook usa a própria sombra/fundo.
            "linear-gradient(180deg, rgba(6,8,15,0) 58%, rgba(6,8,15,0.72) 100%)",
          pointerEvents: "none",
          zIndex: 30,
        }}
      />

      </>)}
      {cover && <CoverOverlay editData={editData} accent={accent} look={hookLook} fallbackTitle={props.title} />}

      {!cover && editData.hook?.text && editData.hook?.enabled !== false && (
        <BlendLayers blend={hookLook?.blend} emphBlend={hookLook?.emphBlend} zIndex={60}>
        <HookIntro
          text={editData.hook.text}
          label={editData.hook.label}
          styleMode={editData.hook.style || "outline"}
          accent={accent}
          endSec={editData.hook.endSec || 4.2}
          lines={editData.hook.lines}
          accentLine={editData.hook.accentLine}
          look={hookLook}
        />
        </BlendLayers>
      )}

      {!cover && (<>
      <BlendLayers blend={capLook?.blend} emphBlend={capLook?.emphBlend} zIndex={55}>
      {editData.captionsEnabled !== false && capStyle !== "none" && capStyle === "stacked" && cues.length > 0 && !phraseActive && (
        <ShortformStackedCaptions cues={cues} accent={capAccent} bottomPct={captionBottomPct} look={capLook} />
      )}
      {editData.captionsEnabled !== false && capStyle === "karaoke" && (
        <KaraokeCaptions words={words} accent={capAccent} bottomPct={captionBottomPct} look={capLook} />
      )}
      {editData.captionsEnabled !== false && capStyle === "scatter" && (
        <ShortformScatterCaptions words={words} accent={capAccent} look={capLook} />
      )}
      {editData.captionsEnabled !== false && (capStyle === "simples" || capStyle === "serifada" || capStyle === "classica") && (
        <ShortformSimpleCaptions words={words} variant={capStyle} accent={capAccent} bottomPct={captionBottomPct} look={capLook} />
      )}
      </BlendLayers>
      {phrases.length > 0 && (
        <BlendLayers blend={phraseLook?.blend} emphBlend={phraseLook?.emphBlend} zIndex={56}>
          <PhraseCaptions phrases={phrases} words={allWords} accent={capAccent} bottomPct={captionBottomPct} look={phraseLook} />
        </BlendLayers>
      )}

      <CutFlashes cutFrames={cutFrames} />
      </>)}
      {!cover && editData.soundtrack?.enabled && editData.soundtrack?.file && (
        <Audio
          src={staticFile(editData.soundtrack.file)}
          volume={(f) =>
            interpolate(
              f,
              [0, 20, Math.max(21, durationInFrames - 40), Math.max(22, durationInFrames)],
              [0, editData.soundtrack?.volume ?? 0.045, editData.soundtrack?.volume ?? 0.045, 0],
              { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
            )
          }
        />
      )}
      {!cover && props.sfxSrc && <Audio src={staticFile(props.sfxSrc)} />}
    </AbsoluteFill>
  );
};
