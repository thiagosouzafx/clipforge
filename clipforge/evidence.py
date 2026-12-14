"""Compact transcript queries and transactional boundary adjustments."""

import argparse
import copy
import json
from pathlib import Path
import re
import sys
import unicodedata
from collections import Counter

from .jobpaths import work
from .finishing import propose_acoustic_snap, snap_word_tails
from .gatekeeper import Gatekeeper, editorial_digest
from jsonschema import ValidationError
from .pack_transcripts import write_takes_packed_for_job
from .runtime import digest, operation_lock, read_json, write_json
from .speech_regions import snap_range_to_speech


def bounds(item):
    return (item.get("source_start", item.get("start")),
            item.get("source_end", item.get("end")))


def text_tokens(text):
    text = unicodedata.normalize("NFKD", text.casefold())
    return re.findall(r"[^\W_]+", "".join(c for c in text if not unicodedata.combining(c)))


def query(transcript, start, end, words=False):
    if start < 0 or end <= start:
        raise ValueError("Intervalo inválido.")
    rows = []
    for segment in transcript["segments"]:
        for index,item in enumerate(segment.get("words", []) if words else [segment]):
            left, right = bounds(item)
            if left is not None and right is not None and left < end and right > start:
                rows.append({**({"segmentId":segment["id"],"wordIndex":index} if words and "id" in segment else {}), "start": left, "end": right, "text": item.get("text", item.get("word", ""))})
    return rows


def find_phrase(transcript, phrase, start=0, end=float("inf")):
    target = text_tokens(phrase)
    if not target:
        raise ValueError("Frase vazia.")
    tokens = []
    for row in query(transcript, start, end, words=True):
        tokens.extend((token, row["start"], row["end"]) for token in text_tokens(row["text"]))
    matches = []
    for index in range(len(tokens) - len(target) + 1):
        if [x[0] for x in tokens[index:index + len(target)]] == target:
            matches.append({"start": tokens[index][1], "end": tokens[index + len(target) - 1][2]})
    return matches


def compute_emphasis_metrics(baseline_words, final_words):
    """Compara escolhas iniciais da curadora com o resultado final: mantidas, trocadas, removidas e novas."""
    base_list = list(baseline_words or [])
    curr_list = list(final_words or [])

    def _slot(w):
        return (int(w.get("segmentId", -1)), int(w.get("wordIndex", -1)))

    base_map = {_slot(w): w for w in base_list}
    curr_map = {_slot(w): w for w in curr_list}

    kept = 0
    modified_role = 0
    dropped = []
    added_slots = []

    for slot, b_word in base_map.items():
        if slot in curr_map:
            c_word = curr_map[slot]
            same_meta = (
                b_word.get("role") == c_word.get("role")
                and bool(b_word.get("sfx")) == bool(c_word.get("sfx"))
                and b_word.get("sfxRole") == c_word.get("sfxRole")
            )
            if same_meta:
                kept += 1
            else:
                modified_role += 1
        else:
            dropped.append(slot)

    for slot in curr_map:
        if slot not in base_map:
            added_slots.append(slot)

    slot_swaps = min(len(dropped), len(added_slots))
    swapped = modified_role + slot_swaps
    removed = len(dropped) - slot_swaps
    added = len(added_slots) - slot_swaps

    return {
        "baseline_count": len(base_list),
        "final_count": len(curr_list),
        "kept": kept,
        "swapped": swapped,
        "removed": removed,
        "added": added,
    }


