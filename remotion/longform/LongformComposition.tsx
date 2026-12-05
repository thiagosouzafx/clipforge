import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Img,
  OffthreadVideo,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { useCaptionFonts } from "../captions/fonts";
import { LongformCustomGraphics } from "./LongformCustomGraphics";
import type { LongformProps } from "./types";

type Broll = { kind: "image" | "video"; src: string; start: number; dur: number };
type Lower = { name: string; title?: string; start: number; dur: number };
type Chapter = { title: string; start: number; dur?: number };
type Callout = { text: string; start: number; dur: number; x?: number; y?: number };

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
const MARGIN = 96;

const Sfx: React.FC<{ src: string; volume?: number }> = ({ src, volume = 0.08 }) => (
  <Audio src={staticFile(`sfx/${src}`)} volume={volume} />
);

const BrollEl: React.FC<{ item: Broll; totalFrames: number }> = ({ item, totalFrames }) => {
  const f = useCurrentFrame();
  const inn = interpolate(f, [0, 10], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const out = interpolate(f, [Math.max(0, totalFrames - 10), totalFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const op = Math.min(inn, out);
  const grow = interpolate(f, [0, Math.max(1, totalFrames)], [1, 1.06], { extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ opacity: op }}>
      <Sfx src="whoosh.mp3" />
      {item.kind === "image" ? (
        <Img src={staticFile(item.src)} style={{ width: "100%", height: "100%", objectFit: "cover", transform: `scale(${grow})` }} />
      ) : (
        <OffthreadVideo src={staticFile(item.src)} muted style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      )}
    </AbsoluteFill>
  );
};

const LowerThird: React.FC<{ item: Lower; accent: string; totalFrames: number }> = ({ item, accent, totalFrames }) => {
  const f = useCurrentFrame();
  const inn = interpolate(f, [0, 12], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const out = interpolate(f, [Math.max(0, totalFrames - 10), totalFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const op = Math.min(inn, out);
  const x = interpolate(inn, [0, 1], [-40, 0]);
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: "flex-start", padding: MARGIN }}>
      <div
        style={{
          opacity: op,
          transform: `translateX(${x}px)`,
          display: "flex",
          alignItems: "stretch",
          gap: 16,
          fontFamily: "'Poppins', sans-serif",
        }}
      >
        <div style={{ width: 8, borderRadius: 4, background: accent }} />
        <div style={{ background: "rgba(20,22,26,0.86)", borderRadius: 12, padding: "14px 22px", boxShadow: "0 12px 34px rgba(0,0,0,0.4)" }}>
          <div style={{ color: "#fff", fontWeight: 900, fontSize: 40, lineHeight: 1.05 }}>{item.name}</div>
          {item.title ? <div style={{ color: accent, fontWeight: 600, fontSize: 24, marginTop: 4 }}>{item.title}</div> : null}
        </div>
      </div>
    </AbsoluteFill>
  );
};

const ChapterCard: React.FC<{ title: string; accent: string; totalFrames: number }> = ({ title, accent, totalFrames }) => {
  const f = useCurrentFrame();
  const inn = interpolate(f, [0, 14], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const out = interpolate(f, [Math.max(0, totalFrames - 12), totalFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const op = Math.min(inn, out);
  const y = interpolate(inn, [0, 1], [30, 0]);
  const lineW = interpolate(inn, [0, 1], [0, 120]);
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: "flex-start", padding: MARGIN, paddingBottom: MARGIN + 40 }}>
      <Sfx src="whoosh.mp3" />
      <div style={{ opacity: op, transform: `translateY(${y}px)`, fontFamily: "'Poppins', sans-serif" }}>
        <div style={{ height: 6, width: lineW, background: accent, borderRadius: 3, marginBottom: 16 }} />
        <div style={{ color: "#fff", fontWeight: 900, fontSize: 76, letterSpacing: -1, lineHeight: 1, textShadow: "0 4px 24px rgba(0,0,0,0.6)" }}>
          {title}
        </div>
      </div>
    </AbsoluteFill>
  );
};

const CalloutEl: React.FC<{ item: Callout; accent: string; totalFrames: number }> = ({ item, accent, totalFrames }) => {
  const f = useCurrentFrame();
  const pop = interpolate(f, [0, 8], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.back(1.6)),
  });
  const out = interpolate(f, [Math.max(0, totalFrames - 8), totalFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const op = Math.min(interpolate(f, [0, 5], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }), out);
  const { width, height } = useVideoConfig();
  return (
    <AbsoluteFill>
      <Sfx src="pop.mp3" volume={0.1} />
      <div
        style={{
          position: "absolute",
          left: (item.x ?? 0.5) * width,
          top: (item.y ?? 0.3) * height,
          transform: `translate(-50%,-50%) scale(${clamp(pop, 0.01, 1)})`,
          opacity: op,
          fontFamily: "'Poppins', sans-serif",
          fontWeight: 900,
          fontSize: 44,
          color: "#0c0d10",
          background: accent,
          padding: "10px 22px",
          borderRadius: 12,
          boxShadow: "0 10px 30px rgba(0,0,0,0.4)",
          whiteSpace: "nowrap",
        }}
      >
        {item.text}
      </div>
    </AbsoluteFill>
  );
};

function Timed<T extends { start: number; dur?: number }>(
  items: T[],
  defaultDur: number,
  render: (item: T, totalFrames: number) => React.ReactNode,
) {
  const { fps } = useVideoConfig();
  return (
    <>
      {items.map((it, i) => {
        const from = Math.max(0, Math.round(it.start * fps));
        const duration = Math.max(1, Math.round((it.dur ?? defaultDur) * fps));
        return (
          <Sequence key={i} from={from} durationInFrames={duration} layout="none">
            {render(it, duration)}
          </Sequence>
        );
      })}
    </>
  );
}

export const LongformComposition: React.FC<LongformProps> = (props) => {
  const fontsReady = useCaptionFonts(["poppins"]);
  const { width, height, durationInFrames } = useVideoConfig();
  const data = props.editData || {};
  const accent = data.accent || "#ff7713";
  const broll: Broll[] = Array.isArray(data.broll) ? data.broll : [];
  const chapters: Chapter[] = Array.isArray(data.chapters) ? data.chapters : [];
  const lowerThirds: Lower[] = Array.isArray(data.lowerThirds) ? data.lowerThirds : [];
  const callouts: Callout[] = Array.isArray(data.callouts) ? data.callouts : [];
  const soundtrack = data.soundtrack;

  return (
    <AbsoluteFill style={{ backgroundColor: "black", opacity: fontsReady ? 1 : 0.99 }}>
      {soundtrack?.enabled && soundtrack?.file ? (
        <Audio
          src={staticFile(soundtrack.file)}
          volume={(f) =>
            interpolate(
              f,
              [0, 20, Math.max(21, durationInFrames - 40), Math.max(22, durationInFrames)],
              [0, soundtrack.volume ?? 0.045, soundtrack.volume ?? 0.045, 0],
              { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
            )
          }
        />
      ) : null}
      <OffthreadVideo src={staticFile(props.videoSrc || "cut.mp4")} style={{ width, height }} />
      {Timed(broll, 4, (it, d) => <BrollEl item={it} totalFrames={d} />)}
      {Timed(chapters, 2.4, (it, d) => <ChapterCard title={it.title} accent={accent} totalFrames={d} />)}
      {Timed(lowerThirds, 4, (it, d) => <LowerThird item={it} accent={accent} totalFrames={d} />)}
      {Timed(callouts, 3, (it, d) => <CalloutEl item={it} accent={accent} totalFrames={d} />)}
      <LongformCustomGraphics />
    </AbsoluteFill>
  );
};
