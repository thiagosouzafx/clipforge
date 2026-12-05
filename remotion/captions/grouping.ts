import type {
  EmphasisRole,
  EmphasisWord,
  SubtitleSegment,
} from "../types";
import { measureTextWidth, type TextMeasureStyle } from "./measure";

export const PAUSE_BREAK_SEC = 0.38;
export const HESITATION_BREAK_SEC = 0.22;
export const BRIDGE_GAP_MAX_SEC = 0.24;
export const MIN_SOLO_SEC = 0.34;

export const PORTUGUESE_CONNECTIVES = new Set([
  "a", "ao", "aos", "as", "à", "às",
  "com", "como", "da", "das", "de", "do", "dos",
  "e", "em", "na", "nas", "no", "nos",
  "mas", "nem", "o", "os", "ou",
  "para", "pela", "pelas", "pelo", "pelos", "pois", "por", "porque", "pra", "pro",
  "que", "se", "sem", "um", "uma", "uns", "umas",
]);

export interface CaptionToken {
  text: string;
  normalized: string;
  start: number;
  end: number;
  segmentId: number;
  wordIndex: number;
  isConnective: boolean;
  isEmphasis: boolean;
  emphasisRole?: EmphasisRole;
  lineIndex: number;
}

export interface CaptionGroup {
  id: string;
  mode: "words" | "segment";
  segmentId: number;
  tokens: CaptionToken[];
  lines: CaptionToken[][];
  start: number;
  end: number;
  displayStart: number;
  displayEnd: number;
  /** Em modo `segment`, guarda a frase completa para exibição no intervalo do segmento sem interpolar palavras. */
  rawText: string;
}

export interface GroupingOptions {
  maxWidthPx: number;
  baseMeasureStyle: TextMeasureStyle;
  emphasisMeasureStyle?: TextMeasureStyle;
  connectiveMeasureStyle?: TextMeasureStyle;
  maxLines?: number;
  maxWordsPerGroup?: number;
  maxCharsPerLine?: number;
  emphasisWords?: EmphasisWord[];
  minStartSec?: number;
  maxEndSec?: number;
}

export function normalizeWordToken(raw: string): string {
  return raw
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]/g, "");
}

function endsWithHardPunctuation(text: string): boolean {
  return /[.!?…:;]$/.test(text.trim());
}

function endsWithClausePunctuation(text: string): boolean {
  return /[,—]$/.test(text.trim());
}

function matchEmphasis(
  token: {
    segmentId: number;
    wordIndex: number;
    normalized: string;
    start: number;
  },
  emphasisWords?: EmphasisWord[],
): EmphasisWord | undefined {
  if (!emphasisWords || emphasisWords.length === 0) {
    return undefined;
  }
  // 1. Casamento canônico por ocorrência exata (segmentId + wordIndex)
  const byIndex = emphasisWords.find(
    (ew) =>
      ew.segmentId === token.segmentId &&
      ew.wordIndex === token.wordIndex &&
      normalizeWordToken(ew.word) === token.normalized,
  );
  if (byIndex) {
    return byIndex;
  }
  // 2. Fallback restrito à mesma ocorrência temporal exata (nunca por palavra solta repetida)
  return emphasisWords.find(
    (ew) =>
      normalizeWordToken(ew.word) === token.normalized &&
      Math.abs(ew.sourceStart - token.start) <= 0.12,
  );
}

function measureTokenWidth(
  token: CaptionToken,
  opts: GroupingOptions,
): number {
  const style =
    token.isEmphasis && opts.emphasisMeasureStyle
      ? opts.emphasisMeasureStyle
      : token.isConnective && opts.connectiveMeasureStyle
        ? opts.connectiveMeasureStyle
        : opts.baseMeasureStyle;
  return measureTextWidth(token.text, style);
}

function measureLineTokensWidth(
  line: CaptionToken[],
  opts: GroupingOptions,
): number {
  if (line.length === 0) {
    return 0;
  }
  const spaceW = measureTextWidth(" ", opts.baseMeasureStyle);
  let total = 0;
  for (let i = 0; i < line.length; i += 1) {
    total += measureTokenWidth(line[i], opts);
    if (i > 0) {
      total += spaceW;
    }
  }
  return total;
}