def _validate_emphasis_words(clip, transcript, presentation):
    emphasis_words = presentation.get("emphasisWords")
    if not emphasis_words:
        return
    segments_by_id = {seg["id"]: seg for seg in transcript.get("segments", []) if "id" in seg}
    clip_start = float(clip["source_start_seconds"])
    clip_end = float(clip["source_end_seconds"])
    for item in emphasis_words:
        seg_id = item["segmentId"]
        if seg_id not in segments_by_id:
            raise ValueError(f"{clip['id']}: segmentId {seg_id} de emphasisWords ausente na transcrição.")
        segment = segments_by_id[seg_id]
        words = segment.get("words") or []
        idx = int(item["wordIndex"])
        expected_tokens = text_tokens(item["word"])
        src_start = float(item["sourceStart"])
        if words:
            if not 0 <= idx < len(words):
                raise ValueError(f"{clip['id']}: wordIndex {idx} fora do segmento {seg_id}.")
            word_obj = words[idx]
            actual_tokens = text_tokens(word_obj.get("word", word_obj.get("text", "")))
            if expected_tokens and actual_tokens != expected_tokens:
                raise ValueError(
                    f"{clip['id']}: palavra '{item['word']}' diverge da transcrição no segmento {seg_id}[{idx}]."
                )
            w_start, w_end = bounds(word_obj)
            if w_start is None or w_end is None:
                raise ValueError(f"{clip['id']}: palavra {seg_id}[{idx}] sem timestamp.")
            if abs(src_start - float(w_start)) > 0.15:
                raise ValueError(
                    f"{clip['id']}: sourceStart {src_start} diverge de {w_start} para '{item['word']}'."
                )
            if float(w_end) <= clip_start - 0.1 or float(w_start) >= clip_end + 0.1:
                raise ValueError(f"{clip['id']}: palavra '{item['word']}' fora dos limites do corte.")
        else:
            seg_tokens = text_tokens(segment.get("text", ""))
            if not 0 <= idx < len(seg_tokens):
                raise ValueError(f"{clip['id']}: wordIndex {idx} fora do texto do segmento {seg_id}.")
            if expected_tokens and [seg_tokens[idx]] != expected_tokens:
                raise ValueError(f"{clip['id']}: palavra '{item['word']}' diverge do segmento {seg_id}[{idx}].")
            s_start, s_end = bounds(segment)
            if s_start is None or s_end is None or not float(s_start) - 0.1 <= src_start <= float(s_end) + 0.1:
                raise ValueError(f"{clip['id']}: sourceStart fora do segmento {seg_id}.")
            if float(s_end) <= clip_start - 0.1 or float(s_start) >= clip_end + 0.1:
                raise ValueError(f"{clip['id']}: segmento {seg_id} de emphasisWords fora dos limites do corte.")


def packets(plan, transcript, ids, context=30):
    result = []
    for clip_id in ids:
        matches = [c for c in plan["clips"] if c["id"] == clip_id]
        if len(matches) != 1:
            raise ValueError(f"ID ausente ou ambíguo: {clip_id}")
        clip = matches[0]
        start, end = clip["source_start_seconds"], clip["source_end_seconds"]
        result.append({"id": clip_id, "version": clip["version"], "start": start, "end": end,
                       "segments": query(transcript, max(0, start - context), end + context)})
    return {"duration_policy": plan["duration_policy"], "candidates": result}


