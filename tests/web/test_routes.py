import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from starlette.requests import Request

from spotdl.types.options import DownloaderOptions
from spotdl.types.playlist import Playlist
from spotdl.types.song import Song, SongError
from spotdl.utils import web as web_utils
from spotdl.utils.config import DOWNLOADER_OPTIONS
from spotdl.utils.web import Client, app_state
from spotdl.web import routes


@pytest.fixture(autouse=True)
def fake_app_state(monkeypatch):
    """Set up the parts of the app state that clients use"""

    monkeypatch.setattr(
        app_state,
        "downloader_settings",
        DownloaderOptions(**DOWNLOADER_OPTIONS),  # type: ignore
        raising=False,
    )
    monkeypatch.setattr(app_state, "loop", None, raising=False)
    monkeypatch.setattr(
        app_state, "logger", logging.getLogger("spotdl-test"), raising=False
    )
    monkeypatch.setattr(app_state, "clients", {})


@pytest.fixture(autouse=True)
def fake_downloader(monkeypatch):
    """Don't create a real downloader, it needs ffmpeg"""

    monkeypatch.setattr(
        web_utils,
        "Downloader",
        lambda settings, loop=None: SimpleNamespace(settings=dict(settings)),
    )


@pytest.fixture(autouse=True)
def no_status_delay(monkeypatch):
    """Don't wait before clearing the settings status message"""

    real_sleep = asyncio.sleep

    async def fake_sleep(delay, *args, **kwargs):
        await real_sleep(0)

    monkeypatch.setattr(routes.asyncio, "sleep", fake_sleep)


@pytest.fixture()
def client():
    client = Client("test-client")
    app_state.clients[client.client_id] = client

    return client


def post_settings(settings):
    """Call the settings handler and return the events it sends as text"""

    signals = {"client_id": "test-client"}
    if settings is not None:
        signals["downloader_settings"] = settings

    async def run():
        response = await routes.handle_post_client_settings(signals)
        return "".join(
            [
                chunk if isinstance(chunk, str) else chunk.decode()
                async for chunk in response.body_iterator
            ]
        )

    return asyncio.run(run())


@pytest.mark.parametrize(
    "key, value",
    [
        ("ffmpeg", "calc.exe"),
        ("yt_dlp_args", "--exec 'touch /tmp/pwned'"),
        ("ffmpeg_args", "-y /tmp/pwned"),
        ("output", "/{title}.{output-ext}"),
        ("cookie_file", "/etc/passwd"),
    ],
)
def test_post_settings_ignores_restricted(client, key, value):
    original = client.downloader_settings[key]
    settings = dict(client.downloader_settings)
    settings[key] = value

    response = post_settings(settings)

    assert "settings-is-saved" in response
    assert client.downloader_settings[key] == original
    assert client.downloader.settings[key] == original


def test_post_settings_applies_allowed(client):
    settings = dict(client.downloader_settings)
    settings["format"] = "flac"

    response = post_settings(settings)

    assert "settings-is-saved" in response
    assert client.downloader_settings["format"] == "flac"
    # The downloader is re-initialized with the new settings
    assert client.downloader.settings["format"] == "flac"


@pytest.mark.parametrize("settings", [{"format": "exe"}, "not settings"])
def test_post_settings_rejects_invalid(client, settings):
    original = dict(client.downloader_settings)

    response = post_settings(settings)

    assert "settings-is-not-saved" in response
    assert client.downloader_settings == original


def test_post_settings_without_settings_keeps_settings(client):
    original = dict(client.downloader_settings)

    response = post_settings(None)

    assert "settings-is-saved" in response
    assert client.downloader_settings == original


def test_download_playlist_url_queues_each_track(client, monkeypatch, tmp_path):
    playlist_url = "https://open.spotify.com/playlist/playlist-id"
    track_urls = [
        "https://open.spotify.com/track/track-one",
        "https://open.spotify.com/track/track-two",
    ]
    songs = [SimpleNamespace(name="Track one"), SimpleNamespace(name="Track two")]
    monkeypatch.setattr(
        Playlist,
        "from_url",
        lambda url, **_kwargs: SimpleNamespace(urls=track_urls, songs=songs),
    )

    def song_from_url(url):
        if url == playlist_url:
            raise SongError(f"Invalid URL: {url}")
        return songs[track_urls.index(url)]

    monkeypatch.setattr(Song, "from_url", song_from_url)
    monkeypatch.setattr(
        app_state, "web_settings", {"web_use_output_dir": False}, raising=False
    )
    monkeypatch.setattr(web_utils, "get_spotdl_path", lambda: tmp_path)
    client.downloader.pool_download = AsyncMock(
        return_value=(None, tmp_path / "song.mp3")
    )
    signals = routes.Signals()
    signals.client_id = client.client_id
    signals.song_url = playlist_url

    async def run():
        return [event async for event in routes.gen_download(signals)]

    asyncio.run(run())

    assert client.downloader.pool_download.await_count == 2
    assert [
        call.args[0] for call in client.downloader.pool_download.await_args_list
    ] == songs


