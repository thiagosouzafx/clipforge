"""Create per-clip, draggable Studio selections and import them explicitly."""
import argparse
import json
import re
import shutil
from pathlib import Path

from .jobpaths import work
from .evidence import apply_adjustments
from .finishing import propose_acoustic_snap
from .gatekeeper import Gatekeeper, editorial_digest
from .runtime import digest, operation_lock, read_json, write_json
from .studio import get_passed_candidates, load_proxy_manifest

FPS = 30
MARKER = 'CORTE - arraste as bordas'
SAFE_PRESENTATION_FIELDS = (
    'openingHook',
    'showSubtitles',
    'subtitleFontSize',
    'captionPreset',
    'captionConfig',
    'audioAdjustments',
    'sourceIntervals',
)


def frame(seconds):
    return int(seconds * FPS + 0.5)


def selection_file(directory, clip_id):
    if not re.fullmatch(r'clip-[A-Za-z0-9_-]+', clip_id):
        raise ValueError('ID de corte inválido')
    return directory / (clip_id + '.tsx')


def setup(job_dir, workspace=Path('.'), extend=False):
    job_dir, workspace = Path(job_dir).resolve(), Path(workspace).resolve()
    directory = workspace / 'remotion' / 'trim-edits' / job_dir.name
    root = workspace / 'remotion' / 'Root.tsx'
    manifest = {x['clip_id']: x for x in load_proxy_manifest(job_dir)}
    clips = get_passed_candidates(job_dir)
    if not clips:
        raise ValueError('Nenhum corte elegível')
    entries = []
    if directory.exists():
        if not extend:
            raise ValueError('Ajustes já existem: preservados; não recriar por cima.')
        baseline = read_json(directory / 'baseline.json')
        if Path(baseline['job']).resolve() != job_dir:
            raise ValueError('Job divergente')
        entries = baseline['entries']
        known = {entry['id'] for entry in entries}
        clips = [clip for clip in clips if clip['id'] not in known]
        if not clips:
            return {'status':'cached','count':len(entries),'directory':str(directory)}
    for clip in clips:
        selection_file(directory, clip['id'])
        if clip['id'] not in manifest:
            raise ValueError(f"Proxy ausente: {clip['id']}")
    original = root.read_text(encoding='utf-8')
    insertion = 'import {TrimReviewCompositions} from "./trim-edits/' + job_dir.name + '/index";\n'
    registered = insertion.strip() in original and '<TrimReviewCompositions />' in original
    if ('TrimReviewCompositions' in original and not registered) or original.count('    </>') != 1:
        raise ValueError('Root não reconhecido; preservado sem alterações.')
    backups = job_dir / 'trim-backup'
    backups.mkdir(exist_ok=True)
    for file in [root, workspace / 'remotion' / 'ClipReviewComposition.tsx']:
        target = backups / file.name
        if not target.exists():
            shutil.copy2(file, target)
    directory.mkdir(parents=True, exist_ok=True)
    for i, clip in enumerate(clips, start=len(entries)):
        cid, p = clip['id'], manifest[clip['id']]
        head = p['headroom_start']
        start = frame(clip['source_start_seconds'] - head)
        end = frame(clip['source_end_seconds'] - head)
        total = frame(p['headroom_end'] - head)
        if not 0 <= start < end <= total:
            raise ValueError(f'{cid}: limites fora do proxy')
        component = f'TrimClip{i:03}'
        source = ("import React from 'react';\nimport {Sequence} from 'remotion';\n"
                  "import {TrimPreview} from '../../TrimPreview';\n"
                  f'export const {component}: React.FC = () => <>\n'
                  f'  <TrimPreview clipId={{{json.dumps(cid)}}} videoSrc={{{json.dumps(p["relative_url"])}}} headroomStart={{{head}}} presentation={{{json.dumps(clip.get("presentation", {}))}}} />\n'
                  f'  <Sequence name="{MARKER}" from={{{start}}} trimBefore={{{start}}} durationInFrames={{{end-start}}} layout="none">\n'
                  '    <div style={{position:"absolute",right:12,top:12,color:"white",background:"#156d3a",padding:8}}>DENTRO DO CORTE</div>\n'
                  '  </Sequence>\n</>;\n')
        selection = selection_file(directory, cid)
        if selection.exists() and selection.read_text(encoding='utf-8') != source:
            raise ValueError(f'{cid}: seleção existente sem baseline correspondente.')
        selection.write_text(source, encoding='utf-8')
        entries.append({'id':cid,'version':clip['version'],'headroom_start':head,
                        'headroom_end':p['headroom_end'],'total_frames':total,
                        'baseline_start':start,'baseline_end':end,
                        'original_start':clip['source_start_seconds'],
                        'original_end':clip['source_end_seconds'],'component':component})
    index = ["import React from 'react';", "import {Composition, Folder} from 'remotion';"]
    index += [f"import {{{e['component']}}} from './{e['id']}';" for e in entries]
    index += ['export const TrimReviewCompositions: React.FC = () => <Folder name="AJUSTAR-CORTES-ARRASTE">']
    index += [f'  <Composition id="ajustar-{e["id"]}" component={{{e["component"]}}} fps={{30}} width={{1280}} height={{720}} durationInFrames={{{e["total_frames"]}}} />' for e in entries]
    index += ['</Folder>;', '']
    (directory / 'index.tsx').write_text('\n'.join(index), encoding='utf-8')
    write_json(directory / 'baseline.json', {'job':str(job_dir), 'entries':entries})
    if not registered:
        root.write_text(insertion + original.replace('    </>', '      <TrimReviewCompositions />\n    </>', 1), encoding='utf-8')
    return {'status':'created','count':len(entries),'directory':str(directory)}