def apply_adjustments(plan_path, transcript_path, request_path, respect_manual_trim=False):
    plan_path = Path(plan_path).resolve()
    request = read_json(request_path)
    with operation_lock(plan_path.with_suffix(".lock")):
        original = read_json(plan_path)
        signature = digest({"request": request, "respect_manual_trim": bool(respect_manual_trim)})
        receipt = work(plan_path.parent, "adjustments") / f"{signature}.json"
        if receipt.exists() and read_json(receipt)["after"] == digest(original):
            return {"status": "cached", "artifact": str(plan_path)}
        transcript = read_json(transcript_path)
        source_path = (plan_path.parent / original["source"]["path"]).resolve()
        plan = copy.deepcopy(original)
        changes = []
        seen = set()
        if not isinstance(request, list) or not request:
            raise ValueError("Informe uma lista não vazia de ajustes.")
        for adjustment in request:
            allowed_keys = {
                "id", "expected_version", "start", "end",
                "start_phrase", "end_phrase", "search", "presentation",
                "manual_trim", "snap",
            }
            if set(adjustment) - allowed_keys:
                raise ValueError("Campo de ajuste desconhecido.")
            clip_id = adjustment["id"]
            matches = [c for c in plan["clips"] if c["id"] == clip_id]
            if clip_id in seen or len(matches) != 1:
                raise ValueError(f"ID repetido, ausente ou ambíguo: {clip_id}")
            seen.add(clip_id)
            clip = matches[0]
            if adjustment["expected_version"] != clip["version"]:
                raise ValueError(f"{clip_id}: versão alterada; releia o estado.")
            before = [clip["source_start_seconds"], clip["source_end_seconds"]]
            for side in ("start", "end"):
                field = f"source_{side}_seconds"
                if side in adjustment and f"{side}_phrase" in adjustment:
                    raise ValueError("Escolha segundos ou frase para cada borda.")
                if side in adjustment:
                    clip[field] = float(adjustment[side])
                if f"{side}_phrase" in adjustment:
                    search = adjustment.get("search", [0, plan["source"]["duration_seconds"]])
                    found = find_phrase(transcript, adjustment[f"{side}_phrase"], *search)
                    if len(found) != 1:
                        raise ValueError(f"{clip_id}: frase com {len(found)} ocorrências; delimite search.")
                    clip[field] = found[0][side]
            start, end = clip["source_start_seconds"], clip["source_end_seconds"]
            if not 0 <= start < end <= plan["source"]["duration_seconds"]:
                raise ValueError(f"{clip_id}: limites fora da fonte.")
            is_manual = respect_manual_trim or bool(adjustment.get("manual_trim"))
            snap_info = None
            if before != [start, end] and adjustment.get("snap", True):
                snap_info = propose_acoustic_snap(source_path, start, end)
                if snap_info.get("available") and not is_manual:
                    if ("start" in adjustment or "start_phrase" in adjustment) and snap_info.get("start_unambiguous"):
                        if snap_info["snapped_start"] < end - 0.5:
                            start = snap_info["snapped_start"]
                            clip["source_start_seconds"] = start
                    if ("end" in adjustment or "end_phrase" in adjustment) and snap_info.get("end_unambiguous"):
                        if snap_info["snapped_end"] > start + 0.5 and snap_info["snapped_end"] <= plan["source"]["duration_seconds"]:
                            end = snap_info["snapped_end"]
                            clip["source_end_seconds"] = end
            visual_changed = "presentation" in adjustment and adjustment["presentation"] != clip.get("presentation")
            if before == [start, end] and not visual_changed:
                continue
            if before == [start, end]:
                prev_emphasis = list((clip.get("presentation") or {}).get("emphasisWords") or [])
                _validate_emphasis_words(clip, transcript, adjustment["presentation"])
                new_emphasis = list((adjustment["presentation"] or {}).get("emphasisWords") or [])
                audit_metrics = compute_emphasis_metrics(prev_emphasis, new_emphasis)
                editorial_version = clip.get("editorial_version", clip["version"])
                clip.update(version=clip["version"] + 1, human_decision="pending", render_status="not_started",
                            presentation=adjustment["presentation"], editorial_version=editorial_version,
                            editorial_sha256=editorial_digest(plan, clip))
                for field in ("human_approval_version", "approval_snapshot_sha256", "render_path", "preview_path"):
                    clip.pop(field, None)
                changes.append({
                    "id": clip_id,
                    "presentation_changed": True,
                    "version": clip["version"],
                    "emphasis_metrics": audit_metrics,
                })
                continue
            clip.update(version=clip["version"] + 1, duration_seconds=end - start,
                        curation_status="revise", human_decision="pending", render_status="not_started", reviews=[])
            for field in ("human_approval_version", "approval_snapshot_sha256", "render_path", "preview_path",
                          "editorial_version", "editorial_sha256", "presentation", "human_editorial_approval"):
                clip.pop(field, None)
            change_entry = {"id": clip_id, "before": before, "after": [start, end], "version": clip["version"]}
            if snap_info and snap_info.get("available"):
                change_entry["acoustic_snap"] = snap_info
            changes.append(change_entry)
        Gatekeeper().validator.validate(plan)
        # The backup makes an interrupted promotion recoverable; the plan itself is atomic.
        backup = work(plan_path.parent, "adjustments") / f"before-{digest(original)}.json"
        write_json(backup, original)
        write_json(receipt, {"request": request, "before": digest(original), "after": digest(plan), "changes": changes})
        write_json(plan_path, plan)
        return {"status": "executed", "artifact": str(plan_path), "changes": changes}