def test_playlist_search_redirects_before_download(monkeypatch, client):
    playlist_url = "https://open.spotify.com/playlist/playlist-id?si=abc"

    async def unexpected_download(_signals):
        raise AssertionError("Download must start on the destination page")
        yield  # pragma: no cover

    monkeypatch.setattr(routes, "gen_download", unexpected_download)

    async def run():
        response = await routes.handle_get_client_search(
            {"client_id": client.client_id, "search_term": playlist_url}
        )
        return "".join(
            [
                chunk if isinstance(chunk, str) else chunk.decode()
                async for chunk in response.body_iterator
            ]
        )

    response = asyncio.run(run())
    assert "/downloads?url=" in response
    assert "playlist-id" in response


@pytest.mark.parametrize("term, fails", [("", False), ("query", True)])
def test_search_handles_empty_term_and_provider_error(monkeypatch, client, term, fails):
    def search(_term):
        if fails:
            raise TypeError("provider returned no tracks")
        pytest.fail("Empty terms must not reach Spotify")

    monkeypatch.setattr(routes, "get_search_results", search)

    async def run():
        response = await routes.handle_get_client_search(
            {"client_id": client.client_id, "search_term": term}
        )
        return "".join(
            [
                chunk if isinstance(chunk, str) else chunk.decode()
                async for chunk in response.body_iterator
            ]
        )

    response = asyncio.run(run())
    assert "search-list" in response
    assert ("Search failed" in response) is fails


def test_download_page_passes_playlist_to_client_load():
    request = Request(
        {"type": "http", "method": "GET", "path": "/downloads", "headers": []}
    )
    response = asyncio.run(
        routes.downloads(request, "https://open.spotify.com/playlist/playlist-id")
    )
    html = response.body.decode()

    assert response.status_code == 200
    assert "playlist/playlist-id" in html
    assert 'data-signals=\'{"song_url":' in html


def test_client_load_starts_playlist_after_connect(monkeypatch, client):
    playlist_url = "https://open.spotify.com/playlist/playlist-id"
    started = []

    async def fake_download(signals):
        started.append((signals.client_id, signals.song_url))
        yield routes.SSE.patch_elements('<div id="download-status">started</div>')

    monkeypatch.setattr(routes, "gen_download", fake_download)

    async def run():
        response = await routes.handle_get_client_load(
            {"client_id": client.client_id, "song_url": playlist_url}
        )
        async for chunk in response.body_iterator:
            text = chunk if isinstance(chunk, str) else chunk.decode()
            if "started" in text:
                break
        await response.body_iterator.aclose()

    asyncio.run(run())
    if client.disconnect_timer:
        client.disconnect_timer.cancel()
    assert started == [(client.client_id, playlist_url)]


def test_search_does_not_block_event_loop(monkeypatch, client):
    from threading import Event

    started = Event()
    release = Event()

    def slow_search(_term):
        started.set()
        release.wait(timeout=1)
        return []

    monkeypatch.setattr(routes, "get_search_results", slow_search)
    signals = {"client_id": client.client_id, "search_term": "test"}

    async def run():
        task = asyncio.create_task(collect())
        try:
            assert await asyncio.wait_for(
                asyncio.to_thread(started.wait, 1), timeout=1.5
            )
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        await task

    async def collect():
        response = await routes.handle_get_client_search(signals)
        return [event async for event in response.body_iterator]

    asyncio.run(run())


@pytest.mark.parametrize("result", [None, RuntimeError("offline")])
def test_download_failure_is_visible(client, monkeypatch, tmp_path, result):
    monkeypatch.setattr(Song, "from_url", lambda url: SimpleNamespace(name="Track"))
    monkeypatch.setattr(
        app_state, "web_settings", {"web_use_output_dir": False}, raising=False
    )
    monkeypatch.setattr(web_utils, "get_spotdl_path", lambda: tmp_path)
    if isinstance(result, Exception):
        client.downloader.pool_download = AsyncMock(side_effect=result)
    else:
        client.downloader.pool_download = AsyncMock(return_value=(None, result))
    signals = routes.Signals()
    signals.client_id = client.client_id
    signals.song_url = "https://open.spotify.com/track/test"

    async def run():
        return [str(event) async for event in routes.gen_download(signals)]

    response = "".join(asyncio.run(run()))
    assert "download-status" in response
    assert "alert-error" in response
    assert "clarity:check-line" not in response


def test_settings_change_preserves_active_download(client, monkeypatch, tmp_path):
    monkeypatch.setattr(Song, "from_url", lambda url: SimpleNamespace(name="Track"))
    monkeypatch.setattr(
        app_state, "web_settings", {"web_use_output_dir": False}, raising=False
    )
    monkeypatch.setattr(web_utils, "get_spotdl_path", lambda: tmp_path)
    started = asyncio.Event()
    release = asyncio.Event()

    async def pending_download(song):
        started.set()
        await release.wait()
        return song, tmp_path / "song.mp3"

    downloader = client.downloader
    downloader.pool_download = AsyncMock(side_effect=pending_download)
    signals = routes.Signals()
    signals.client_id = client.client_id
    signals.song_url = "https://open.spotify.com/track/test"

    async def run():
        task = asyncio.create_task(collect())
        await started.wait()
        try:
            with pytest.raises(ValueError):
                client.update_settings({"format": "flac"})
            assert client.downloader is downloader
        finally:
            release.set()
        await task
        assert client.active_downloads == 0

    async def collect():
        return [event async for event in routes.gen_download(signals)]

    asyncio.run(run())
