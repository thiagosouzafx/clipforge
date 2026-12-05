"""Alinhamento conservador palavra a palavra (LCS) para correções textuais de transcrição."""

from __future__ import annotations

import argparse
import copy
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Any
import unicodedata

from .runtime import read_json, write_json


class AlignmentRewriteError(ValueError):
    """Levantada quando o texto corrigido reescreve o trecho além do limite conservador."""


def normalize_token(token: str) -> str:
    """Normaliza palavra para comparação lexical ignorando acentos, caixa e pontuação."""
    decomposed = unicodedata.normalize("NFKD", token.casefold())
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return "".join(re.findall(r"[^\W_]+", stripped))


@dataclass
class AlignedToken:
    """Resultado de alinhamento para uma palavra do texto corrigido."""

    index: int
    word: str
    normalized: str
    status: str  # "exact" | "merged" | "substituted" | "review"
    start: float | None = None
    end: float | None = None
    source_start: float | None = None
    source_end: float | None = None
    probability: float = 1.0
    observed_indices: list[int] = field(default_factory=list)
    reason: str | None = None

    def to_word_dict(self) -> dict[str, Any]:
        """Converte para o formato canônico de `transcript.json`."""
        return {
            "word": self.word,
            "start": round(float(self.start or 0.0), 3),
            "end": round(float(self.end or 0.0), 3),
            "probability": round(float(self.probability), 3),
            "source_start": round(float(self.source_start if self.source_start is not None else (self.start or 0.0)), 3),
            "source_end": round(float(self.source_end if self.source_end is not None else (self.end or 0.0)), 3),
        }


@dataclass
class SegmentAlignmentResult:
    """Resultado consolidado do alinhamento conservador de um segmento."""

    segment_id: int
    text: str
    coverage: float
    word_timing_reliable: bool
    needs_review: bool
    tokens: list[AlignedToken] = field(default_factory=list)
    review_items: list[dict[str, Any]] = field(default_factory=list)
    deleted_observed: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "text": self.text,
            "coverage": round(self.coverage, 4),
            "word_timing_reliable": self.word_timing_reliable,
            "needs_review": self.needs_review,
            "tokens": [asdict(token) for token in self.tokens],
            "review_items": self.review_items,
            "deleted_observed": self.deleted_observed,
        }


def _lcs_earliest_pairs(seq_a: list[str], seq_b: list[str]) -> list[tuple[int, int]]:
    """Retorna pares (i, j) da LCS preferindo os índices mais à esquerda em caso de empate."""
    m, n = len(seq_a), len(seq_b)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        row = dp[i]
        next_row = dp[i + 1]
        ai = seq_a[i]
        for j in range(n - 1, -1, -1):
            if ai == seq_b[j] and ai != "":
                row[j] = 1 + next_row[j + 1]
            else:
                row[j] = row[j + 1] if row[j + 1] >= next_row[j] else next_row[j]

    pairs: list[tuple[int, int]] = []
    i = j = 0
    while i < m and j < n:
        if seq_a[i] == seq_b[j] and seq_a[i] != "" and dp[i][j] == 1 + dp[i + 1][j + 1]:
            pairs.append((i, j))
            i += 1
            j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    return pairs


def _unambiguous_lcs_anchors(obs_norms: list[str], corr_norms: list[str]) -> list[tuple[int, int]]:
    """Mantém apenas âncoras idênticas nos alinhamentos LCS mais cedo e mais tarde."""
    earliest = _lcs_earliest_pairs(obs_norms, corr_norms)
    if not earliest:
        return []
    m, n = len(obs_norms), len(corr_norms)
    rev_pairs = _lcs_earliest_pairs(list(reversed(obs_norms)), list(reversed(corr_norms)))
    latest = {(m - 1 - ri, n - 1 - rj) for ri, rj in rev_pairs}
    return [pair for pair in earliest if pair in latest]