def changes(job_dir, workspace=Path('.')):
    job_dir, workspace = Path(job_dir).resolve(), Path(workspace).resolve()
    directory = workspace / 'remotion' / 'trim-edits' / job_dir.name
    baseline = read_json(directory / 'baseline.json')
    if Path(baseline['job']).resolve() != job_dir:
        raise ValueError('Job divergente')
    plan = {c['id']:c for c in read_json(job_dir / 'edit-plan.json')['clips']}
    result = []
    for e in baseline['entries']:
        source = selection_file(directory, e['id']).read_text(encoding='utf-8')
        matches = re.findall(r'<Sequence\b([^>]*)>', source, re.S)
        if len(matches) != 1 or MARKER not in matches[0]:
            raise ValueError(f"{e['id']}: faixa ambígua")
        attrs = matches[0]
        def attr(key, default=None):
            m = re.search(r'\b' + key + r'\s*=\s*\{\s*(\d+)\s*\}', attrs)
            if not m and default is None: raise ValueError(f"{e['id']}: {key} não é número literal")
            return int(m.group(1)) if m else default
        start, duration = attr('from'), attr('durationInFrames')
        trim = attr('trimBefore', 0)
        if start < 0 or duration < 1 or start + duration > e['total_frames'] or trim < 0:
            raise ValueError(f"{e['id']}: faixa fora do proxy")
        if (start, start+duration) != (e['baseline_start'], e['baseline_end']):
            clip = plan[e['id']]
            same_bounds = (clip['source_start_seconds'], clip['source_end_seconds']) == (e['original_start'], e['original_end'])
            if not same_bounds or e['version'] not in (clip['version'], clip.get('editorial_version')):
                raise ValueError(f"{e['id']}: versão do plano mudou; não importar automaticamente")
            result.append({'id':e['id'],'expected_version':clip['version'],
                           'start':e['original_start'] if start == e['baseline_start'] else round(e['headroom_start']+start/FPS, 3),
                           'end':e['original_end'] if start+duration == e['baseline_end'] else round(e['headroom_start']+(start+duration)/FPS, 3)})
    return result


def rebase_applied(job_dir, pending, workspace=Path('.')):
    """Advance baselines only for selections actually imported into the plan."""
    job_dir, workspace = Path(job_dir).resolve(), Path(workspace).resolve()
    directory = workspace / 'remotion' / 'trim-edits' / job_dir.name
    path = directory / 'baseline.json'
    baseline = read_json(path)
    plan = {c['id']: c for c in read_json(job_dir / 'edit-plan.json')['clips']}
    requests = {c['id']: c for c in pending}
    for e in baseline['entries']:
        if e['id'] not in requests:
            continue
        request, clip = requests[e['id']], plan[e['id']]
        if clip['version'] != request['expected_version'] + 1:
            raise ValueError(f"{e['id']}: plano mudou durante atualização da seleção")
        source = selection_file(directory, e['id']).read_text(encoding='utf-8')
        matches = re.findall(r'<Sequence\b([^>]*)>', source, re.S)
        if len(matches) != 1 or MARKER not in matches[0]:
            raise ValueError(f"{e['id']}: seleção mudou durante atualização")
        attrs = matches[0]
        def get(key):
            match = re.search(r'\b' + key + r'\s*=\s*\{\s*(\d+)\s*\}', attrs)
            if not match:
                raise ValueError(f"{e['id']}: limite não é literal")
            return int(match.group(1))
        start = get('from')
        end = start + get('durationInFrames')
        if (abs(e['headroom_start'] + start/FPS - clip['source_start_seconds']) > 1/FPS or
                abs(e['headroom_start'] + end/FPS - clip['source_end_seconds']) > 1/FPS):
            raise ValueError(f"{e['id']}: seleção mudou após importação")
        e.update(version=clip['version'], baseline_start=start, baseline_end=end,
                 original_start=clip['source_start_seconds'], original_end=clip['source_end_seconds'])
    write_json(path, baseline)


