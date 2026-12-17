import React from "react";
import { AbsoluteFill, Audio, Img, Sequence, interpolate, staticFile, Easing } from "remotion";
import type { ShortformImage, ShortformTransition } from "./types";

/** Altura da faixa da imagem na tela dividida (de 1920). A pessoa fica nos outros 1160 px. */
export const IMG_BAND = 760;

export function activeImage(images: ShortformImage[] | undefined, sec: number): ShortformImage | null {
  if (!Array.isArray(images)) return null;
  return images.find((im) => im.src && sec >= im.start && sec < im.end) ?? null;
}

/**
 * Janela do vídeo quando há imagem em cima ou embaixo: o quadro 9:16 inteiro desliza para o rosto (faceY, 0–1)
 * ficar a ~42% da altura que sobrou, sem nunca descobrir a borda da janela.
 */
export function splitWindow(layout: "top" | "bottom", faceY: number) {
  const top = layout === "top" ? IMG_BAND : 0;
  const height = 1920 - IMG_BAND;
  const want = top + 0.42 * height - faceY * 1920;
  const offset = Math.max(top + height - 1920, Math.min(top, want));
  return { top, height, inner: offset - top };
}

/** Imagem da tela dividida: faixa (top/bottom) ou quadro todo (full), com aproximação lenta e crédito pequeno. */
export const ImageBand: React.FC<{ image: ShortformImage; sec: number; showCredit?: boolean }> = ({ image, sec, showCredit = true }) => {
  const full = image.layout === "full";
  const p = Math.max(0, Math.min(1, (sec - image.start) / Math.max(0.5, image.end - image.start)));
  const scale = 1 + 0.08 * p;
  const box: React.CSSProperties = full
    ? { position: "absolute", inset: 0 }
    : { position: "absolute", left: 0, width: 1080, height: IMG_BAND, top: image.layout === "bottom" ? 1920 - IMG_BAND : 0 };
  return (
    <div style={{ ...box, overflow: "hidden", zIndex: full ? 26 : 24, background: "#06080F" }}>
      <Img
        src={image.src.startsWith("http") ? image.src : staticFile(image.src)}
        style={{ width: "100%", height: "100%", objectFit: "cover", transform: `scale(${scale.toFixed(4)})`, transformOrigin: "50% 50%" }}
      />
      {!full && (
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            height: 4,
            background: "rgba(6,8,15,0.9)",
            ...(image.layout === "bottom" ? { top: 0 } : { bottom: 0 }),
          }}
        />
      )}
      {showCredit && image.credit && (
        <div
          style={{
            position: "absolute",
            right: 18,
            ...(image.layout === "bottom" ? { bottom: 18 } : { top: full ? 120 : 18 }),
            padding: "4px 10px",
            borderRadius: 6,
            background: "rgba(0,0,0,0.45)",
            color: "rgba(255,255,255,0.8)",
            fontFamily: "Inter, Arial, sans-serif",
            fontSize: 20,
            maxWidth: 520,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {image.credit}
        </div>
      )}
    </div>
  );
};

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

/** Transição mais próxima que está agindo neste frame (as janelas não se sobrepõem: o backend espaça). */
function current(list: ShortformTransition[], frame: number, fps: number) {
  let best: { t: ShortformTransition; d: number } | null = null;
  for (const t of list) {
    const d = frame - Math.round(t.at * fps);
    if (d >= -8 && d <= 9 && (!best || Math.abs(d) < Math.abs(best.d))) best = { t, d };
  }
  return best;
}

