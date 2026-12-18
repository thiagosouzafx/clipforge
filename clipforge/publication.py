"""Validate and export the text accompanying a batch of reviewed MP4s."""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from .runtime import read_json


CTA = "Assista ao episodio completo no Youtube (link na bio)"
MAX_HOOK_WORDS = 9
PARAGRAPH_WORDS = (23, 32)  # o redator mira em 25 a 30; uma ou duas palavras de diferença não valem refazer


def _single_line(value, label):
    if not isinstance(value, str) or not value.strip() or len(value.splitlines()) != 1:
        raise ValueError(f"{label}: informe uma linha de texto não vazia.")
    return value.strip()


def publication_blocks(items, filenames):
    if not filenames or len(set(filenames)) != len(filenames):
        raise ValueError("Informe os nomes dos MP4s validados, sem duplicatas.")
    if not isinstance(items, list) or len(items) != len(filenames):
        raise ValueError("Informe um bloco para cada MP4 validado.")

    blocks = []
    for item, filename in zip(items, filenames):
        if Path(filename).name != filename or Path(filename).suffix.lower() != ".mp4":
            raise ValueError(f"Nome de MP4 inválido: {filename}")
        if not isinstance(item, dict) or item.get("filename") != filename:
            raise ValueError(f"Bloco ausente ou fora da ordem: {filename}")

        title = _single_line(item.get("title"), f"{filename}: título")
        hook = item.get("hook")
        if hook is not None:
            hook = _single_line(hook, f"{filename}: gancho")
            if len(hook.split()) > MAX_HOOK_WORDS:
                raise ValueError(f"{filename}: o gancho deve ter até {MAX_HOOK_WORDS} palavras.")
        paragraphs = item.get("paragraphs")
        if not isinstance(paragraphs, list) or len(paragraphs) != 2:
            raise ValueError(f"{filename}: informe exatamente dois parágrafos.")
        paragraphs = [_single_line(p, f"{filename}: parágrafo") for p in paragraphs]
        for index, paragraph in enumerate(paragraphs, 1):
            if not PARAGRAPH_WORDS[0] <= len(paragraph.split()) <= PARAGRAPH_WORDS[1]:
                raise ValueError(f"{filename}: o parágrafo {index} deve ter de 25 a 30 palavras "
                                 f"(tem {len(paragraph.split())}{'; o CTA final conta' if index == 2 else ''}).")
        if not paragraphs[1].endswith(CTA):
            raise ValueError(f"{filename}: encerre o segundo parágrafo com a chamada literal.")
        header = [f"Arquivo: {filename}", f"Título: {title}"]
        if hook:
            header.append(f"Gancho: {hook}")
        blocks.append("\n".join(header) + "\n\n" + "\n\n".join(paragraphs))

    return blocks


def write_publication(target, blocks, header=None):
    """header: bloco que abre o arquivo (o tema central do vídeo), antes dos textos de cada corte."""
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write("\n\n---\n\n".join(([header] if header else []) + list(blocks)) + "\n")
            output.close()
            temporary.replace(target)
        finally:
            output.close()
            temporary.unlink(missing_ok=True)
    return target


def export_publication(items, render_dir: Path, filenames: list[str], header=None) -> Path:
    blocks = publication_blocks(items, filenames)
    for filename in filenames:
        if not (render_dir / filename).is_file():
            raise ValueError(f"MP4 ausente: {filename}")
    return write_publication(render_dir / "textos-para-postagem.txt", blocks, header)


def plan_publication(clips, draft=False):
    items = []
    for clip in clips:
        hook = clip.get("presentation", {}).get("openingHook", {})
        lines = hook.get("lines", [])
        if hook.get("accentLine", 0) >= len(lines) and lines:
            raise ValueError(f"{clip['id']}: linha de destaque ausente.")
        path = clip.get("render_path")
        if not draft and (clip.get("render_status") != "passed" or clip.get("human_decision") != "approved"
                          or not path or not Path(path).is_file()):
            raise ValueError(f"{clip['id']}: MP4 aprovado e validado ausente.")
        filename = f"{clip['id']}.mp4" if draft else Path(path).name
        items.append({"filename": filename, "title": clip["title"], "hook": " ".join(lines) or None,
                      "paragraphs": clip.get("social_copy")})
    return publication_blocks(items, [item["filename"] for item in items])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--draft", action="store_true")
    parser.add_argument("--render-dir", type=Path)
    parser.add_argument("--clip", action="append", help="Nome do MP4 aprovado no QC, na ordem de entrega")
    args = parser.parse_args()
    try:
        if args.plan:
            plan = read_json(args.plan)
            clips = [c for c in plan["clips"] if c.get("curation_status") == "passed"
                     and c.get("human_decision") != "rejected"
                     and (args.draft or c.get("render_status") == "passed")]
            blocks = plan_publication(clips, draft=args.draft)
            from .jobpaths import delivery, work
            directory = args.render_dir or (work(args.plan.parent, "render") if args.draft else delivery(args.plan.parent))
            directory.mkdir(parents=True, exist_ok=True)
            filename = "textos-para-postagem-previa.txt" if args.draft else "textos-para-postagem.txt"
            from .tema_central import block
            print(write_publication(directory / filename, blocks, block(args.plan.parent)))
        else:
            if not args.input or not args.render_dir or not args.clip:
                parser.error("Use --plan ou informe o JSON, --render-dir e --clip.")
            items = json.loads(args.input.read_text(encoding="utf-8-sig"))
            print(export_publication(items, args.render_dir, args.clip))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
