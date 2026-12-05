"""ClipForge: curadoria editorial e pipeline controlada de cortes em vídeo.

Importação preguiçosa: `python -m clipforge.<módulo>` não carrega PyAV, Whisper
nem ONNX quando o módulo não precisa deles.
"""

from importlib import import_module

__version__ = "2.1.0"

_EXPORTS = {
    "AudioExtractor": "audio", "AudioTimelineMapping": "audio", "AudioExtractionError": "audio",
    "Gatekeeper": "gatekeeper", "GatekeeperResult": "gatekeeper", "calculate_approval_snapshot": "gatekeeper",
    "MediaInspector": "inspector", "MediaInspection": "inspector", "MediaInspectionError": "inspector",
    "IngestionJobRunner": "job", "JobArtifacts": "job", "JobError": "job", "JobExistsError": "job",
    "TranscriptionResult": "transcriber", "WhisperConfig": "transcriber", "WhisperTranscriber": "transcriber",
    "TranscriptionError": "transcriber", "build_hierarchical_overview": "transcriber",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name):
    module = _EXPORTS.get(name)
    if module is None:
        raise AttributeError(f"module 'clipforge' has no attribute {name!r}")
    value = getattr(import_module(f"clipforge.{module}"), name)
    globals()[name] = value
    return value