def snap_plan_borders(
    plan_path: Path | str,
    *,
    clip_ids: list[str] | None = None,
    apply_changes: bool = False,
) -> dict:
    """Detecta bordas acústicas via silencedetect/speech_regions e opcionalmente ajusta o edit-plan.json."""
    plan_p = Path(plan_path).resolve()
    plan = read_json(plan_p)
    src_raw = (plan.get("source") or {}).get("path", "")
    src_media = Path(src_raw) if Path(src_raw).is_absolute() else (plan_p.parent / src_raw).resolve()
    target_ids = set(clip_ids or [c["id"] for c in plan.get("clips", [])])
    rows = []
    updated = 0
    for cl in plan.get("clips", []):
        if cl["id"] not in target_ids:
            continue
        s0 = float(cl["source_start_seconds"])
        s1 = float(cl["source_end_seconds"])
        fin = propose_acoustic_snap(src_media, s0, s1)
        sp = snap_range_to_speech(src_media, s0, s1) if src_media.is_file() and src_media.stat().st_size > 1024 else {
            "start": s0, "end": s1, "snapped": False, "start_delta": 0.0, "end_delta": 0.0,
        }
        cand_start = sp["start"] if sp.get("snapped") else fin.get("snapped_start", s0)
        cand_end = sp["end"] if sp.get("snapped") else fin.get("snapped_end", s1)
        row = {
            "id": cl["id"],
            "original": [s0, s1],
            "proposed": [round(float(cand_start), 3), round(float(cand_end), 3)],
            "speech_snap": sp,
            "finishing_snap": fin,
            "applied": False,
        }
        if apply_changes and cand_end - cand_start >= 0.5 and (abs(cand_start - s0) >= 0.02 or abs(cand_end - s1) >= 0.02):
            cl["source_start_seconds"] = round(float(cand_start), 3)
            cl["source_end_seconds"] = round(float(cand_end), 3)
            cl["duration_seconds"] = round(cl["source_end_seconds"] - cl["source_start_seconds"], 3)
            row["applied"] = True
            updated += 1
        rows.append(row)
    if apply_changes and updated:
        Gatekeeper().validator.validate(plan)
        write_json(plan_p, plan)
    return {"status": "executed", "updated": updated, "snaps": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    window = commands.add_parser("window")
    window.add_argument("--transcript", required=True, type=Path)
    window.add_argument("--start", required=True, type=float)
    window.add_argument("--end", required=True, type=float)
    window.add_argument("--words", action="store_true")
    window.add_argument("--tag", help="quem está lendo (ex.: A-parte2): registra o trecho em curadoria/leituras.jsonl")
    find = commands.add_parser("find")
    find.add_argument("--transcript", required=True, type=Path)
    find.add_argument("--phrase", required=True)
    find.add_argument("--start", type=float, default=0)
    find.add_argument("--end", type=float, default=float("inf"))
    pack = commands.add_parser("pack")
    pack.add_argument("--plan", required=True, type=Path)
    pack.add_argument("--transcript", required=True, type=Path)
    pack.add_argument("--clip", action="append", required=True)
    pack.add_argument("--context", type=float, default=30)
    pack.add_argument("--output", required=True, type=Path)
    apply = commands.add_parser("apply")
    apply.add_argument("--plan", required=True, type=Path)
    apply.add_argument("--transcript", required=True, type=Path)
    apply.add_argument("--request", required=True, type=Path)
    apply.add_argument("--respect-manual-trim", action="store_true")
    snap = commands.add_parser("snap")
    snap.add_argument("--plan", required=True, type=Path)
    snap.add_argument("--transcript", required=True, type=Path)
    snap.add_argument("--clip", action="append")
    snap.add_argument("--apply-tails", action="store_true")
    snap.add_argument("--apply-borders", action="store_true")
    status = commands.add_parser("status")
    status.add_argument("--job-dir", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.command == "status":
            plan_path = args.job_dir / "edit-plan.json"
            clips = read_json(plan_path).get("clips", []) if plan_path.exists() else []
            checkpoint = args.job_dir / "ingestion-checkpoint.json"
            production = args.job_dir / "production-state.json"
            result = {"job": str(args.job_dir.resolve()),
                      "ingestion": read_json(checkpoint).get("status") if checkpoint.exists() else "not_recorded",
                      "curation": dict(Counter(c.get("curation_status", "unknown") for c in clips)),
                      "human": dict(Counter(c.get("human_decision", "unknown") for c in clips)),
                      "production": dict(Counter(c.get("status", "unknown") for c in read_json(production)["clips"].values())) if production.exists() else {},
                      "transcript_exists": (args.job_dir / "transcript.json").is_file(),
                      "lock_exists": (args.job_dir / "edit-plan.lock").exists()}
        elif args.command == "apply":
            result = apply_adjustments(args.plan, args.transcript, args.request, respect_manual_trim=args.respect_manual_trim)
        elif args.command == "snap":
            plan_obj = read_json(args.plan)
            src_media = (Path(args.plan).resolve().parent / plan_obj["source"]["path"]).resolve()
            t_path = Path(args.transcript).resolve()
            transcript_obj = read_json(t_path)
            target_ids = set(args.clip or [c["id"] for c in plan_obj["clips"]])
            if getattr(args, "apply_borders", False):
                border_res = snap_plan_borders(args.plan, clip_ids=list(target_ids), apply_changes=True)
                plan_obj = read_json(args.plan)
            else:
                border_res = None
            snap_rows = []
            for cl in plan_obj["clips"]:
                if cl["id"] not in target_ids:
                    continue
                sp = snap_range_to_speech(src_media, cl["source_start_seconds"], cl["source_end_seconds"]) if src_media.is_file() else {}
                row = {"id": cl["id"], "speech_snap": sp, **propose_acoustic_snap(src_media, cl["source_start_seconds"], cl["source_end_seconds"])}
                if args.apply_tails:
                    segs = [s for s in transcript_obj.get("segments", []) if s["source_end"] >= cl["source_start_seconds"] and s["source_start"] <= cl["source_end_seconds"]]
                    row["tails_trimmed"] = snap_word_tails(segs, src_media)
                snap_rows.append(row)
            if args.apply_tails:
                backup_orig = t_path.with_name("transcript.original.json")
                if not backup_orig.exists():
                    write_json(backup_orig, read_json(t_path))
                write_json(t_path, transcript_obj)
            result = {"status": "executed", "snaps": snap_rows, **({"borders_updated": border_res["updated"]} if border_res else {})}
        elif args.command == "pack":
            if args.context < 0:
                raise ValueError("Contexto negativo.")
            result = packets(read_json(args.plan), read_json(args.transcript), args.clip, args.context)
            write_json(args.output, result)
            packed_md = write_takes_packed_for_job(Path(args.plan).resolve().parent)
            result = {"status": "executed", "artifact": str(args.output), "takes_packed": str(packed_md), "candidates": len(result["candidates"])}
        elif args.command == "find":
            result = {"matches": find_phrase(read_json(args.transcript), args.phrase, args.start, args.end)}
        else:
            result = {"segments": query(read_json(args.transcript), args.start, args.end, args.words)}
            if args.tag:
                from .descoberta import log_read
                log_read(args.transcript, args.tag, args.start, args.end)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, OSError, KeyError, ValidationError) as error:
        print(json.dumps({"status": "failed", "error": getattr(error, "message", str(error))[:1800]}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
