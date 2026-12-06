import React from "react";
import { AbsoluteFill, Audio, Easing, Img, OffthreadVideo, Sequence, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { measureTextWidth } from "../captions/measure";
import { DEFAULT_HOOK_MOTION, blockState, normalizeMotion, presetSpec, stateStyle, type MotionSpec } from "./motion";
import { MotionText } from "./MotionText";
import { BlendLayers, HOOK_DEFAULTS, SAFE_AREA, applyLook, fontFamilyFor, partVisibility, useBlendPart, type CoverLook, type HookLook } from "./textStyle";

const FLASH_DURATION = 5;

export const CutFlashes: React.FC<{
  cutFrames: number[];
  enableSfx?: boolean;
}> = ({ cutFrames, enableSfx = true }) => {
  const frame = useCurrentFrame();
  if (!cutFrames.length) return null;

  let flashAlpha = 0;
  for (const cf of cutFrames) {
    const df = frame - cf;
    if (df >= 0 && df <= FLASH_DURATION) {
      const a = interpolate(df, [0, 1, FLASH_DURATION], [0, 0.48, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
      if (a > flashAlpha) flashAlpha = a;
    }
  }

  return (
    <>
      {enableSfx &&
        cutFrames.map((cf, idx) => (
          <Sequence key={`flash-sfx-${idx}`} from={Math.max(0, cf - 2)} durationInFrames={18}>
            <Audio src={staticFile(idx % 2 === 0 ? "sfx/whoosh.mp3" : "sfx/cut-click.mp3")} volume={0.28} />
          </Sequence>
        ))}
      {flashAlpha > 0.01 && (
        <div
          style={{
            position: "absolute",
            inset: 0,
            backgroundColor: `rgba(255, 255, 255, ${flashAlpha.toFixed(3)})`,
            pointerEvents: "none",
            zIndex: 80,
          }}
        />
      )}
    </>
  );
};

function balanceTwoLines(text: string, fontSize: number, maxWidth: number): [string, string] | [string] {
  const clean = text.trim();
  if (!clean) return [""];
  const fullW = measureTextWidth(clean, {
    fontFamily: "'Poppins', sans-serif",
    fontSize,
    fontWeight: 900,
    textTransform: "uppercase",
  });
  if (fullW <= maxWidth || !clean.includes(" ")) return [clean];
  const words = clean.split(/\s+/);
  let bestIdx = 1;
  let bestDiff = Infinity;
  for (let i = 1; i < words.length; i++) {
    const a = words.slice(0, i).join(" ");
    const b = words.slice(i).join(" ");
    const wa = measureTextWidth(a, { fontFamily: "'Poppins', sans-serif", fontSize, fontWeight: 900, textTransform: "uppercase" });
    const wb = measureTextWidth(b, { fontFamily: "'Poppins', sans-serif", fontSize, fontWeight: 900, textTransform: "uppercase" });
    const diff = Math.abs(wa - wb) + (Math.max(wa, wb) > maxWidth ? 500 : 0);
    if (diff < bestDiff) {
      bestDiff = diff;
      bestIdx = i;
    }
  }
  return [words.slice(0, bestIdx).join(" "), words.slice(bestIdx).join(" ")];
}

export const HookIntro: React.FC<{
  text: string;
  label?: string;
  styleMode?: string;
  accent?: string;
  endSec?: number;
  /** Linhas escritas no painel; só valem com `look` (cortes sem ajuste mantêm o balanceamento antigo). */
  lines?: string[];
  accentLine?: number;
  look?: HookLook;
}> = ({ text, label, styleMode = "outline", accent = "#ff7713", endSec = 4.2, lines: authored, accentLine, look }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const part = useBlendPart();
  const scale = look?.scale ?? 1;
  const baseSize = Math.round(62 * scale);
  const maxWidthPct = look?.maxWidth ?? HOOK_DEFAULTS.maxWidth;
  const lines = React.useMemo<string[]>(() => {
    if (look && authored && authored.length) return authored;
    return balanceTwoLines(text || "", 62, 880);
  }, [text, look, authored]);
  if (!text || styleMode === "none") return null;

  const color = look?.emphColor || accent;
  const accentIdx = look && accentLine !== undefined ? Math.min(accentLine, lines.length - 1) : lines.length - 1;
  const startFrame = Math.max(0, Math.round((look?.startSec ?? 0) * fps));
  const endFrame = Math.max(startFrame + 24, Math.round((look?.endSec ?? endSec) * fps));
  // Motor novo: com motion salvo ou bloco justificado (o caminho antigo continua igual para cortes aprovados).
  const spec: MotionSpec | null = look && (look.motion || look.align === "justify") ? { ...normalizeMotion(look.motion, DEFAULT_HOOK_MOTION), sync: "ritmo" } : null;
  if (frame < startFrame || frame > endFrame + (spec ? 0 : 10)) return null;
  const f = frame - startFrame;

  const anim = look?.anim ?? HOOK_DEFAULTS.anim;
  const enter =
    anim === "nenhuma"
      ? 1
      : anim === "fade"
      ? interpolate(f, [0, 10], [0, 1], { extrapolateRight: "clamp" })
      : spring({ frame: f, fps, config: { damping: 16, stiffness: 180, mass: 0.8 } });
  const exit = interpolate(frame, [Math.max(startFrame + 12, endFrame - 8), endFrame], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.in(Easing.cubic),
  });
  const op = Math.min(anim === "pop" ? Math.min(1, f / 4) : enter, exit);
  const y = anim === "subir" ? (1 - enter) * -28 + (1 - exit) * -18 : 0;
  const popScale = anim === "pop" ? 0.82 + 0.18 * enter : 1;

  const lineStyleFor = (li: number): React.CSSProperties => {
    const isAccent = li === accentIdx;
    let base: React.CSSProperties;
    let allowBox = true;
    if (styleMode === "card") {
      allowBox = false;
      base = {
        display: "inline-block",
        background: isAccent ? color : "rgba(12,15,22,0.9)",
        color: "#FFFFFF",
        padding: "8px 22px",
        borderRadius: 12,
        border: isAccent ? "none" : "1.5px solid rgba(255,255,255,0.22)",
        boxShadow: "0 10px 28px rgba(0,0,0,0.45)",
      };
    } else if (styleMode === "realce") {
      allowBox = false;
      base = {
        display: "inline-block",
        background: isAccent ? color : "#FFFFFF",
        color: isAccent ? "#FFFFFF" : "#0B0E14",
        padding: "5px 18px",
        borderRadius: 8,
      };
    } else if (styleMode === "misto") {
      base = {
        display: "inline-block",
        fontFamily: isAccent ? "'Playfair Display', Georgia, serif" : "'Poppins', sans-serif",
        fontStyle: isAccent ? "italic" : "normal",
        color: isAccent ? color : "#FFFFFF",
        textShadow: "0 4px 20px rgba(0,0,0,0.92)",
      };
    } else {
      base = {
        display: "inline-block",
        color: isAccent ? color : "#FFFFFF",
        WebkitTextStroke: "3px rgba(8,10,16,0.95)",
        paintOrder: "stroke fill",
        textShadow: "0 6px 24px rgba(0,0,0,0.9)",
      };
    }
    if (look) base = { fontFamily: "'Poppins', sans-serif", ...base };
    return applyLook(base, look, { emph: isAccent, glowColor: isAccent ? color : "#FFFFFF", allowBox, part });
  };
  const renderLine = (ln: string, li: number) => (
    <span key={li} style={lineStyleFor(li)}>
      {ln}
    </span>
  );

  // Com o motor novo, o pill anda com o bloco (sem máscara: num recorte ele sumiria inteiro).
  let pillMotion: React.CSSProperties = {};
  if (spec) {
    const soft = (ph: MotionSpec["in"]) =>
      ph.mask ? { ...ph, mask: false, state: { opacity: 0, y: (ph.state.y ?? 0) >= 0 ? 14 : -14 } } : ph;
    const ps: MotionSpec = { ...spec, unit: "bloco", in: soft(spec.in), out: soft(spec.out) };
    const st = stateStyle(blockState(ps, frame / fps, startFrame / fps, endFrame / fps), false);
    pillMotion = { opacity: st.opacity, transform: st.transform, filter: st.filter };
  }
  // Pill (rótulo): mostrar/ocultar, texto, cores, fonte, caixa alta e posição relativa ao hook.
  const pillPos = !label || look?.labelShow === false ? null : look?.labelPos ?? "above";
  const pill = pillPos ? (
    <span
      style={{
        fontSize: Math.round(22 * scale),
        fontWeight: 800,
        letterSpacing: "0.14em",
        color: look?.labelColor ?? "#FFFFFF",
        background: look?.labelBg ?? "rgba(10,14,22,0.72)",
        border: `1px solid ${look?.labelBg ?? color}88`,
        padding: "4px 14px",
        borderRadius: 999,
        marginBottom: pillPos === "above" ? 4 : 0,
        marginTop: pillPos === "below" ? 4 : 0,
        textTransform: look?.labelUppercase === false ? "none" : "uppercase",
        fontFamily: fontFamilyFor(look?.labelFont, "'Poppins', sans-serif"),
        fontStyle: "normal",
        WebkitTextStroke: "0px transparent",
        textShadow: "none",
        ...pillMotion,
        ...partVisibility(part, false),
      }}
    >
      {label}
    </span>
  ) : null;
  const align = look?.align ?? HOOK_DEFAULTS.align;
  // Alinhado à esquerda/direita: o bloco começa na margem segura e não passa da margem oposta.
  const centered = align === "center" || align === "justify";
  const blockW = (Math.min(maxWidthPct, centered ? 100 : 100 - 2 * SAFE_AREA.sidePct) / 100) * width;
  const side = centered ? (width - blockW) / 2 : (SAFE_AREA.sidePct / 100) * width;
  return (
    <div
      style={{
        position: "absolute",
        top: look?.y !== undefined ? (look.y / 100) * height : "7%",
        ...(look
          ? align === "right"
            ? { right: side, width: blockW }
            : { left: side, width: blockW }
          : { left: 64, right: 64 }),
        display: "flex",
        flexDirection: "column",
        alignItems: align === "left" ? "flex-start" : align === "right" ? "flex-end" : "center",
        gap: 8,
        ...(spec
          ? {}
          : { opacity: op, transform: `translateY(${y.toFixed(1)}px) scale(${popScale.toFixed(3)})`, transformOrigin: "50% 0%" }),
        pointerEvents: "none",
        zIndex: 60,
        textAlign: align === "justify" ? "center" : align,
        fontFamily: "'Poppins', sans-serif",
        fontWeight: 900,
        fontSize: baseSize,
        lineHeight: 1.06,
        textTransform: look?.uppercase === false ? "none" : "uppercase",
      }}
    >
      {pillPos === "above" && pill}
      {spec ? (
        <MotionText
          spec={spec}
          t={frame / fps}
          blockStart={startFrame / fps}
          blockEnd={endFrame / fps}
          lines={lines.map((ln) => ln.split(/\s+/).filter(Boolean).map((text) => ({ text })))}
          align={align}
          lineStyle={lineStyleFor}
          wordGap="0.26em"
          lineGap={8}
        />
      ) : (
        lines.map(renderLine)
      )}
      {pillPos === "below" && pill}
    </div>
  );
};

/** Área 3:4 centrada no quadro 9:16 (grade do perfil do Instagram e de outras redes): 1080×1440, de 12,5% a 87,5%. */
export const COVER_SAFE = { topPct: 12.5, bottomPct: 12.5 };

/**
 * Capa: o hook diagramado sobre o quadro limpo. Texto na metade de baixo da área 3:4 (o rosto fica em cima),
 * degradê para leitura e tamanho do texto ajustado à linha mais longa, para nada sair da área 3:4.
 */
export const CoverOverlay: React.FC<{
  editData: { hook?: { text?: string; lines?: string[]; label?: string; style?: string; accentLine?: number } };
  accent: string;
  look?: HookLook;
  /** Visual próprio da capa (o que falta herda do hook). */
  coverLook?: CoverLook;
  fallbackTitle?: string;
}> = ({ editData, accent, look, coverLook, fallbackTitle }) => {
  const hook = editData.hook || {};
  const authored = (hook.lines || []).map((l) => String(l).trim()).filter(Boolean);
  const lines = authored.length ? authored : balanceTwoLines(hook.text || fallbackTitle || "", 62, 880).filter(Boolean);
  const longest = Math.max(1, ...lines.map((l) => l.length));
  const autoScale = Math.max(0.9, Math.min(1.4, (1.4 * 16) / longest));
  const { imgScale: _s, imgX: _x, imgY: _y, shade, ...ownText } = coverLook ?? {};
  const merged: HookLook = { ...(look || {}), ...ownText };
  const final: HookLook = {
    ...merged,
    anim: "nenhuma",
    // Capa é um quadro parado: com o motor novo (justificado ou motion salvo), tudo já em repouso.
    motion: merged.align === "justify" || look?.motion ? presetSpec("seco") : undefined,
    startSec: 0,
    endSec: 1e6,
    y: ownText.y ?? 57,
    scale: ownText.scale ?? autoScale,
    maxWidth: ownText.maxWidth ?? 86,
    align: merged.align ?? "center",
  };
  const k = shade ?? 1;
  // Degradê do lado do texto: texto no alto escurece de cima para baixo.
  const dir = (final.y ?? 57) < 40 ? "0deg" : "180deg";
  const style = !hook.style || hook.style === "none" ? "outline" : hook.style;
  return (
    <>
      <AbsoluteFill
        style={{
          background:
            `linear-gradient(${dir}, rgba(6,8,15,0) 42%, rgba(6,8,15,${(0.5 * k).toFixed(3)}) 60%, rgba(6,8,15,${(0.82 * k).toFixed(3)}) 84%, rgba(6,8,15,${(0.9 * k).toFixed(3)}) 100%)`,
          pointerEvents: "none",
          zIndex: 30,
        }}
      />
      {lines.length > 0 && (
        <BlendLayers blend={final.blend} emphBlend={final.emphBlend} zIndex={60}>
        <HookIntro
          text={lines.join(" ")}
          label={hook.label}
          styleMode={style}
          accent={accent}
          endSec={1e6}
          lines={lines}
          accentLine={hook.accentLine}
          look={final}
        />
        </BlendLayers>
      )}
    </>
  );
};

const isVideoSrc = (src: string) => /\.(mp4|mov|webm|mkv)(\?.*)?$/i.test(src || "");

const InsertCard: React.FC<{ src: string; totalFrames: number }> = ({ src, totalFrames }) => {
  const frame = useCurrentFrame();
  const enter = interpolate(frame, [0, 9], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const exit = interpolate(frame, [Math.max(0, totalFrames - 7), totalFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const opacity = Math.min(enter, exit);
  const grow = interpolate(frame, [0, Math.max(1, totalFrames)], [1, 1.08], { extrapolateRight: "clamp" });
  const scale = interpolate(enter, [0, 1], [0.92, 1]) * grow;
  const y = interpolate(enter, [0, 1], [26, 0]);
  return (
    <AbsoluteFill style={{ justifyContent: "flex-start", alignItems: "center", pointerEvents: "none", zIndex: 45 }}>
      <Audio src={staticFile("sfx/whoosh.mp3")} volume={0.14} />
      <div
        style={{
          width: 780,
          height: 500,
          marginTop: 95,
          borderRadius: 28,
          overflow: "hidden",
          opacity,
          transform: `translateY(${y.toFixed(1)}px) scale(${scale.toFixed(4)})`,
          boxShadow: "0 20px 56px rgba(0,0,0,0.52)",
          border: "1.5px solid rgba(255,255,255,0.16)",
        }}
      >
        {isVideoSrc(src) ? (
          <OffthreadVideo src={staticFile(src)} muted style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        ) : (
          <Img src={staticFile(src)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        )}
      </div>
    </AbsoluteFill>
  );
};

export const InsertsOverlay: React.FC<{
  entries: Array<{ ref?: string; src: string; start: number; end: number }>;
}> = ({ entries }) => {
  const { fps } = useVideoConfig();
  return (
    <>
      {entries.map((it, idx) => {
        if (!it.src) return null;
        const from = Math.max(0, Math.round(it.start * fps));
        const dur = Math.max(8, Math.round((it.end - it.start) * fps));
        return (
          <Sequence key={it.ref || idx} from={from} durationInFrames={dur} layout="none">
            <InsertCard src={it.src} totalFrames={dur} />
          </Sequence>
        );
      })}
    </>
  );
};

const BehindImageEl: React.FC<{ src: string; totalFrames: number }> = ({ src, totalFrames }) => {
  const frame = useCurrentFrame();
  const enter = interpolate(frame, [0, 9], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const exit = interpolate(frame, [Math.max(0, totalFrames - 8), totalFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const op = Math.min(enter, exit);
  const grow = interpolate(frame, [0, Math.max(1, totalFrames)], [1, 1.08], { extrapolateRight: "clamp" });
  const scale = interpolate(enter, [0, 1], [0.94, 1]) * grow;
  return (
    <AbsoluteFill style={{ justifyContent: "flex-start", alignItems: "center", pointerEvents: "none", zIndex: 18 }}>
      <Audio src={staticFile("sfx/whoosh.mp3")} volume={0.12} />
      <div
        style={{
          width: 1000,
          height: 1250,
          marginTop: 40,
          borderRadius: 30,
          overflow: "hidden",
          opacity: op,
          transform: `scale(${scale.toFixed(4)})`,
          boxShadow: "0 24px 70px rgba(0,0,0,0.55)",
        }}
      >
        {isVideoSrc(src) ? (
          <OffthreadVideo src={staticFile(src)} muted style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        ) : (
          <Img src={staticFile(src)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        )}
      </div>
    </AbsoluteFill>
  );
};

const BehindWordEl: React.FC<{ label: string; accent: string; totalFrames: number }> = ({ label, accent, totalFrames }) => {
  const frame = useCurrentFrame();
  const pop = interpolate(frame, [0, 7], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.back(1.7)),
  });
  const exit = interpolate(frame, [Math.max(0, totalFrames - 6), totalFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  return (
    <AbsoluteFill style={{ justifyContent: "flex-start", alignItems: "center", paddingTop: 220, pointerEvents: "none", zIndex: 18 }}>
      <div
        style={{
          fontFamily: "'Poppins', sans-serif",
          fontWeight: 900,
          fontSize: 180,
          lineHeight: 0.92,
          letterSpacing: "-0.03em",
          color: accent,
          textAlign: "center",
          textShadow: "0 12px 48px rgba(0,0,0,0.45)",
          maxWidth: 980,
          wordBreak: "break-word",
          opacity: Math.min(pop, exit) * 0.94,
          transform: `scale(${(0.76 + 0.24 * pop).toFixed(3)})`,
        }}
      >
        {label}
      </div>
    </AbsoluteFill>
  );
};

export const BehindWordsOverlay: React.FC<{
  entries: Array<{ ref?: string; kind?: string; words?: string[]; src?: string; start: number; dur: number }>;
  accent?: string;
}> = ({ entries, accent = "#ff7713" }) => {
  const { fps } = useVideoConfig();
  return (
    <>
      {entries.map((item, idx) => {
        const from = Math.max(0, Math.round(item.start * fps));
        const dur = Math.max(8, Math.round(item.dur * fps));
        if ((item.kind === "image" || item.src) && item.src) {
          return (
            <Sequence key={item.ref || idx} from={from} durationInFrames={dur} layout="none">
              <BehindImageEl src={item.src} totalFrames={dur} />
            </Sequence>
          );
        }
        const label = (item.words || []).join(" ").toUpperCase();
        if (!label) return null;
        return (
          <Sequence key={item.ref || idx} from={from} durationInFrames={dur} layout="none">
            <BehindWordEl label={label} accent={accent} totalFrames={dur} />
          </Sequence>
        );
      })}
    </>
  );
};

export const SplitFrameOverlay: React.FC<{
  mode?: string;
  accent?: string;
  activeCue?: string;
  activeSrc?: string;
}> = ({ mode, accent = "#ff7713", activeCue, activeSrc }) => {
  if (mode !== "split" && mode !== "split2") return null;
  const isTop = mode === "split";
  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        top: isTop ? 0 : "58%",
        height: isTop ? "34%" : "42%",
        background: "linear-gradient(180deg, rgba(11,14,22,0.92), rgba(16,21,32,0.86))",
        borderBottom: isTop ? `3px solid ${accent}` : "none",
        borderTop: !isTop ? `3px solid ${accent}` : "none",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: activeSrc ? 0 : 48,
        overflow: "hidden",
        zIndex: 25,
        pointerEvents: "none",
      }}
    >
      {activeSrc ? (
        isVideoSrc(activeSrc) ? (
          <OffthreadVideo src={staticFile(activeSrc)} muted style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        ) : (
          <Img src={staticFile(activeSrc)} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
        )
      ) : (
        <div
          style={{
            fontFamily: "'Poppins', sans-serif",
            fontWeight: 800,
            fontSize: 46,
            color: "#F8FAFC",
            textAlign: "center",
            textShadow: "0 4px 20px rgba(0,0,0,0.65)",
          }}
        >
          {activeCue || ""}
        </div>
      )}
    </div>
  );
};
