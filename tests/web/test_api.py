import asyncio
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from spotdl.types.options import DownloaderOptions
from spotdl.types.playlist import Playlist
from spotdl.types.song import Song
from spotdl.utils import web as web_utils
from spotdl.utils.arguments import create_parser
from spotdl.utils.config import DOWNLOADER_OPTIONS
from spotdl.utils.web import WEB_EDITABLE_SETTINGS, Client, app_state
from spotdl.web import api


def test_playlist_url_reuses_playlist_tracks(monkeypatch):
    songs = [SimpleNamespace(name="One"), SimpleNamespace(name="Two")]

    def playlist_from_url(url, fetch_songs=True):
        assert url == "https://open.spotify.com/playlist/test"
        assert fetch_songs is False
        return SimpleNamespace(songs=songs)

    monkeypatch.setattr(Playlist, "from_url", playlist_from_url)
    monkeypatch.setattr(
        Song,
        "from_url",
        lambda url: pytest.fail("Playlist tracks must not be fetched again"),
    )

    assert api.songs_from_url("https://open.spotify.com/playlist/test") == songs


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


@pytest.fixture(autouse=True)
def fake_downloader(monkeypatch):
    """Don't create a real downloader, it needs ffmpeg"""

    monkeypatch.setattr(
        web_utils,
        "Downloader",
        lambda settings, loop=None: SimpleNamespace(settings=dict(settings)),
    )


@pytest.fixture()
def client():
    return Client("test-client")


@pytest.fixture()
def state():
    return SimpleNamespace(
        logger=logging.getLogger("spotdl-test"),
        loop=None,
        web_settings={"web_use_output_dir": False},
        downloader_settings=DownloaderOptions(**DOWNLOADER_OPTIONS),  # type: ignore
    )


def test_editable_settings_are_valid_options():
    dests = {action.dest for action in create_parser()._actions}

    assert WEB_EDITABLE_SETTINGS <= dests
    assert WEB_EDITABLE_SETTINGS <= set(DOWNLOADER_OPTIONS)


@pytest.mark.parametrize(
    "key, value",
    [
        ("ffmpeg", "calc.exe"),
        ("yt_dlp_args", "--exec 'touch /tmp/pwned'"),
        ("ffmpeg_args", "-y /tmp/pwned"),
        ("output", "/etc/{title}.{output-ext}"),
        ("cookie_file", "/etc/passwd"),
        ("archive", "/tmp/archive.txt"),
        ("save_file", "/tmp/save.spotdl"),
        ("save_errors", "/tmp/errors.txt"),
        ("m3u", "/tmp/playlist.m3u"),
        ("proxy", "http://attacker:8080"),
        ("log_level", "DEBUG"),
    ],
)
def test_update_settings_ignores_restricted(client, key, value):
    original = client.downloader_settings[key]

    new_settings = api.update_settings({key: value}, client)  # type: ignore

    assert new_settings[key] == original
    assert client.downloader_settings[key] == original


def test_update_settings_applies_allowed(client):
    new_settings = api.update_settings(
        {"format": "flac", "threads": 2, "audio_providers": ["youtube"]},  # type: ignore
        client,
    )

    assert new_settings["format"] == "flac"
    assert new_settings["threads"] == 2
    assert new_settings["audio_providers"] == ["youtube"]
    # The downloader is re-initialized with the new settings
    assert client.downloader.settings["format"] == "flac"


def test_update_settings_accepts_full_settings_round_trip(client):
    """The web UI posts back every setting it got from /api/settings"""

    settings = dict(client.downloader_settings)
    settings["format"] = "opus"

    new_settings = api.update_settings(settings, client)  # type: ignore

    assert new_settings["format"] == "opus"


def test_update_settings_keeps_active_downloader(client):
    downloader = client.downloader
    client.active_downloads = 1

    with pytest.raises(HTTPException):
        api.update_settings({"format": "flac"}, client)  # type: ignore

    assert client.downloader is downloader
    assert client.downloader_settings["format"] != "flac"


