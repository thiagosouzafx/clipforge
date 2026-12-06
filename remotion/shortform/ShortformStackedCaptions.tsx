import React from "react";
import { applyLook, captionBox, useBlendPart, type CaptionLook, type TextLook } from "./textStyle";
import { Audio, Easing, Sequence, interpolate, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { ShortformPencilOutline } from "./ShortformPencilOutline";
import type { StackedCue, StackedCueWord } from "./types";

const EXIT_FRAMES = 7;

const stackedExit = (f: number, totalFrames: number, mode: "blur_up" | "abrupt") => {
  if (mode === "abrupt") {
    return { opacity: 1, y: 0, blur: 0 };
  }
  const start = Math.max(0, totalFrames - EXIT_FRAMES);
  const p = interpolate(f, [start, totalFrames], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.in(Easing.cubic),
  });
  return { opacity: 1 - p, y: -26 * p, blur: 10 * p };
};

const StackWord: React.FC<{
  w: StackedCueWord;
  cueStartFrame: number;
  styleVariant: number;
  boost: boolean;
  isEmph: boolean;
  accent: string;
  look?: TextLook;
}> = ({ w, cueStartFrame, styleVariant, boost, isEmph, accent, look }) => {
  const frame = useCurrentFrame();
  const part = useBlendPart();
  const { fps } = useVideoConfig();
  const wordFrame = Math.max(0, Math.round((w.fromMs / 1000) * fps) - cueStartFrame);
  const p = interpolate(frame, [wordFrame, wordFrame + 8], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.bezier(0.16, 1, 0.3, 1),
  });
  const y = (1 - p) * 44;
  const blur = (1 - p) * 14;
  const baseFont = boost ? 74 : styleVariant === 1 ? 52 : styleVariant === 2 ? 70 : 66;

  const styleObj: React.CSSProperties =
    styleVariant === 2 || isEmph
      ? {
          fontFamily: "'Playfair Display', Georgia, serif",
          fontStyle: "italic",
          fontWeight: 900,
          fontSize: Math.round(baseFont * 1.04),
          color: accent,
          textShadow: `0 6px 26px ${accent}55, 0 4px 18px rgba(0,0,0,0.85)`,
        }
      : styleVariant === 1
      ? {
          fontFamily: "'Poppins', sans-serif",
          fontWeight: 600,
          fontSize: baseFont,
          color: "rgba(255,255,255,0.88)",
          textShadow: "0 3px 14px rgba(0,0,0,0.82)",
        }
      : {
          fontFamily: "'Poppins', sans-serif",
          fontStyle: styleVariant === 0 ? "italic" : "normal",
          fontWeight: 900,
          fontSize: baseFont,
          color: "#FFFFFF",
          textShadow: "0 5px 22px rgba(0,0,0,0.9)",
        };

  return (
    <span
      style={{
        display: "inline-block",
        position: "relative",
        marginRight: 16,
        opacity: p,
        transform: `translateY(${y.toFixed(1)}px)`,
        filter: blur > 0.2 ? `blur(${blur.toFixed(1)}px)` : undefined,
        lineHeight: 1.08,
        ...applyLook(styleObj, look, { emph: styleVariant === 2 || isEmph, glowColor: styleVariant === 2 || isEmph ? accent : "#FFFFFF", allowBox: false, part }),
      }}
    >
      {w.text}
    </span>
  );
};

export const ShortformStackedCaptions: React.FC<{
  cues: StackedCue[];
  accent?: string;
  enableSfx?: boolean;
  bottomPct?: number;
  look?: CaptionLook;
}> = ({ cues, accent = "#ff7713", enableSfx = true, bottomPct = 24, look }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  // Na camada da ênfase (mesclagem) o efeito sonoro e o contorno a lápis não se repetem.
  const part = useBlendPart();

  return (
    <>
      {enableSfx && part !== "emph" &&
        cues.map((cue) => {
          const sf = Math.max(0, Math.round((cue.startMs / 1000) * fps));
          const dur = Math.max(8, Math.round(((cue.endMs - cue.startMs) / 1000) * fps));
          const sfx = cue.preset === "SOLO_OUTLINE" ? "sfx/caption-scratch.mp3" : "sfx/caption-click.mp3";
          return (
            <Sequence key={`sfx-${cue.i}`} from={sf} durationInFrames={dur}>
              <Audio src={staticFile(sfx)} volume={cue.preset === "SOLO_OUTLINE" ? 0.35 : 0.25} />
            </Sequence>
          );
        })}

      {cues.map((cue) => {
        const sf = Math.max(0, Math.round((cue.startMs / 1000) * fps));
        const ef = Math.max(sf + 4, Math.round((cue.endMs / 1000) * fps));
        if (frame < sf || frame > ef) return null;
        const localFrame = frame - sf;
        const exit = stackedExit(localFrame, ef - sf, cue.exit);

        return (
          <div
            key={`cue-${cue.i}`}
            style={{
              position: "absolute",
              left: 72,
              right: 72,
              bottom: `${bottomPct}%`,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              justifyContent: "flex-end",
              gap: 6,
              pointerEvents: "none",
              zIndex: 55,
              opacity: exit.opacity,
              transform: `translateY(${exit.y.toFixed(1)}px)`,
              filter: exit.blur > 0.2 ? `blur(${exit.blur.toFixed(1)}px)` : undefined,
              ...(look ? captionBox(look, bottomPct, 72, `translateY(${exit.y.toFixed(1)}px)`) : {}),
              ...(look?.align ? { alignItems: look.align === "left" ? "flex-start" : look.align === "right" ? "flex-end" : "center" } : {}),
              ...(look ? { justifyContent: "flex-end" } : {}),
            }}
          >
            {cue.lines.map((ln, li) => {
              const lStyle = cue.lineStyles[li] ?? 0;
              const lBoost = Boolean(cue.lineBoost[li]);
              const lEmph = Boolean(cue.lineEmph[li]);
              const isOutlineSolo = cue.preset === "SOLO_OUTLINE" && ln.length === 1;
              return (
                <div
                  key={li}
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    justifyContent: look?.align === "left" ? "flex-start" : look?.align === "right" ? "flex-end" : "center",
                    alignItems: "baseline",
                    position: "relative",
                  }}
                >
                  {ln.map((w, wi) => (
                    <span key={`${li}-${wi}`} style={{ position: "relative", display: "inline-block" }}>
                      {isOutlineSolo && part !== "emph" && (
                        <ShortformPencilOutline elapsedFrames={localFrame} durationFrames={12} color="#39E508" />
                      )}
                      <StackWord
                        w={w}
                        cueStartFrame={sf}
                        styleVariant={cue.preset === "SOLO_BIG" ? 0 : lStyle}
                        boost={cue.preset === "SOLO_BIG" || lBoost}
                        isEmph={lEmph}
                        accent={accent}
                        look={look}
                      />
                    </span>
                  ))}
                </div>
              );
            })}
          </div>
        );
      })}
    </>
  );
};
