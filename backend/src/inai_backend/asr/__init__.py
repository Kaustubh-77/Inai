"""ASR adapters. Only the fake provider exists; no real provider is selected (T0.2)."""

from inai_backend.asr.base import AsrProvider
from inai_backend.asr.fake import FakeAsrProvider


def create_provider(name: str) -> AsrProvider:
    if name == "fake":
        return FakeAsrProvider()
    raise ValueError(
        f"ASR provider {name!r} is not available. Only 'fake' exists until a provider is "
        "validated and approved (T0.2, T5.1)."
    )