/** Quebra tokens em linhas respeitando largura real em pixels e regra anti-órfão para conectivos. */
export function wrapGroupIntoLines(
  tokens: CaptionToken[],
  opts: GroupingOptions,
): CaptionToken[][] {
  if (tokens.length === 0) {
    return [];
  }
  const maxWidth = opts.maxWidthPx;
  const maxLines = Math.max(1, opts.maxLines ?? 2);
  const maxCharsPerLine = opts.maxCharsPerLine ?? 44;

  const lines: CaptionToken[][] = [[]];
  for (const token of tokens) {
    const current = lines[lines.length - 1];
    const candidate = [...current, token];
    const candidateWidth = measureLineTokensWidth(candidate, opts);
    const candidateChars = candidate.map((t) => t.text).join(" ").length;

    const fitsLine =
      current.length === 0 ||
      (candidateWidth <= maxWidth && candidateChars <= maxCharsPerLine);

    if (fitsLine) {
      current.push(token);
    } else if (lines.length < maxLines) {
      lines.push([token]);
    } else {
      // Se já atingiu o limite de linhas permitido neste grupo, não derrama para fora
      current.push(token);
    }
  }

  // Regra anti-órfão: puxa conectivos isolados no fim de uma linha para o início da próxima,
  // quando a próxima linha comporta com folga dentro de maxWidthPx.
  for (let i = 0; i < lines.length - 1; i += 1) {
    const upper = lines[i];
    const lower = lines[i + 1];
    if (upper.length >= 2 && lower.length >= 1) {
      const tail = upper[upper.length - 1];
      if (tail.isConnective || tail.normalized === "nao") {
        const candidateLower = [tail, ...lower];
        const lowerChars = candidateLower.map((t) => t.text).join(" ").length;
        if (
          measureLineTokensWidth(candidateLower, opts) <= maxWidth &&
          lowerChars <= maxCharsPerLine
        ) {
          upper.pop();
          lower.unshift(tail);
        }
      }
    }
  }

  // Também evita linha final solitária de 1 palavra curta puxando a palavra anterior quando couber
  if (lines.length >= 2) {
    const prev = lines[lines.length - 2];
    const last = lines[lines.length - 1];
    if (last.length === 1 && prev.length >= 3) {
      const moved = prev[prev.length - 1];
      const candidateLast = [moved, ...last];
      if (
        measureLineTokensWidth(candidateLast, opts) <= maxWidth &&
        !moved.isEmphasis
      ) {
        prev.pop();
        last.unshift(moved);
      }
    }
  }

  const normalizedLines = lines.filter((line) => line.length > 0);
  normalizedLines.forEach((line, lineIdx) => {
    for (const tok of line) {
      tok.lineIndex = lineIdx;
    }
  });
  return normalizedLines;
}

function finalizeTokenGroup(
  rawTokens: CaptionToken[],
  groupIdx: number,
  opts: GroupingOptions,
): CaptionGroup {
  const tokens = rawTokens.map((t) => ({ ...t }));
  const lines = wrapGroupIntoLines(tokens, opts);
  const start = tokens[0].start;
  const rawEnd = tokens[tokens.length - 1].end;
  const end =
    tokens.length === 1
      ? Math.max(rawEnd, start + MIN_SOLO_SEC)
      : Math.max(rawEnd, start + 0.16);
  return {
    id: `grp-${tokens[0].segmentId}-${groupIdx}`,
    mode: "words",
    segmentId: tokens[0].segmentId,
    tokens,
    lines,
    start,
    end,
    displayStart: start,
    displayEnd: end,
    rawText: tokens.map((t) => t.text).join(" "),
  };
}

