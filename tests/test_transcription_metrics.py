"""Audio the chunked speech-to-text path drops is counted per room and shown in Mission Control."""

from __future__ import annotations

import asyncio

import pytest
from httpx import ASGITransport, AsyncClient

from fastapi_app import app
from portal.auth import create_user_token
from portal.database import configure, create_event, create_room, dispose, get_session, init_db
from portal.models import User
from portal.routers import admin as admin_router
from portal.transcription.metrics import HEALTHY, IDLE, LAGGING, TranscriptionMetrics
from portal.transcription.providers import base as provider_base
from portal.transcription.providers.base import ProviderConfig, TranscriptionProvider

THREE_SECONDS = 16000 * 2 * 3


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_room_that_sent_no_audio_is_idle():
    health = TranscriptionMetrics().room(1)
    assert (health.state, health.transcribed_seconds, health.dropped_seconds) == (IDLE, 0, 0)
    assert health.latency_p50 is None


def test_a_room_whose_chunks_are_all_transcribed_is_healthy():
    metrics = TranscriptionMetrics()
    for latency in (1.0, 1.2, 2.9):
        metrics.transcribed(1, 3.0, latency)
    health = metrics.room(1)
    assert (health.state, health.transcribed_seconds, health.dropped_seconds) == (HEALTHY, 9.0, 0)
    assert (health.latency_p50, health.latency_p95) == (1.2, 2.9)


def test_one_dropped_chunk_makes_only_that_room_lagging():
    metrics = TranscriptionMetrics()
    metrics.transcribed(1, 3.0, 4.1)
    metrics.dropped(1, 3.0)
    metrics.transcribed(2, 3.0, 1.0)
    assert metrics.room(1).state == LAGGING
    assert metrics.room(1).dropped_seconds == 3.0
    assert metrics.room(2).state == HEALTHY


def test_chunks_older_than_the_window_are_forgotten():
    clock = Clock()
    metrics = TranscriptionMetrics(window=300, clock=clock)
    metrics.dropped(1, 3.0)
    clock.now += 200
    metrics.transcribed(1, 3.0, 1.0)
    assert metrics.room(1).state == LAGGING
    clock.now += 101
    assert metrics.room(1).state == HEALTHY
    clock.now += 200
    assert metrics.room(1).state == IDLE


def test_a_full_log_says_its_counts_are_not_complete():
    clock = Clock()
    metrics = TranscriptionMetrics(window=300, max_chunks=2, clock=clock)
    for _ in range(3):
        metrics.transcribed(1, 3.0, 1.0)
    assert metrics.complete is False
    assert metrics.room(1).transcribed_seconds == 6.0
    clock.now += 301
    assert metrics.complete is True


# ── The shared chunk loop ──


class BufferedProcess:
    """ffmpeg that has already written all its audio: the reader runs ahead of the provider."""

    def __init__(self, data: bytes) -> None:
        self.stdout = asyncio.StreamReader()
        self.stdout.feed_data(data)
        self.stdout.feed_eof()
        self.returncode = None


class Provider(TranscriptionProvider):
    async def process_chunk(self, chunk, language_code, model_variant, config, booth_state=None):
        return "words."


@pytest.fixture
def metrics(monkeypatch):
    fresh = TranscriptionMetrics()
    monkeypatch.setattr(provider_base, "transcription_metrics", fresh)
    return fresh


async def run(process, room_id, messages=None):
    async def broadcast(booth_id, message):
        if messages is not None and isinstance(message, str):
            messages.append(message)

    await Provider().run_stream(process, "en", "m", ProviderConfig(None), broadcast, "b", room_id)


@pytest.mark.anyio
async def test_chunks_dropped_from_a_full_queue_are_counted_for_the_room(metrics):
    # Five chunks arrive before the provider takes one: two may wait, so the three oldest are dropped.
    await run(BufferedProcess(b"\0" * (THREE_SECONDS * 5 + 32000)), room_id=7)

    health = metrics.room(7)
    assert health.state == LAGGING
    assert health.dropped_seconds == 9.0
    assert health.transcribed_seconds == 7.0
    assert health.latency_p50 is not None


