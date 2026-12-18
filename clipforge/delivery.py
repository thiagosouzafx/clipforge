"""Organize approved renders into a client-facing folder with publication copy."""

import argparse
import json
import os
import re
import shutil
from pathlib import Path

from .publication import export_publication, publication_blocks, write_publication
from .runtime import file_sha256, read_json


INVALID_FILENAME = re.compile(r'[<>:"/\\|?*]')


def delivery_filename(clip):
    number = clip['id'].removeprefix('clip-')
    # Só o número do corte (03), não o slug técnico inteiro: "03 - O machado emprestado….mp4".
    m = re.match(r'(\d+)', number)
    number = m.group(1) if m else number
    title = INVALID_FILENAME.sub('', clip['title'])
    title = re.sub(r'\s+', ' ', title).strip(' .')
    if not title:
        raise ValueError(f"{clip['id']}: título não produz um nome de arquivo válido.")
    return f"{number} - {title}.mp4"


def link_or_copy(source, target):
    if target.exists():
        if file_sha256(source) == file_sha256(target):
            return 'existing'
        target.unlink()  # versão antiga (já arquivada); se estiver aberta num player, o OSError sobe com o nome
    try:
        os.link(source, target)
        return 'hardlink'
    except OSError:
        shutil.copy2(source, target)
        return 'copy'


def publication_item(clip, filename):
    hook = clip.get('presentation', {}).get('openingHook', {})
    return {
        'filename': filename,
        'title': clip['title'],
        'hook': ' '.join(hook.get('lines', [])) or None,
        'paragraphs': clip.get('social_copy'),
    }


def make_cover(video, cover, frame, fps=30):
    """Capa que faltou: o quadro do corte (sem o hook diagramado) tirado do próprio MP4. True se deu certo."""
    import subprocess
    temporary = Path(cover).with_suffix('.part.png')
    try:
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', f'{max(0, int(frame)) / fps:.3f}', '-i', str(video),
                        '-frames:v', '1', '-update', '1', str(temporary)], check=True, capture_output=True, timeout=120)
        temporary.replace(cover)
        return True
    except (OSError, subprocess.SubprocessError):
        temporary.unlink(missing_ok=True)
        return False


def organize_delivery(plan_path, output_dir, clip_ids=None, exclude_ids=None, include_all_texts=False, manifest_dir=None):
    plan_path = Path(plan_path).resolve()
    output_dir = Path(output_dir).resolve()
    plan = read_json(plan_path)
    include = set(clip_ids or [])
    exclude = set(exclude_ids or [])
    clips = [clip for clip in plan['clips']
             if clip.get('render_status') == 'passed'
             and clip.get('human_decision') == 'approved'
             and (not include or clip['id'] in include)
             and clip['id'] not in exclude]
    clips.sort(key=lambda clip: tuple(int(part) if i % 2 else part.casefold() for i, part in enumerate(re.split(r'(\d+)', clip['id']))))
    if not clips:
        raise ValueError('Nenhum render aprovado disponível para a entrega.')
    output_dir.mkdir(parents=True, exist_ok=True)
    filenames = []
    publication_items = []
    records = []
    warnings = []
    for clip in clips:
        source = Path(clip.get('render_path', '')).resolve()
        if not source.is_file():
            raise ValueError(f"{clip['id']}: render aprovado ausente.")
        filename = delivery_filename(clip)
        target = output_dir / filename
        cover = source.with_suffix('.png')
        expects_cover = 'coverFrame' in clip.get('presentation', {})
        if expects_cover and not cover.is_file():
            if make_cover(source, cover, clip['presentation'].get('coverFrame') or 45):
                warnings.append(f"{clip['id']}: a capa faltava; usei o quadro escolhido do vídeo, sem o hook na capa.")
            else:
                warnings.append(f"{clip['id']}: a capa faltava e não consegui gerar; o vídeo foi entregue sem capa.")
        method = link_or_copy(source, target)
        if cover.is_file():
            link_or_copy(cover, target.with_suffix('.png'))
        filenames.append(filename)
        publication_items.append(publication_item(clip, filename))
        records.append({'id': clip['id'], 'version': clip['version'], 'filename': filename,
                        'source': str(source), 'method': method,
                        **({'cover': target.with_suffix('.png').name} if cover.is_file() else {})})
    from .tema_central import block
    header = block(plan_path.parent)
    publication = (export_publication(publication_items, output_dir, filenames, header) if header
                   else export_publication(publication_items, output_dir, filenames))
    all_publication = None
    if include_all_texts:
        all_clips = [clip for clip in plan['clips']
                     if clip.get('curation_status') == 'passed'
                     and clip.get('human_decision') == 'approved']
        all_clips.sort(key=lambda clip: tuple(int(part) if i % 2 else part.casefold() for i, part in enumerate(re.split(r'(\d+)', clip['id']))))
        all_filenames = [delivery_filename(clip) for clip in all_clips]
        blocks = publication_blocks(
            [publication_item(clip, filename) for clip, filename in zip(all_clips, all_filenames)],
            all_filenames,
        )
        all_publication = write_publication(output_dir / 'textos-para-postagem-todos.txt', blocks, header)
    # O manifesto é técnico: fica fora da pasta de entrega quando o chamador indica onde (layout _trabalho/).
    manifest = (Path(manifest_dir) if manifest_dir else output_dir) / 'manifesto-entrega.json'
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({'count': len(records), 'clips': records}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return {'status': 'created', 'count': len(records), 'directory': str(output_dir),
            'publication': str(publication),
            'all_publication': str(all_publication) if all_publication else None,
            'manifest': str(manifest), 'clips': records, **({'warnings': warnings} if warnings else {})}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    parser.add_argument('--clip', action='append')
    parser.add_argument('--exclude', action='append')
    parser.add_argument('--all-texts', action='store_true', help='Gera também os textos de todos os cortes aprovados, mesmo sem MP4 concluído.')
    args = parser.parse_args()
    try:
        result = organize_delivery(args.plan, args.output_dir, args.clip, args.exclude, args.all_texts)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as error:
        print(json.dumps({'status': 'failed', 'error': str(error)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