/** Transformação e filtro do vídeo durante a transição (chicote, zoom soco, glitch, flash). */
export function transitionStyle(list: ShortformTransition[] | undefined, frame: number, fps: number): React.CSSProperties | undefined {
  if (!Array.isArray(list) || !list.length) return undefined;
  const hit = current(list, frame, fps);
  if (!hit) return undefined;
  const { t, d } = hit;
  if (t.effect === "whip") {
    if (d < -5 || d > 5) return undefined;
    const x = d < 0 ? interpolate(d, [-5, 0], [0, -300], { ...clamp, easing: Easing.in(Easing.cubic) }) : interpolate(d, [0, 5], [300, 0], { ...clamp, easing: Easing.out(Easing.cubic) });
    const blur = 24 * (1 - Math.abs(d) / 5);
    return { transform: `translateX(${x.toFixed(1)}px) scale(1.08)`, filter: `blur(${blur.toFixed(1)}px)` };
  }
  if (t.effect === "zoom") {
    if (d < -5 || d > 7) return undefined;
    const s = d < 0 ? interpolate(d, [-5, 0], [1, 1.28], { ...clamp, easing: Easing.in(Easing.quad) }) : interpolate(d, [0, 7], [1.28, 1], { ...clamp, easing: Easing.out(Easing.cubic) });
    const blur = d < 0 ? interpolate(d, [-5, 0], [0, 9], clamp) : interpolate(d, [0, 7], [9, 0], clamp);
    return { transform: `scale(${s.toFixed(4)})`, transformOrigin: "50% 40%", filter: `blur(${blur.toFixed(1)}px)` };
  }
  if (t.effect === "glitch") {
    if (d < -3 || d > 4) return undefined;
    const j = ((frame * 7919) % 5) - 2;
    return { transform: `translateX(${j * 9}px)`, filter: `contrast(1.35) saturate(1.6) hue-rotate(${j * 25}deg)` };
  }
  if (t.effect === "flash") {
    if (d < -2 || d > 6) return undefined;
    const o = d < 0 ? interpolate(d, [-2, 0], [0, 1], clamp) : interpolate(d, [0, 6], [1, 0], clamp);
    return { filter: `brightness(${(1 + 0.7 * o).toFixed(3)}) blur(${(o * 10).toFixed(1)}px)` };
  }
  return undefined;
}

/** Camadas por cima do vídeo (luz branca, preto, faixas de glitch) e os sons das transições. */
export const TransitionLayer: React.FC<{ list: ShortformTransition[] | undefined; frame: number; fps: number; audio?: boolean }> = ({
  list,
  frame,
  fps,
  audio = true,
}) => {
  if (!Array.isArray(list) || !list.length) return null;
  const hit = current(list, frame, fps);
  let overlay: React.ReactNode = null;
  if (hit) {
    const { t, d } = hit;
    if (t.effect === "flash" && d >= -2 && d <= 7) {
      const o = d < 0 ? interpolate(d, [-2, 0], [0, 0.9], clamp) : interpolate(d, [0, 7], [0.9, 0], { ...clamp, easing: Easing.out(Easing.quad) });
      overlay = (
        <AbsoluteFill
          style={{ background: "radial-gradient(ellipse at 50% 45%, #fff 0%, rgba(255,255,255,0.85) 45%, rgba(255,255,255,0.6) 100%)", opacity: o }}
        />
      );
    } else if (t.effect === "fade" && d >= -7 && d <= 7) {
      const o = d < 0 ? interpolate(d, [-7, 0], [0, 1], clamp) : interpolate(d, [0, 7], [1, 0], clamp);
      overlay = <AbsoluteFill style={{ background: "#000", opacity: o }} />;
    } else if (t.effect === "glitch" && d >= -3 && d <= 4) {
      const bars = [0, 1, 2, 3, 4].map((i) => {
        const seed = (frame * 31 + i * 17) % 97;
        return (
          <div
            key={i}
            style={{
              position: "absolute",
              left: 0,
              right: 0,
              top: `${(seed / 97) * 100}%`,
              height: 20 + (seed % 5) * 22,
              background: i % 2 ? "rgba(255,0,90,0.35)" : "rgba(0,220,255,0.35)",
              transform: `translateX(${((seed % 7) - 3) * 30}px)`,
              mixBlendMode: "screen",
            }}
          />
        );
      });
      overlay = <AbsoluteFill>{bars}</AbsoluteFill>;
    }
  }
  return (
    <>
      {overlay && <AbsoluteFill style={{ zIndex: 58, pointerEvents: "none" }}>{overlay}</AbsoluteFill>}
      {audio &&
        list.map((t, i) => {
          if (!t.src) return null;
          const from = Math.round((t.at - (t.attack ?? 0)) * fps);
          const trim = from < 0 ? -from : 0;
          return (
            <Sequence key={`tr-sfx-${i}`} from={Math.max(0, from)} durationInFrames={Math.round(1.2 * fps)}>
              <Audio src={staticFile(t.src)} volume={t.volume ?? 0.35} trimBefore={trim || undefined} />
            </Sequence>
          );
        })}
    </>
  );
};