/** Constrói grupos de legendas guiados por fôlego, largura real em pixels e fallback por segmento. */
export function buildCaptionGroups(
  segments: SubtitleSegment[],
  opts: GroupingOptions,
): CaptionGroup[] {
  const groups: CaptionGroup[] = [];
  const maxLines = Math.max(1, opts.maxLines ?? 2);
  const maxWordsPerGroup = opts.maxWordsPerGroup ?? (maxLines >= 3 ? 8 : 6);
  const maxGroupCapacityWidth = opts.maxWidthPx * (maxLines * 0.94);

  let groupCounter = 0;

  for (const seg of segments) {
    if (opts.maxEndSec !== undefined && seg.start > opts.maxEndSec) {
      continue;
    }
    if (opts.minStartSec !== undefined && seg.end < opts.minStartSec) {
      continue;
    }

    const words = seg.words ?? [];
    if (words.length === 0) {
      // Sem timestamps por palavra confiáveis: exibe a frase apenas no intervalo real do segmento
      const rawWords = seg.text.trim().split(/\s+/).filter(Boolean);
      const pseudoTokens: CaptionToken[] = rawWords.map((text, idx) => {
        const normalized = normalizeWordToken(text);
        const emp = matchEmphasis(
          { segmentId: seg.id, wordIndex: idx, normalized, start: seg.start },
          opts.emphasisWords,
        );
        return {
          text,
          normalized,
          start: seg.start,
          end: seg.end,
          segmentId: seg.id,
          wordIndex: idx,
          isConnective: PORTUGUESE_CONNECTIVES.has(normalized),
          isEmphasis: Boolean(emp),
          emphasisRole: emp?.role,
          lineIndex: 0,
        };
      });
      if (pseudoTokens.length > 0) {
        const lines = wrapGroupIntoLines(pseudoTokens, opts);
        groups.push({
          id: `seg-${seg.id}-${groupCounter++}`,
          mode: "segment",
          segmentId: seg.id,
          tokens: pseudoTokens,
          lines,
          start: seg.start,
          end: Math.max(seg.end, seg.start + MIN_SOLO_SEC),
          displayStart: seg.start,
          displayEnd: Math.max(seg.end, seg.start + MIN_SOLO_SEC),
          rawText: seg.text.trim(),
        });
      }
      continue;
    }

    let currentTokens: CaptionToken[] = [];

    for (let wi = 0; wi < words.length; wi += 1) {
      const w = words[wi];
      const text = (w.word || "").trim();
      if (!text) {
        continue;
      }
      if (opts.maxEndSec !== undefined && w.start > opts.maxEndSec + 0.05) {
        continue;
      }
      if (opts.minStartSec !== undefined && w.end < opts.minStartSec - 0.05) {
        continue;
      }

      const normalized = normalizeWordToken(text);
      const emp = matchEmphasis(
        { segmentId: seg.id, wordIndex: wi, normalized, start: w.start },
        opts.emphasisWords,
      );
      const token: CaptionToken = {
        text,
        normalized,
        start: w.start,
        end: Math.max(w.end, w.start + 0.04),
        segmentId: seg.id,
        wordIndex: wi,
        isConnective: PORTUGUESE_CONNECTIVES.has(normalized),
        isEmphasis: Boolean(emp),
        emphasisRole: emp?.role,
        lineIndex: 0,
      };

      if (currentTokens.length > 0) {
        const prev = currentTokens[currentTokens.length - 1];
        const pauseGap = token.start - prev.end;
        const hardBreak =
          pauseGap >= PAUSE_BREAK_SEC || endsWithHardPunctuation(prev.text);
        const clauseBreak =
          (endsWithClausePunctuation(prev.text) && currentTokens.length >= 2) ||
          (pauseGap >= HESITATION_BREAK_SEC && currentTokens.length >= 4);

        const candidate = [...currentTokens, token];
        const wrapped = wrapGroupIntoLines(candidate, opts);
        const exceedsLines =
          wrapped.length > maxLines ||
          measureLineTokensWidth(wrapped[wrapped.length - 1], opts) >
            opts.maxWidthPx ||
          measureLineTokensWidth(candidate, opts) > maxGroupCapacityWidth;

        const exceedsWordCount = candidate.length > maxWordsPerGroup;

        // Não quebrar bem depois de um conectivo se possível: prefere fechar antes dele
        if (hardBreak || clauseBreak || exceedsLines || exceedsWordCount) {
          if (
            !hardBreak &&
            !clauseBreak &&
            currentTokens.length >= 3 &&
            prev.isConnective
          ) {
            const carried = currentTokens.pop()!;
            groups.push(finalizeTokenGroup(currentTokens, groupCounter++, opts));
            currentTokens = [carried, token];
          } else {
            groups.push(finalizeTokenGroup(currentTokens, groupCounter++, opts));
            currentTokens = [token];
          }
          continue;
        }
      }

      currentTokens.push(token);
    }

    if (currentTokens.length > 0) {
      groups.push(finalizeTokenGroup(currentTokens, groupCounter++, opts));
    }
  }

  // Segunda passagem: evita grupos mínimos de palavra solitária com < MIN_SOLO_SEC e preenche micro-pausas (< 0.24s)
  for (let i = 0; i < groups.length - 1; i += 1) {
    const cur = groups[i];
    const next = groups[i + 1];
    const gap = next.start - cur.end;

    // Respeita pausas expressivas (>= PAUSE_BREAK_SEC) para a tela respirar em silêncios reais
    if (gap > 0 && gap <= BRIDGE_GAP_MAX_SEC) {
      cur.displayEnd = next.start;
    } else if (gap > BRIDGE_GAP_MAX_SEC) {
      // Estende cauda suave mínima se grupo foi curto, sem invadir a pausa expressiva
      cur.displayEnd = Math.min(next.start - 0.08, Math.max(cur.end, cur.start + MIN_SOLO_SEC));
    } else if (gap < 0) {
      // Impede sobreposição temporal de dois grupos seguidos
      cur.displayEnd = Math.max(cur.start + 0.12, next.start);
    }
  }

  return groups;
}

export function findActiveCaptionGroup(
  groups: CaptionGroup[],
  currentSeconds: number,
): { group: CaptionGroup; activeTokenIndex: number } | null {
  for (let i = 0; i < groups.length; i += 1) {
    const g = groups[i];
    if (currentSeconds >= g.displayStart && currentSeconds < g.displayEnd) {
      let activeTokenIndex = -1;
      if (g.mode === "words") {
        for (let wi = 0; wi < g.tokens.length; wi += 1) {
          if (currentSeconds >= g.tokens[wi].start) {
            activeTokenIndex = wi;
          }
        }
      }
      return { group: g, activeTokenIndex };
    }
  }
  return null;
}
