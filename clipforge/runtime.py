"""Persistent-operation primitives shared by the command-line tools."""

from contextlib import contextmanager
import hashlib
import json
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def file_identity(path):
    path = Path(path).resolve()
    stat = path.stat()
    return {"path": str(path), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def file_sha256(path):
    result = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(value, output, ensure_ascii=False, indent=2)
            output.write("\n")
            output.close()
            # Windows: o painel/antivírus pode estar com o destino aberto por instantes (WinError 5/32).
            for attempt in range(40):
                try:
                    temporary.replace(path)
                    break
                except PermissionError:
                    if attempt == 39:
                        raise
                    time.sleep(0.05 * min(attempt + 1, 10))
        finally:
            output.close()
            temporary.unlink(missing_ok=True)


@contextmanager
def operation_lock(path):
    """A killed process leaves a visible lock which must be investigated."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = path.open("x", encoding="utf-8")
    except FileExistsError as error:
        raise ValueError(f"Operação bloqueada por {path}. Confira o processo registrado antes de remover o lock.") from error
    try:
        with handle:
            json.dump({"pid": os.getpid()}, handle)
        yield
    finally:
        path.unlink(missing_ok=True)
