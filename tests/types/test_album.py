import pytest

import spotdl.types.album as album_module
from spotdl.types.album import Album


def test_album_init():
    """
    Test if Playlist class is initialized correctly.
    """

    Album(name="test", url="test", songs=[], artist={"name": "test"}, urls=[])


def test_album_wrong_init():
    """
    Test if Playlist class raises exception when initialized with wrong parameters.
    """

    with pytest.raises(TypeError):
        Album(
            name="test",
            url="test",
        )  # type: ignore


@pytest.mark.xfail(strict=True, reason="#2767: album metadata may omit label")
def test_album_metadata_without_label(monkeypatch, mocker):
    album = {
        "id": "album-id",
        "name": "Album",
        "artists": [{"name": "Artist"}],
        "release_date": "2024-01-01",
        "album_type": "album",
        "tracks": {"items": [{"disc_number": 1}]},
        "total_tracks": 1,
        "images": [],
        "copyrights": [],
    }
    track = {
        "id": "track-id",
        "name": "Track",
        "artists": [{"name": "Artist"}],
        "disc_number": 1,
        "duration_ms": 180000,
        "track_number": 1,
        "explicit": False,
        "external_urls": {"spotify": "https://open.spotify.com/track/track-id"},
    }
    spotify = mocker.Mock()
    spotify.album.return_value = album
    spotify.album_tracks.return_value = {"items": [track], "next": None}
    monkeypatch.setattr(album_module, "SpotifyClient", lambda: spotify)

    _, songs = Album.get_metadata("https://open.spotify.com/album/album-id")

    assert len(songs) == 1
    assert songs[0].publisher == ""


@pytest.mark.vcr()
def test_album_from_url():
    """
    Test if Album class can be initialized from url.
    """

    album = Album.from_url("https://open.spotify.com/album/4MQnUDGXmHOvnsWCpzeqWT")

    assert album.name == "NCS: The Best of 2017"
    assert album.url == "https://open.spotify.com/album/4MQnUDGXmHOvnsWCpzeqWT"
    assert album.artist["name"] == "Various Artists"
    assert len(album.songs) == 16


# @pytest.mark.vcr()
# def test_album_from_string():
#     """
#     Test if Album class can be initialized from string.
#     """

#     album = Album.from_search_term("album: demon days gorillaz")

#     assert album.name == "Demon Days"
#     assert album.url == "http://open.spotify.com/album/0bUTHlWbkSQysoM3VsWldT"
#     assert album.artist["name"] == "Gorillaz"
#     assert len(album.urls) == 15


@pytest.mark.vcr()
@pytest.mark.default_cassette("test_album_from_url")
def test_album_length():
    """
    Tests if Album.length works correctly.
    """

    album = Album.from_url("https://open.spotify.com/album/4MQnUDGXmHOvnsWCpzeqWT")

    assert album.length == 16