def confirm_applied(job_dir, notes):
    """Confirm imported trims and restore presentation fields unaffected by boundaries."""
    job_dir = Path(job_dir).resolve()
    plan_path = job_dir / 'edit-plan.json'
    plan = read_json(plan_path)
    adjustments = work(job_dir, "adjustments")
    receipt = None
    for path in sorted(adjustments.glob('*.json'), key=lambda item: item.stat().st_mtime, reverse=True):
        if path.name.startswith('before-'):
            continue
        candidate = read_json(path)
        if candidate.get('after') == digest(plan):
            receipt = candidate
            break
    if receipt is None:
        raise ValueError('Nenhum lote de trims recém-importado corresponde ao plano atual.')
    previous_path = adjustments / f"before-{receipt['before']}.json"
    previous = read_json(previous_path)
    previous_clips = {clip['id']: clip for clip in previous['clips']}
    changed_ids = [change['id'] for change in receipt.get('changes', []) if 'before' in change]
    if not changed_ids:
        raise ValueError('O recibo correspondente não contém alterações editoriais de borda.')
    confirmed = []
    for clip in plan['clips']:
        if clip['id'] not in changed_ids:
            continue
        old_presentation = previous_clips[clip['id']].get('presentation', {})
        presentation = {key: old_presentation[key] for key in SAFE_PRESENTATION_FIELDS if key in old_presentation}
        old = previous_clips[clip['id']]
        shift = round((old['source_start_seconds'] - clip['source_start_seconds']) * FPS)
        length = max(1, frame(clip['source_end_seconds'] - clip['source_start_seconds']))
        if 'coverFrame' in old_presentation:
            presentation['coverFrame'] = min(length-1, max(0, old_presentation['coverFrame'] + shift))
        if 'editStyle' in old_presentation:
            edit = old_presentation['editStyle']
            cues = []
            for cue in edit['cues']:
                start = max(0, cue['startFrame'] + shift)
                end = min(length, cue['endFrame'] + shift)
                if start < end:
                    mapped = dict(cue, startFrame=start, endFrame=end)
                    if 'cutawayFrame' in cue:
                        source_frame = cue['cutawayFrame'] + start - cue['startFrame']
                        if 0 <= source_frame <= length-(end-start):
                            mapped['cutawayFrame'] = source_frame
                        else:
                            mapped.pop('cutawayFrame')
                    cues.append(mapped)
            if cues:
                presentation['editStyle'] = dict(edit, cues=cues)
        if 'emphasisWords' in old_presentation:
            kept_emphasis = [
                word for word in old_presentation['emphasisWords']
                if clip['source_start_seconds'] - 0.05 <= word['sourceStart'] <= clip['source_end_seconds'] + 0.05
            ]
            if kept_emphasis:
                presentation['emphasisWords'] = kept_emphasis
        if 'openingHook' not in presentation:
            raise ValueError(f"{clip['id']}: apresentação anterior sem openingHook.")
        clip['presentation'] = presentation
        clip['curation_status'] = 'passed'
        clip['human_editorial_approval'] = {
            'version': clip['version'],
            'editorial_sha256': editorial_digest(plan, clip),
            'notes': notes,
        }
        confirmed.append({'id': clip['id'], 'version': clip['version']})
    Gatekeeper().validator.validate(plan)
    write_json(plan_path, plan)
    return {'status': 'confirmed', 'clips': confirmed, 'artifact': str(plan_path)}


def acoustic_suggestions_for_changes(job_dir, pending):
    job_dir = Path(job_dir).resolve()
    plan = read_json(job_dir / 'edit-plan.json')
    source_path = (job_dir / plan['source']['path']).resolve()
    suggestions = []
    for item in pending:
        snap = propose_acoustic_snap(source_path, item['start'], item['end'])
        if snap.get('available') and (snap.get('start_delta_ms') != 0.0 or snap.get('end_delta_ms') != 0.0):
            suggestions.append({
                'id': item['id'],
                'current': [item['start'], item['end']],
                'suggested': [snap['snapped_start'], snap['snapped_end']],
                'start_delta_ms': snap['start_delta_ms'],
                'end_delta_ms': snap['end_delta_ms'],
                'start_unambiguous': snap['start_unambiguous'],
                'end_unambiguous': snap['end_unambiguous'],
                'reason': snap['reason'],
            })
    return suggestions


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['setup','status','apply','confirm'])
    p.add_argument('--job-dir', type=Path, required=True)
    p.add_argument('--notes', default='Limites ajustados e confirmados explicitamente pelo usuário no Remotion Studio.')
    a=p.parse_args()
    if a.action == 'setup':
        with operation_lock(Path('public/.clipforge-production.lock')):
            result=setup(a.job_dir)
    elif a.action == 'confirm':
        with operation_lock(Path('public/.clipforge-production.lock')):
            result=confirm_applied(a.job_dir, a.notes)
    else:
        pending=changes(a.job_dir)
        suggestions=acoustic_suggestions_for_changes(a.job_dir, pending) if pending else []
        if a.action == 'apply' and pending:
            request=a.job_dir/'trim-adjustments.json'
            write_json(request,pending)
            result=apply_adjustments(a.job_dir/'edit-plan.json', a.job_dir/'transcript.json',request, respect_manual_trim=True)
            if suggestions:
                result['acoustic_suggestions']=suggestions
            rebase_applied(a.job_dir, pending)
        else:
            result={'status':'pending','changes':pending}
            if suggestions:
                result['acoustic_suggestions']=suggestions
    print(json.dumps(result,ensure_ascii=False))

if __name__ == '__main__':
    main()