def _word_bounds(word_obj: dict[str, Any]) -> tuple[float, float, float, float]:
    start = float(word_obj["start"])
    end = float(word_obj["end"])
    src_start = float(word_obj.get("source_start", start))
    src_end = float(word_obj.get("source_end", end))
    return start, end, src_start, src_end


def _span_timing(obs_slice: list[dict[str, Any]]) -> tuple[float, float, float, float, float]:
    first_start, _, first_src_start, _ = _word_bounds(obs_slice[0])
    _, last_end, _, last_src_end = _word_bounds(obs_slice[-1])
    prob = min(float(w.get("probability", 1.0)) for w in obs_slice)
    return first_start, max(first_start, last_end), first_src_start, max(first_src_start, last_src_end), prob


def _is_ambiguous_repeat_gap(obs_slice: list[dict[str, Any]], corr_slice: list[str], obs_norms: list[str], oi0: int, oi1: int) -> bool:
    """Detecta repetições ambíguas no entorno de um intervalo não ancorado."""
    if not obs_slice or not corr_slice:
        return False
    gap_obs_norms = [normalize_token(w.get("word", w.get("text", ""))) for w in obs_slice]
    gap_corr_norms = [normalize_token(tok) for tok in corr_slice]
    if any(tok for tok in gap_corr_norms if tok and gap_obs_norms.count(tok) > gap_corr_norms.count(tok)):
        return True
    if any(tok for tok in gap_obs_norms if tok and gap_obs_norms.count(tok) > 1):
        return True
    # Verifica também se uma única palavra no gap já estava repetida adjacente fora dele
    if len(gap_obs_norms) == 1 and gap_corr_norms == gap_obs_norms:
        tok = gap_obs_norms[0]
        if (oi0 > 0 and obs_norms[oi0 - 1] == tok) or (oi1 < len(obs_norms) and obs_norms[oi1] == tok):
            return True
    return False


