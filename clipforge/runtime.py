"""Persistent-operation primitives shared by the command-line tools."""

from contextlib import contextmanager
import hashlib
import json
import os
import socket
import sys
import time
from pathlib import Path
from tempfile import NamedTemporaryFile


def read_json(path):
    # No Windows, outro processo (painel, antivírus) pode segurar o arquivo por um instante: tenta de novo.
    p = Path(path)
    for attempt in range(20):
        try:
            return json.loads(p.read_text(encoding="utf-8-sig"))
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.03 * min(attempt + 1, 10))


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


def pid_alive(pid):
    """O processo ainda existe? (Windows e macOS/Linux, sem dependência nova.)"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5  # acesso negado = existe, de outro usuário
        try:
            code = wintypes.DWORD()
            ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
            return not ok or code.value == 259  # STILL_ACTIVE
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def stale_lock(path):
    """Motivo para apagar a trava, ou None se ela ainda vale. Só limpa trava desta máquina: numa pasta de rede
    compartilhada, o PID de outro computador não diz nada aqui."""
    try:
        info = json.loads(Path(path).read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError):
        info = None
    if not isinstance(info, dict) or "pid" not in info:
        # Vazia ou ilegível: o processo morreu entre criar e escrever. Espera um pouco antes de decidir.
        try:
            age = time.time() - Path(path).stat().st_mtime
        except OSError:
            return None
        return "trava vazia" if age > 60 else None
    if info.get("host") not in (None, socket.gethostname()):
        return None
    if pid_alive(info["pid"]):
        return None
    return f"o processo {info['pid']} que a criou não existe mais"


@contextmanager
def operation_lock(path):
    """Trava de operação. Se o processo que a criou morreu (render cancelado, PC desligado), ela é apagada sozinha."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(2):
        try:
            handle = path.open("x", encoding="utf-8")
            break
        except FileExistsError as error:
            why = stale_lock(path) if attempt == 0 else None
            if not why:
                raise ValueError(f"Operação bloqueada por {path}. Confira o processo registrado antes de remover o lock.") from error
            print(f"[trava] {path.name} apagada: {why}.", file=sys.stderr)
            path.unlink(missing_ok=True)
    try:
        with handle:
            json.dump({"pid": os.getpid(), "host": socket.gethostname(),
                       "since": time.strftime("%Y-%m-%dT%H:%M:%S")}, handle)
        yield
    finally:
        path.unlink(missing_ok=True)
