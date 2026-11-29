"""Pure unit tests: timestamp mapping, gap canonicalisation, search normalisation, catalog."""

import datetime as dt
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from inai_backend.config import DEFAULT_CATALOG_PATH
from inai_backend.languages.catalog import LanguageCatalog, LanguageEntry, LanguageStatus
from inai_backend.streaming.gaps import GapInputs, canonical, merged_reason, overlaps
from inai_backend.streaming.protocol import (
    CloseCode,
    ProtocolError,
    encode_chunk_frame,
    parse_chunk_frame,
    parse_client_text,
)
from inai_backend.streaming.timeline import Anchor, ChunkIndex, TimestampSource, map_final
from inai_backend.text_normalization import SEARCH_NORM_VERSION, normalize_search_text

T0 = dt.datetime(2026, 11, 26, 10, 0, tzinfo=dt.UTC)


def at(ms: int) -> dt.datetime:
    return T0 + dt.timedelta(milliseconds=ms)


# --- timestamps -----------------------------------------------------------------------------


def test_anchor_trusts_client_within_threshold_and_corrects_beyond() -> None:
    near = Anchor.from_client(int(T0.timestamp() * 1000) - 1000, T0, 5000)
    assert near.utc == T0 - dt.timedelta(seconds=1)
    assert near.clock_skew_ms == 1000
    far = Anchor.from_client(int(T0.timestamp() * 1000) - 60_000, T0, 5000)
    assert far.utc == T0
    assert far.clock_skew_ms == 60_000


def test_provider_offsets_map_through_vad_gated_capture_offsets() -> None:
    index = ChunkIndex()
    # Two chunks with a 10 s capture hole between them (VAD gating or pause).
    index.add(1, 0, 200)
    index.add(2, 10_000, 200)
    timing = map_final(index, Anchor(T0, 0), 100, 300, at(99_999))
    assert timing.source is TimestampSource.PROVIDER_OFFSETS
    assert timing.started_at == at(100)
    assert timing.ended_at == at(10_100)
    assert timing.sequence_number == 2


def test_missing_offsets_fall_back_to_chunk_bracket_then_server_time() -> None:
    index = ChunkIndex()
    index.add(1, 400, 200)
    bracketed = map_final(index, Anchor(T0, 0), None, None, at(5000))
    assert bracketed.source is TimestampSource.CHUNK_BRACKETED
    assert (bracketed.started_at, bracketed.ended_at) == (at(400), at(600))
    received = map_final(index, Anchor(T0, 0), None, None, at(5000))
    assert received.source is TimestampSource.SERVER_RECEIVED
    assert received.started_at == at(5000)


# --- capture gaps ---------------------------------------------------------------------------


def test_canonical_gap_prefers_inner_bounds_and_marks_estimates() -> None:
    gap = canonical(GapInputs(at(1000), at(5000), at(1500), at(6000)))
    assert (gap.started_at, gap.start_estimated) == (at(1500), True)
    assert (gap.ended_at, gap.end_estimated) == (at(5000), False)
    assert not gap.conflict


def test_canonical_gap_with_inconsistent_inputs_never_invents_an_end() -> None:
    gap = canonical(GapInputs(at(5000), at(2000), None, None))
    assert gap.conflict
    assert gap.ended_at is None


def test_canonical_gap_requires_a_start() -> None:
    with pytest.raises(ValueError):
        canonical(GapInputs(None, at(1), None, None))


def test_overlap_is_strict_and_supports_open_ends() -> None:
    assert overlaps(at(0), at(10), at(5), None)
    assert not overlaps(at(0), at(10), at(10), at(20))
    assert overlaps(at(0), None, at(1_000_000), at(1_000_001))


def test_reason_merge_only_refines_generic_server_reasons() -> None:
    assert merged_reason("network_loss", True, "os_interruption", False) == "os_interruption"
    assert merged_reason("os_interruption", False, "unknown", True) == "os_interruption"
    assert merged_reason("permission_revoked", False, "os_interruption", False) is None
    assert merged_reason("provider_error", True, "os_interruption", False) is None


# --- search normalisation (provisional vectors until the T1.1 spike) -------------------------


VECTORS_PATH = (
    Path(__file__).resolve().parents[2] / "shared" / "test-vectors" / "search-normalization.v1.json"
)
_VECTORS = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))


def test_shared_vectors_match_norm_version() -> None:
    assert _VECTORS["norm_version"] == SEARCH_NORM_VERSION


@pytest.mark.parametrize(
    ("raw", "expected"), [(v["input"], v["expected"]) for v in _VECTORS["vectors"]]
)
def test_search_normalisation(raw: str, expected: str) -> None:
    result = normalize_search_text(raw)
    assert result == expected
    assert normalize_search_text(result) == result  # idempotent


# --- language catalog -----------------------------------------------------------------------


def _entry(status: LanguageStatus, evidence: str, provider: str = "fake") -> LanguageEntry:
    return LanguageEntry(
        app_code="ta",
        display_name_native="\u0ba4\u0bae\u0bbf\u0bb4\u0bcd",
        display_name_en="Tamil",
        provider_id=provider,
        provider_locale="fake-ta",
        status=status,
        evidence_ref=evidence,
        verified_at=dt.date(2026, 11, 26) if evidence else None,
    )


def test_verified_entry_requires_evidence() -> None:
    with pytest.raises(ValidationError):
        _entry(LanguageStatus.VERIFIED_STREAMING, "")


def test_catalog_offers_only_verified_entries_for_the_active_provider() -> None:
    unverified = _entry(LanguageStatus.UNVERIFIED, "")
    other_provider = _entry(LanguageStatus.VERIFIED_STREAMING, "doc", provider="other")
    assert LanguageCatalog([unverified], "fake", None).verified() == []
    assert LanguageCatalog([other_provider], "fake", None).find_verified("ta") is None


def test_shipped_catalog_offers_no_language_yet() -> None:
    # No provider or language has passed the validation gate (T0.2).
    for provider in ("fake", "sarvam"):
        assert LanguageCatalog.load(DEFAULT_CATALOG_PATH, provider, None).verified() == []


# --- protocol -------------------------------------------------------------------------------


def test_chunk_frame_round_trip_and_size_limit() -> None:
    header = {
        "schema_version": 1,
        "type": "audio.chunk",
        "stream_id": "6f1f3c9e-4f7e-4a86-9e43-1d8c1a0b9a11",
        "seq": 1,
        "capture_offset_ms": 0,
        "duration_ms": 200,
        "vad_speech": True,
    }
    frame = encode_chunk_frame(header, b"\x01" * 10)
    parsed, payload = parse_chunk_frame(frame, 10)
    assert parsed.seq == 1
    assert payload == b"\x01" * 10
    with pytest.raises(ProtocolError):
        parse_chunk_frame(frame, 9)


def test_unsupported_schema_and_invalid_messages_never_echo_values() -> None:
    with pytest.raises(ProtocolError) as schema:
        parse_client_text('{"schema_version": 99, "type": "stream.auth"}')
    assert schema.value.code is CloseCode.SCHEMA_UNSUPPORTED
    with pytest.raises(ProtocolError) as invalid:
        parse_client_text(
            '{"schema_version": 1, "type": "stream.auth", "token": "secret-token",'
            ' "event_id": "not-a-uuid", "sent_at": "2026-11-26T10:00:00Z"}'
        )
    assert "secret-token" not in invalid.value.detail
