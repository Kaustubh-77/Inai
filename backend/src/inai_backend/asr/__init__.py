"""ASR adapters. ``fake`` is the default for development and tests. ``sarvam`` is an approved
candidate implemented against its documented API, but it is not selected: it refuses to start
unless its written data-handling terms (audio retention, logging, model training, processing
location) have been verified and recorded (T0.2), and no language is offered until the catalog
marks it verified with evidence. ``sherpa`` is a local open-source recogniser (optional extra):
no audio leaves the server.
"""

import os
from collections.abc import Mapping

from inai_backend.asr.base import AsrProvider
from inai_backend.asr.fake import FakeAsrProvider


class ProviderNotAllowed(RuntimeError):
    """The requested real provider may not receive audio yet."""


def create_provider(name: str, env: Mapping[str, str] | None = None) -> AsrProvider:
    e = os.environ if env is None else env
    if name == "fake":
        return FakeAsrProvider()
    if name == "sarvam":
        # Interlock: real audio may reach Sarvam only after its written terms are verified.
        if e.get("INAI_SARVAM_DATA_TERMS_VERIFIED", "").strip().lower() != "true":
            raise ProviderNotAllowed(
                "Sarvam is not cleared for audio: its written terms on audio retention, logging,"
                " model training and processing location are not verified (T0.2)."
            )
        key = e.get("INAI_SARVAM_API_KEY", "").strip()
        if not key:
            raise ProviderNotAllowed("INAI_SARVAM_API_KEY must be set (server-side secret)")
        from inai_backend.asr.sarvam import SarvamAsrProvider, SarvamConfig

        return SarvamAsrProvider(SarvamConfig(api_key=key))
    if name == "sherpa":
        # Local open-source recogniser: audio stays in this process and no key is involved.
        # It refuses to start unless the model files match their published checksums.
        model_dir = e.get("INAI_SHERPA_MODEL_DIR", "").strip()
        if not model_dir:
            raise ProviderNotAllowed(
                "INAI_SHERPA_MODEL_DIR must point to the verified sherpa-onnx model directory"
            )
        from inai_backend.asr.sherpa import create_sherpa_provider

        return create_sherpa_provider({"INAI_SHERPA_MODEL_DIR": model_dir})
    raise ValueError(f"ASR provider {name!r} is not available")
