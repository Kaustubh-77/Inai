"""Timestamp mapping (design.md section 9).

Per provider session the server records which capture interval each chunk covered in provider
audio time. Provider offsets are mapped piecewise back to ``capture_offset_ms`` (so pauses and VAD
gating stay correct) and then to UTC through the stream anchor, corrected for client clock skew.
"""

import datetime as dt
from dataclasses import dataclass, field
from enum import StrEnum


class TimestampSource(StrEnum):
    PROVIDER_OFFSETS = "provider_offsets"
    CHUNK_BRACKETED = "chunk_bracketed"
    SERVER_RECEIVED = "server_received"


@dataclass(frozen=True)
class Anchor:
    """Stream anchor: UTC time of capture offset 0, after skew correction."""

    utc: dt.datetime
    clock_skew_ms: int

    @classmethod
    def from_client(
        cls, anchor_utc_ms: int, server_now: dt.datetime, threshold_ms: int
    ) -> "Anchor":
        client = dt.datetime.fromtimestamp(anchor_utc_ms / 1000, dt.UTC)
        skew_ms = round((server_now - client).total_seconds() * 1000)
        # Within the threshold the device clock is trusted (network latency dominates the
        # difference). Beyond it, the device clock is wrong and the server time is used.
        corrected = client if abs(skew_ms) <= threshold_ms else server_now
        return cls(utc=corrected, clock_skew_ms=skew_ms)

    def at(self, capture_offset_ms: int) -> dt.datetime:
        return self.utc + dt.timedelta(milliseconds=capture_offset_ms)


@dataclass(frozen=True)
class _Span:
    provider_start_ms: int
    capture_offset_ms: int
    duration_ms: int
    seq: int


@dataclass
class ChunkIndex:
    """Provider-time to capture-offset mapping for one provider session."""

    _spans: list[_Span] = field(default_factory=list)
    _provider_ms: int = 0
    _bracket_start: int = 0  # index of the first chunk not yet covered by a final

    def add(self, seq: int, capture_offset_ms: int, duration_ms: int) -> None:
        self._spans.append(_Span(self._provider_ms, capture_offset_ms, duration_ms, seq))
        self._provider_ms += duration_ms

    def capture_offset(self, provider_ms: int) -> int | None:
        for span in self._spans:
            if span.provider_start_ms <= provider_ms <= span.provider_start_ms + span.duration_ms:
                return span.capture_offset_ms + (provider_ms - span.provider_start_ms)
        return None

    def bracket(self) -> tuple[int, int, int] | None:
        """(start offset, end offset, last seq) of chunks since the previous final (consumed)."""
        pending = self._spans[self._bracket_start :]
        if not pending:
            return None
        self._bracket_start = len(self._spans)
        first, last = pending[0], pending[-1]
        return first.capture_offset_ms, last.capture_offset_ms + last.duration_ms, last.seq

    def last_seq(self) -> int | None:
        return self._spans[-1].seq if self._spans else None


@dataclass(frozen=True)
class MessageTiming:
    started_at: dt.datetime
    ended_at: dt.datetime
    source: TimestampSource
    sequence_number: int | None


def map_final(
    index: ChunkIndex,
    anchor: Anchor,
    start_ms: int | None,
    end_ms: int | None,
    received_at: dt.datetime,
) -> MessageTiming:
    bracket = index.bracket()
    last_seq = bracket[2] if bracket else index.last_seq()
    if start_ms is not None and end_ms is not None:
        start = index.capture_offset(start_ms)
        end = index.capture_offset(end_ms)
        if start is not None and end is not None and end >= start:
            return MessageTiming(
                anchor.at(start), anchor.at(end), TimestampSource.PROVIDER_OFFSETS, last_seq
            )
    if bracket is not None:
        return MessageTiming(
            anchor.at(bracket[0]), anchor.at(bracket[1]), TimestampSource.CHUNK_BRACKETED, last_seq
        )
    return MessageTiming(received_at, received_at, TimestampSource.SERVER_RECEIVED, last_seq)