def align_words(
    observed_words: list[dict[str, Any]],
    corrected_text: str,
    *,
    segment_id: int = 0,
    min_coverage: float = 0.50,
) -> SegmentAlignmentResult:
    """Alinha palavras corrigidas às palavras observadas usando LCS conservador.

    Regras:
    - Âncoras inequívocas (iguais nos alinhamentos LCS mais cedo e mais tarde) mantêm os tempos exatos.
    - Entre duas âncoras inequívocas (ou borda do segmento), concatenações (ex.: "Clip Forge" -> "ClipForge")
      herdam o intervalo [primeira.start, última.end]; trocas 1-para-1 herdam o intervalo único.
    - Repetições ambíguas e inserções sem tempo confiável são marcadas como `review` sem tempos sintéticos.
    - Reescritas extensas com cobertura abaixo de `min_coverage` levantam `AlignmentRewriteError`.
    """
    corr_raw = [tok for tok in corrected_text.strip().split() if tok]
    if not corr_raw:
        raise ValueError("Texto corrigido vazio.")
    if not observed_words:
        tokens = [
            AlignedToken(
                index=idx,
                word=tok,
                normalized=normalize_token(tok),
                status="review",
                reason="missing_word_timestamps",
            )
            for idx, tok in enumerate(corr_raw)
        ]
        return SegmentAlignmentResult(
            segment_id=segment_id,
            text=" ".join(corr_raw),
            coverage=0.0,
            word_timing_reliable=False,
            needs_review=True,
            tokens=tokens,
            review_items=[{"segment_id": segment_id, "reason": "missing_word_timestamps", "tokens": corr_raw}],
        )

    obs_norms = [normalize_token(w.get("word", w.get("text", ""))) for w in observed_words]
    corr_norms = [normalize_token(tok) for tok in corr_raw]
    anchors = _unambiguous_lcs_anchors(obs_norms, corr_norms)

    tokens_out: list[AlignedToken] = []
    review_items: list[dict[str, Any]] = []
    deleted_observed: list[dict[str, Any]] = []
    obs_matched_count = 0

    boundaries = [(-1, -1), *anchors, (len(observed_words), len(corr_raw))]

    for pos in range(len(boundaries) - 1):
        prev_oi, prev_ci = boundaries[pos]
        next_oi, next_ci = boundaries[pos + 1]

        oi0, oi1 = prev_oi + 1, next_oi
        ci0, ci1 = prev_ci + 1, next_ci
        obs_gap = observed_words[oi0:oi1]
        corr_gap = corr_raw[ci0:ci1]
        obs_gap_norms = obs_norms[oi0:oi1]
        corr_gap_norms = corr_norms[ci0:ci1]

        # 1. Processa o intervalo não ancorado [ci0:ci1] vs [oi0:oi1]
        if corr_gap:
            concat_obs = "".join(obs_gap_norms)
            if (
                len(corr_gap) == 1
                and len(obs_gap) >= 2
                and concat_obs
                and concat_obs == corr_gap_norms[0]
            ):
                s, e, ss, se, prob = _span_timing(obs_gap)
                obs_matched_count += len(obs_gap)
                tokens_out.append(
                    AlignedToken(
                        index=ci0,
                        word=corr_gap[0],
                        normalized=corr_gap_norms[0],
                        status="merged",
                        start=s,
                        end=e,
                        source_start=ss,
                        source_end=se,
                        probability=prob,
                        observed_indices=list(range(oi0, oi1)),
                    )
                )
            elif len(corr_gap) == 1 and len(obs_gap) == 1 and not _is_ambiguous_repeat_gap(
                obs_gap, corr_gap, obs_norms, oi0, oi1
            ):
                s, e, ss, se, prob = _word_bounds(obs_gap[0]) + (float(obs_gap[0].get("probability", 1.0)),)
                obs_matched_count += 1
                tokens_out.append(
                    AlignedToken(
                        index=ci0,
                        word=corr_gap[0],
                        normalized=corr_gap_norms[0],
                        status="substituted",
                        start=s,
                        end=e,
                        source_start=ss,
                        source_end=se,
                        probability=prob,
                        observed_indices=[oi0],
                    )
                )
            else:
                reason = "ambiguous_repeat" if _is_ambiguous_repeat_gap(obs_gap, corr_gap, obs_norms, oi0, oi1) or (
                    set(corr_gap_norms) & set(obs_gap_norms)
                ) else (
                    "insertion_without_timing" if not obs_gap else "unanchored_mismatch"
                )
                review_items.append(
                    {
                        "segment_id": segment_id,
                        "reason": reason,
                        "corrected_indices": list(range(ci0, ci1)),
                        "corrected_tokens": corr_gap,
                        "observed_indices": list(range(oi0, oi1)),
                        "observed_tokens": [w.get("word", w.get("text", "")) for w in obs_gap],
                    }
                )
                for offset, raw_tok in enumerate(corr_gap):
                    tokens_out.append(
                        AlignedToken(
                            index=ci0 + offset,
                            word=raw_tok,
                            normalized=corr_gap_norms[offset],
                            status="review",
                            reason=reason,
                        )
                    )
        elif obs_gap:
            deleted_observed.append(
                {
                    "segment_id": segment_id,
                    "observed_indices": list(range(oi0, oi1)),
                    "observed_tokens": [w.get("word", w.get("text", "")) for w in obs_gap],
                }
            )

        # 2. Processa a própria âncora à direita (se não for o sentinela final)
        if next_oi < len(observed_words) and next_ci < len(corr_raw):
            obs_matched_count += 1
            obs_word = observed_words[next_oi]
            s, e, ss, se = _word_bounds(obs_word)
            tokens_out.append(
                AlignedToken(
                    index=next_ci,
                    word=corr_raw[next_ci],
                    normalized=corr_norms[next_ci],
                    status="exact",
                    start=s,
                    end=e,
                    source_start=ss,
                    source_end=se,
                    probability=float(obs_word.get("probability", 1.0)),
                    observed_indices=[next_oi],
                )
            )

    coverage = obs_matched_count / max(len(observed_words), len(corr_raw))
    if len(observed_words) >= 3 and coverage < min_coverage:
        raise AlignmentRewriteError(
            f"Segmento {segment_id}: cobertura lexical {coverage:.0%} abaixo do mínimo {min_coverage:.0%}; "
            "correção caracteriza reescrita em vez de revisão conservadora."
        )

    needs_review = len(review_items) > 0
    return SegmentAlignmentResult(
        segment_id=segment_id,
        text=" ".join(corr_raw),
        coverage=coverage,
        word_timing_reliable=not needs_review,
        needs_review=needs_review,
        tokens=tokens_out,
        review_items=review_items,
        deleted_observed=deleted_observed,
    )


