"""What the chunked speech-to-text path did with a room's audio over the last few minutes.

A booth that transcribes slower than real time drops its oldest waiting chunk
(``TranscriptionProvider.run_stream``). That speech gets no caption, translation or voice, and until
now the only trace was a WARNING in the log. This keeps count per room so Mission Control can say so.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

from portal.translations.metrics import percentile

WINDOW_SECONDS = 300.0
MAX_CHUNKS = 100_000

IDLE = "idle"
HEALTHY = "healthy"
LAGGING = "lagging"


@dataclass(frozen=True, slots=True)
class Chunk:
    at: float
    room_id: int
    #: Seconds of audio in the chunk.
    seconds: float
    #: Seconds the provider took, or None for a chunk that was dropped before it got there.
    latency: float | None


@dataclass(frozen=True)
class RoomHealth:
    state: str
    transcribed_seconds: float
    dropped_seconds: float
    latency_p50: float | None
    latency_p95: float | None


class TranscriptionMetrics:
    def __init__(
        self,
        *,
        window: float = WINDOW_SECONDS,
        max_chunks: int = MAX_CHUNKS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.window = window
        self.max_chunks = max_chunks
        self._clock = clock
        self._chunks: deque[Chunk] = deque()
        self._trimmed_at: float | None = None

    def transcribed(self, room_id: int, seconds: float, latency: float) -> None:
        self._add(Chunk(self._clock(), room_id, seconds, latency))

    def dropped(self, room_id: int, seconds: float) -> None:
        self._add(Chunk(self._clock(), room_id, seconds, None))

    def _add(self, chunk: Chunk) -> None:
        self._forget_old()
        if len(self._chunks) >= self.max_chunks:
            self._trimmed_at = self._chunks.popleft().at
        self._chunks.append(chunk)

    @property
    def complete(self) -> bool:
        return self._trimmed_at is None or self._trimmed_at < self._clock() - self.window

    def _forget_old(self) -> None:
        cutoff = self._clock() - self.window
        while self._chunks and self._chunks[0].at < cutoff:
            self._chunks.popleft()

    def room(self, room_id: int) -> RoomHealth:
        self._forget_old()
        chunks = [chunk for chunk in self._chunks if chunk.room_id == room_id]
        latencies = [chunk.latency for chunk in chunks if chunk.latency is not None]
        transcribed = sum(chunk.seconds for chunk in chunks if chunk.latency is not None)
        dropped = sum(chunk.seconds for chunk in chunks if chunk.latency is None)
        if not chunks:
            state = IDLE
        elif dropped:
            state = LAGGING
        else:
            state = HEALTHY
        return RoomHealth(state, transcribed, dropped, percentile(latencies, 0.5), percentile(latencies, 0.95))

    def clear(self) -> None:
        self._chunks.clear()
        self._trimmed_at = None


transcription_metrics = TranscriptionMetrics()
