"""Paths for Edvid's copy of earshot (no models, so no model ids, revisions or thread limits).

EDVID_SOM_HOME           cache root (timeline results, and decoded audio when enabled). Default:
                         ~/.cache/edvid/som
EDVID_SOM_CACHE_DECODED  1 = keep every decoded file as float32 .npy under <home>/decoded. Off by default:
                         earshot's own cache grew to gigabytes on a dev machine, and an edit decodes each file
                         only a few times, which ffmpeg does in well under a second.
"""
import os


def _default_home():
    if os.environ.get('EDVID_SOM_HOME'):
        return os.path.abspath(os.environ['EDVID_SOM_HOME'])
    return os.path.join(os.path.expanduser('~'), '.cache', 'edvid', 'som')


HOME = _default_home()
EMB_CACHE = os.path.join(HOME, 'emb')
DEC_CACHE = os.path.join(HOME, 'decoded')
CACHE_DECODED = os.environ.get('EDVID_SOM_CACHE_DECODED', '').strip().lower() in ('1', 'true', 'yes', 'on')


def ensure_dirs():
    for d in (HOME, EMB_CACHE, DEC_CACHE):
        os.makedirs(d, exist_ok=True)