def apply_transcript_corrections(
    transcript_path: str | Path,
    corrections: dict[int, str] | list[dict[str, Any]],
    *,
    min_coverage: float = 0.50,
    keep_backup: bool = True,
) -> dict[str, Any]:
    """Aplica correções textuais ao `transcript.json` preservando timestamps via LCS conservador.

    Quando há repetições ambíguas ou inserções sem tempo confiável no segmento,
    preserva o texto corrigido sem fabricar timestamps sintéticos por palavra
    (`words` vazio e sinalização em `review_items`) para exibição segura no nível de segmento.
    """
    t_path = Path(transcript_path).resolve()
    transcript = read_json(t_path)
    if keep_backup:
        backup_path = t_path.with_name("transcript.original.json")
        if not backup_path.exists():
            write_json(backup_path, transcript)

    if isinstance(corrections, dict):
        correction_map = {int(k): str(v) for k, v in corrections.items()}
    else:
        correction_map = {}
        for item in corrections:
            seg_id = int(item["segmentId"] if "segmentId" in item else item["id"])
            correction_map[seg_id] = str(item["text"])

    updated = copy.deepcopy(transcript)
    by_id = {int(seg["id"]): seg for seg in updated.get("segments", []) if "id" in seg}
    missing = [seg_id for seg_id in correction_map if seg_id not in by_id]
    if missing:
        raise ValueError(f"Segmentos ausentes na transcrição: {missing}")

    results: list[dict[str, Any]] = []
    review_items: list[dict[str, Any]] = []

    for seg_id, new_text in correction_map.items():
        seg = by_id[seg_id]
        obs_words = list(seg.get("words") or [])
        aligned = align_words(
            obs_words,
            new_text,
            segment_id=seg_id,
            min_coverage=min_coverage,
        )
        seg["text"] = aligned.text
        if aligned.word_timing_reliable:
            seg["words"] = [tok.to_word_dict() for tok in aligned.tokens]
            seg["alignment_status"] = "aligned"
        else:
            # Nunca interpolar tempos uniformes falsos para palavras sem âncora confiável
            seg["words"] = []
            seg["alignment_status"] = "segment_only_review"
            review_items.extend(aligned.review_items)
        results.append(aligned.to_dict())

    write_json(t_path, updated)
    return {
        "status": "needs_review" if review_items else "aligned",
        "transcript": str(t_path),
        "segments_updated": len(results),
        "review_items": review_items,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aplica correções textuais à transcrição com alinhamento LCS.")
    parser.add_argument("transcript", help="Caminho para transcript.json")
    parser.add_argument("corrections", help="JSON com lista [{id|segmentId, text}] ou mapa {id: text}")
    parser.add_argument("--min-coverage", type=float, default=0.50)
    args = parser.parse_args(argv)

    corrections = read_json(args.corrections)
    report = apply_transcript_corrections(
        args.transcript,
        corrections,
        min_coverage=args.min_coverage,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
