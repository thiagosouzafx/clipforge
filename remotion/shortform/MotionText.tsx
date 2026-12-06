import React from "react";
import { MASK_STYLE, scheduleUnits, stateStyle, unitState, type MotionSpec } from "./motion";

export interface MotionTextWord {
  text: string;
  /** s; quando a palavra é dita (frase com ritmo "na fala"). */
  start?: number;
}

export type MotionAlign = "left" | "center" | "right" | "justify";

/**
 * Texto animado pelo motor de motion.ts: o mesmo componente no render, no player do painel e na miniatura do
 * inspector. Função pura do tempo `t` (s): nada de estado, o quadro N sempre sai igual.
 *
 * Estrutura: bloco › linha › palavra › letra. A unidade escolhida recebe o transform/opacidade/desfoque; com
 * máscara, ela fica dentro de um recorte (nasce de trás da borda). Justificado: cada linha ocupa a largura toda,
 * com as palavras distribuídas (linha de uma palavra só fica centrada).
 */
export const MotionText: React.FC<{
  spec: MotionSpec;
  t: number;
  blockStart: number;
  blockEnd: number;
  lines: MotionTextWord[][];
  align: MotionAlign;
  /** Estilo de cada linha (fundo, contorno e cor herdados pelas palavras). */
  lineStyle?: (li: number) => React.CSSProperties | undefined;
  /** Estilo de cada palavra (cor da ênfase, fonte, mesclagem por parte). */
  wordStyle?: (li: number, wi: number) => React.CSSProperties | undefined;
  wordGap?: string;
  lineGap?: number;
}> = ({ spec, t, blockStart, blockEnd, lines, align, lineStyle, wordStyle, wordGap = "0.26em", lineGap = 6 }) => {
  const specKey = JSON.stringify(spec);
  const linesKey = JSON.stringify(lines);
  const sched = React.useMemo(() => {
    const m = new Map<string, { inStart: number; outStart: number }>();
    for (const u of scheduleUnits(spec, lines, blockStart, blockEnd)) m.set(`${u.line}:${u.word}:${u.char}`, u);
    return m;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [specKey, linesKey, blockStart, blockEnd]);
  const justify = align === "justify";
  const mask = Boolean(spec.in.mask || spec.out.mask);

  const animated = (key: string, el: React.ReactElement, block = false): React.ReactElement => {
    const u = sched.get(key);
    if (!u) return el;
    const st = stateStyle(unitState(spec, t, u.inStart, u.outStart), mask);
    const props = el.props as { style?: React.CSSProperties; children?: React.ReactNode };
    const inner = React.cloneElement(el as React.ReactElement<{ style?: React.CSSProperties }>, {
      style: {
        ...props.style,
        ...st,
        display: block ? "block" : (props.style?.display as string) ?? st.display,
        transformOrigin: "50% 65%",
      },
    });
    if (!mask) return inner;
    return (
      <span key={key} style={{ ...MASK_STYLE, display: block ? "block" : MASK_STYLE.display }}>
        {inner}
      </span>
    );
  };

  const renderWord = (w: MotionTextWord, li: number, wi: number) => {
    const style: React.CSSProperties = { display: "inline-block", whiteSpace: "pre", ...wordStyle?.(li, wi) };
    if (spec.unit === "letra") {
      return (
        <span key={wi} style={style}>
          {Array.from(w.text).map((ch, ci) => animated(`${li}:${wi}:${ci}`, <span key={ci} style={{ display: "inline-block" }}>{ch}</span>))}
        </span>
      );
    }
    const el = (
      <span key={wi} style={style}>
        {w.text}
      </span>
    );
    return spec.unit === "palavra" ? animated(`${li}:${wi}:-1`, el) : el;
  };

  const renderLine = (ln: MotionTextWord[], li: number) => {
    const ls = lineStyle?.(li) ?? {};
    const box = (
      <span
        key={li}
        style={{
          ...ls,
          display: "flex",
          flexWrap: "wrap",
          alignItems: "baseline",
          columnGap: wordGap,
          justifyContent: justify
            ? ln.length > 1
              ? "space-between"
              : "center"
            : align === "left"
            ? "flex-start"
            : align === "right"
            ? "flex-end"
            : "center",
          width: justify ? "100%" : undefined,
          boxSizing: "border-box",
        }}
      >
        {ln.map((w, wi) => renderWord(w, li, wi))}
      </span>
    );
    return spec.unit === "linha" ? animated(`${li}:-1:-1`, box, justify) : box;
  };

  const body = (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: justify ? "stretch" : align === "left" ? "flex-start" : align === "right" ? "flex-end" : "center",
        rowGap: lineGap,
        width: "100%",
      }}
    >
      {lines.map(renderLine)}
    </div>
  );
  return spec.unit === "bloco" ? animated("-1:-1:-1", body, true) : body;
};

/** Agrupa palavras em linhas de N (quebra antes em pontuação forte, como a legenda). */
export function groupLines<T extends { text: string }>(words: T[], perLine: number): T[][] {
  const out: T[][] = [];
  let cur: T[] = [];
  for (const w of words) {
    cur.push(w);
    if (cur.length >= Math.max(1, perLine) || /[.!?…]$/.test(w.text)) {
      out.push(cur);
      cur = [];
    }
  }
  if (cur.length) out.push(cur);
  return out;
}