@pytest.mark.anyio
async def test_a_stream_that_keeps_up_drops_nothing(metrics):
    await run(BufferedProcess(b"\0" * (THREE_SECONDS * 2 + 32000)), room_id=7)

    health = metrics.room(7)
    assert (health.state, health.dropped_seconds, health.transcribed_seconds) == (HEALTHY, 0, 7.0)


@pytest.mark.anyio
async def test_audio_cleared_by_overload_protection_is_counted_too(monkeypatch, metrics):
    real_sleep = asyncio.sleep

    async def no_ten_second_pause(delay, *args):
        await real_sleep(0 if delay == 10 else delay, *args)

    monkeypatch.setattr(provider_base.asyncio, "sleep", no_ten_second_pause)
    messages: list[str] = []
    # Six chunks arrive at once: four are dropped, so the pause starts and clears the two that waited.
    await run(BufferedProcess(b"\0" * (THREE_SECONDS * 6 + 32000)), room_id=7, messages=messages)

    assert messages == ["[Server overloaded - transcription temporarily paused]"]
    health = metrics.room(7)
    assert health.dropped_seconds == 18.0
    assert health.transcribed_seconds == 1.0


@pytest.mark.anyio
async def test_a_stream_without_a_room_is_not_counted(metrics):
    await run(BufferedProcess(b"\0" * (THREE_SECONDS * 5)), room_id=None)

    assert metrics.room(7).state == IDLE


# ── Mission Control ──


@pytest.fixture
async def world():
    configure("sqlite+aiosqlite://")
    await init_db()
    async with get_session() as s:
        admin = User(email="stt-admin@example.com", display_name="Admin", is_admin=True, email_verified=True)
        outsider = User(email="stt-outsider@example.com", display_name="Outsider", email_verified=True)
        s.add_all([admin, outsider])
        event = await create_event(s, slug="sttcon", display_name="SttCon")
        room = await create_room(s, event_id=event.id, display_name="Main Hall")
        quiet = await create_room(s, event_id=event.id, display_name="Side Room")
        await s.flush()
        yield {
            "admin": {"user_token": create_user_token(user_id=admin.id, email=admin.email, is_admin=True)},
            "outsider": {"user_token": create_user_token(user_id=outsider.id, email=outsider.email)},
            "room": room.id,
            "quiet": quiet.id,
        }
    await dispose()


def client(cookies: dict[str, str]) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", cookies=cookies)


@pytest.mark.anyio
async def test_mission_control_reads_a_rooms_transcription_health(monkeypatch, world):
    metrics = TranscriptionMetrics()
    monkeypatch.setattr(admin_router, "transcription_metrics", metrics)
    for latency in (3.9, 4.04, 4.6):
        metrics.transcribed(world["room"], 3.0, latency)
    metrics.dropped(world["room"], 3.0)

    async with client(world["admin"]) as c:
        lagging = await c.get(f"/api/rooms/{world['room']}/transcription-health")
        idle = await c.get(f"/api/rooms/{world['quiet']}/transcription-health")

    assert lagging.status_code == 200
    assert lagging.json() == {
        "state": LAGGING,
        "transcribed_seconds": 9,
        "dropped_seconds": 3,
        "chunk_seconds_p50": 4.0,
        "chunk_seconds_p95": 4.6,
        "window_seconds": 300,
        "complete": True,
    }
    assert idle.json()["state"] == IDLE
    assert idle.json()["chunk_seconds_p50"] is None


@pytest.mark.anyio
async def test_only_people_who_run_the_room_see_its_transcription_health(world):
    async with client(world["outsider"]) as c:
        res = await c.get(f"/api/rooms/{world['room']}/transcription-health")

    assert res.status_code == 403
