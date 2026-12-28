from __future__ import annotations

import asyncio
import threading
from unittest.mock import MagicMock, patch

import pytest

from portal.transcription.providers import local
from portal.transcription.providers.base import ProviderConfig
from portal.transcription.worker import active_workers, start_transcription_worker, stop_transcription_worker

# conftest swaps warm_up_model for a no-op in every test; these tests need the real one.
warm_up_model = local.warm_up_model


@pytest.fixture(autouse=True)
def _clean_models():
    local._loaded_models.clear()
    yield
    local._loaded_models.clear()


async def _wait_for_warm_ups():
    while local._warm_tasks:
        await asyncio.gather(*local._warm_tasks)


@pytest.mark.anyio
async def test_warm_up_loads_the_model_off_the_event_loop():
    loop_thread = threading.get_ident()
    load_threads = []

    def fake_load(size, device, compute_type):
        load_threads.append(threading.get_ident())
        return MagicMock()

    with patch("faster_whisper.WhisperModel", side_effect=fake_load):
        warm_up_model("tiny")
        await _wait_for_warm_ups()

    assert local.is_model_loaded("tiny")
    assert load_threads and load_threads[0] != loop_thread


@pytest.mark.anyio
async def test_warm_up_skips_a_model_already_in_memory():
    local._loaded_models["tiny"] = local.ModelEntry(model=MagicMock(), last_used=0.0)
    with patch.object(local, "get_model") as get_model:
        warm_up_model("tiny")
        await _wait_for_warm_ups()
    get_model.assert_not_called()


@pytest.mark.anyio
async def test_warm_up_and_first_chunk_load_the_model_once():
    release = threading.Event()
    loads = []

    def slow_load(size, device, compute_type):
        loads.append(size)
        release.wait(5)
        return MagicMock()

    with patch("faster_whisper.WhisperModel", side_effect=slow_load):
        warm_up_model("tiny")
        await asyncio.sleep(0.05)
        first_chunk = asyncio.create_task(asyncio.to_thread(local.get_model, "tiny"))
        await asyncio.sleep(0.05)
        release.set()
        await _wait_for_warm_ups()
        await first_chunk

    assert loads == ["tiny"]


@pytest.mark.anyio
async def test_failed_warm_up_only_logs(caplog):
    with patch("faster_whisper.WhisperModel", side_effect=OSError("no network")):
        warm_up_model("tiny")
        await _wait_for_warm_ups()

    assert not local.is_model_loaded("tiny")
    assert "warm-up failed" in caplog.text


@pytest.mark.anyio
async def test_local_booth_start_warms_its_model(monkeypatch):
    warmed = []
    monkeypatch.setattr(local, "warm_up_model", warmed.append)
    local._active_booths_per_model["small"] = 0

    await start_transcription_worker("ev", "en", "ev-en-warm", None, "local", "small", ProviderConfig(api_key="x"))
    await stop_transcription_worker("ev-en-warm")
    active_workers.pop("ev-en-warm", None)

    assert warmed == ["small"]


@pytest.mark.anyio
async def test_hosted_booth_start_warms_nothing(monkeypatch):
    warmed = []
    monkeypatch.setattr(local, "warm_up_model", warmed.append)

    await start_transcription_worker("ev", "en", "ev-en-dg", None, "deepgram", "nova-3", ProviderConfig(api_key="x"))
    await stop_transcription_worker("ev-en-dg")
    active_workers.pop("ev-en-dg", None)

    assert warmed == []
