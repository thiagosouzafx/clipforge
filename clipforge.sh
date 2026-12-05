#!/bin/sh
# Launcher do ClipForge (Mac/Linux): usa o Python da .venv, de qualquer pasta.
DIR="$(cd "$(dirname "$0")" && pwd)"
export CLIPFORGE_HOME="$DIR"
export PYTHONPATH="$DIR${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONIOENCODING=utf-8
exec "$DIR/.venv/bin/python" -m clipforge.cli "$@"