def test_settings_update_during_download_start_keeps_owner(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    started = Event()
    release = Event()
    original = client.downloader
    create_downloader = client.create_downloader

    def slow_create(settings=None):
        started.set()
        release.wait(timeout=1)
        return create_downloader(settings)

    monkeypatch.setattr(client, "create_downloader", slow_create)
    with ThreadPoolExecutor(max_workers=1) as executor:
        update = executor.submit(client.update_settings, {"format": "flac"})
        assert started.wait(timeout=1)
        downloader = client.begin_download()
        release.set()
        with pytest.raises(ValueError):
            update.result(timeout=2)

    assert downloader is original
    assert client.downloader is original
    assert client.downloader_settings["format"] != "flac"
    client.finish_download()


@pytest.mark.parametrize(
    "key, value",
    [
        ("format", "exe"),
        ("bitrate", "999k"),
        ("audio_providers", ["youtube", "evil"]),
        ("lyrics_providers", "genius"),
        ("threads", 0),
        ("threads", 10000),
        ("max_filename_length", -1),
    ],
)
def test_update_settings_rejects_invalid_values(client, key, value):
    with pytest.raises(HTTPException) as exc_info:
        api.update_settings({key: value}, client)  # type: ignore

    assert exc_info.value.status_code == 400


def test_get_options_only_returns_editable():
    options = api.get_options()

    assert set(options) == WEB_EDITABLE_SETTINGS


@pytest.mark.parametrize("client_id", ["../../etc", "a/b", "a\\b", "", "x" * 65])
def test_connect_rejects_invalid_client_id(client_id):
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.connect_endpoint(client_id))

    assert exc_info.value.status_code == 400


@pytest.fixture()
def session_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(web_utils, "get_spotdl_path", lambda: tmp_path)

    path = tmp_path / "web" / "sessions" / "test-client"
    path.mkdir(parents=True)

    return path


def test_download_file_allows_session_file(client, state, session_dir):
    song = session_dir / "Artist - Title.mp3"
    song.write_bytes(b"")

    response = asyncio.run(api.download_file(str(song), client, state))

    assert response.path == song.resolve()


@pytest.mark.parametrize(
    "relative_path",
    [
        # Path traversal out of the session directory
        "../../../../secret.mp3",
        # Another client's session
        "../other-client/Artist - Title.mp3",
        # Not an audio file
        "Artist - Title.txt",
        "notes.mp3.txt",
    ],
)
def test_download_file_rejects_invalid_paths(client, state, session_dir, relative_path):
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.download_file(str(session_dir / relative_path), client, state))

    assert exc_info.value.status_code == 400


def test_download_file_with_output_dir(client, state, tmp_path):
    state.web_settings["web_use_output_dir"] = True
    music_dir = tmp_path / "music"
    state.downloader_settings["output"] = str(music_dir / "{artists} - {title}")

    song = music_dir / "Artist - Title.mp3"
    response = asyncio.run(api.download_file(str(song), client, state))
    assert response.path == song.resolve()

    with pytest.raises(HTTPException):
        asyncio.run(api.download_file(str(tmp_path / "outside.mp3"), client, state))


def test_download_file_with_output_dir_ignores_client_output(client, state, tmp_path):
    """The allowed directory comes from the server's settings, not the client's"""

    state.web_settings["web_use_output_dir"] = True
    state.downloader_settings["output"] = str(tmp_path / "music" / "{title}")
    client.downloader_settings["output"] = str(tmp_path.anchor)

    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(api.download_file(str(tmp_path / "outside.mp3"), client, state))

    assert exc_info.value.status_code == 400


@pytest.mark.parametrize("use_output_dir", [False, True])
def test_download_output_matches_allowed_directory(
    client, state, tmp_path, monkeypatch, use_output_dir
):
    monkeypatch.setattr(web_utils, "get_spotdl_path", lambda: tmp_path)
    state.web_settings["web_use_output_dir"] = use_output_dir
    state.downloader_settings["output"] = str(
        tmp_path / "music" / "{artists} - {title}"
    )

    output, directory = web_utils.get_download_output(client, state)

    if use_output_dir:
        assert output == state.downloader_settings["output"]
        assert directory == tmp_path / "music"
    else:
        assert directory == tmp_path / "web" / "sessions" / client.client_id
        assert output == str(directory.absolute())


def test_api_download_offloads_spotify_lookup(client, state, monkeypatch, tmp_path):
    from threading import Event

    started = Event()
    release = Event()

    def slow_lookup(_url):
        started.set()
        release.wait(timeout=1)
        return SimpleNamespace(name="Track")

    monkeypatch.setattr(Song, "from_url", slow_lookup)
    monkeypatch.setattr(web_utils, "get_spotdl_path", lambda: tmp_path)
    client.downloader.pool_download = AsyncMock(
        return_value=(None, tmp_path / "song.mp3")
    )

    async def run():
        task = asyncio.create_task(api.download_url("song-url", client, state))
        try:
            assert await asyncio.wait_for(
                asyncio.to_thread(started.wait, 1), timeout=1.5
            )
            assert not task.done()
        finally:
            release.set()
        assert await task == str((tmp_path / "song.mp3").absolute())
        assert client.active_downloads == 0

    asyncio.run(run())
