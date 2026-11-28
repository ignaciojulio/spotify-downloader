import pytest

import spotdl.types.song as song_module
from spotdl.types.album import Album
from spotdl.types.song import Song


def test_song_init():
    """
    Test if Song class is initialized correctly.
    """

    song = Song(
        name="test",
        artists=["test"],
        album_id="test",
        album_name="test",
        album_artist="test",
        album_type="test",
        genres=["test"],
        disc_number=1,
        duration=1,
        year=1,
        date="test",
        track_number=1,
        tracks_count=1,
        isrc="test",
        song_id="test",
        cover_url="test",
        explicit=True,
        download_url="test",
        artist="test",
        copyright_text="test",
        disc_count=1,
        publisher="test",
        url="test",
        popularity=1,
    )

    assert song.name == "test"
    assert song.artists == ["test"]
    assert song.album_id == "test"
    assert song.album_name == "test"
    assert song.album_artist == "test"
    assert song.album_type == "test"
    assert song.genres == ["test"]
    assert song.disc_number == 1
    assert song.duration == 1
    assert song.year == 1
    assert song.date == "test"
    assert song.track_number == 1
    assert song.tracks_count == 1
    assert song.isrc == "test"
    assert song.song_id == "test"
    assert song.cover_url == "test"
    assert song.explicit is True
    assert song.download_url == "test"
    assert song.popularity == 1


def test_song_wrong_init():
    """
    Tests if Song class raises exception when initialized with wrong parameters.
    """

    with pytest.raises(TypeError):
        Song(
            name="test",
            artists=["test"],
            album_name="test",
            album_artist=1,
            album_type="test",
            genres=["test"],
            disc_number=1,
            duration=1,
            year=1,
            date="test",
        )  # type: ignore


def test_search_results_do_not_refetch_each_track(monkeypatch, mocker):
    track = {
        "id": "track-id",
        "name": "Track",
        "artists": [{"id": "artist-id", "name": "Artist", "genres": ["pop"]}],
        "album": {
            "id": "album-id",
            "name": "Album",
            "artists": [{"name": "Artist"}],
            "album_type": "album",
            "release_date": "2024-01-01",
            "tracks": {"items": [{"disc_number": 1}]},
            "total_tracks": 1,
            "images": [],
            "copyrights": [{"text": "Copyright", "type": "C"}],
            "genres": ["jazz"],
            "label": "Publisher",
        },
        "disc_number": 1,
        "duration_ms": 180000,
        "track_number": 1,
        "explicit": False,
        "external_ids": {"isrc": "TEST123"},
        "external_urls": {"spotify": "https://open.spotify.com/track/track-id"},
        "popularity": 42,
    }
    second_track = {
        **track,
        "id": "second-track",
        "name": "Second Track",
        "external_urls": {"spotify": "https://open.spotify.com/track/second-track"},
        "album": {**track["album"], "release_date": None},
    }
    third_track = {
        **track,
        "id": "third-track",
        "name": "Third Track",
        "artists": [{"id": "artist-id", "name": "Artist"}],
        "external_urls": {"spotify": "https://open.spotify.com/track/third-track"},
        "album": {
            key: value
            for key, value in track["album"].items()
            if key not in {"genres", "tracks"}
        },
    }
    spotify = mocker.Mock()
    spotify.search.return_value = {
        "tracks": {"items": [track, second_track, third_track]}
    }
    spotify.track.side_effect = AssertionError("Search result was fetched again")
    spotify.artist.side_effect = AssertionError("Artist was fetched again")
    spotify.album.side_effect = AssertionError("Album was fetched again")
    monkeypatch.setattr(song_module, "SpotifyClient", lambda: spotify)

    songs = Song.list_from_search_term("Track")

    assert [song.name for song in songs] == ["Track", "Second Track", "Third Track"]
    assert songs[0].artist == "Artist"
    assert songs[0].duration == 180
    assert songs[0].date == "2024-01-01"
    assert songs[0].isrc == "TEST123"
    assert songs[0].popularity == 42
    assert songs[0].genres == ["jazz", "pop"]
    assert songs[0].disc_count == 1
    assert songs[0].copyright_text == "Copyright"
    assert songs[0].publisher == "Publisher"
    assert songs[1].year is None
    assert songs[1].cover_url is None
    assert songs[2].genres is None
    assert songs[2].disc_count is None
    spotify.search.assert_called_once_with("Track")
    spotify.track.assert_not_called()
    spotify.artist.assert_not_called()
    spotify.album.assert_not_called()


@pytest.mark.vcr()
def test_song_from_url():
    """
    Tests if Song.from_url() works correctly.
    """

    song = Song.from_url("https://open.spotify.com/track/1t2qKa8K72IBC8yQlhD9bU")

    assert song.name == "Ropes"
    assert song.artists == ["Dirty Palm", "Chandler Jewels"]
    assert song.album_name == "Ropes"
    assert song.album_artist == "Dirty Palm"
    assert song.genres != []
    assert song.disc_number == 1
    assert song.duration == 188
    assert song.year == 2021
    assert song.date == "2021-10-28"
    assert song.track_number == 1
    assert song.tracks_count == 1
    assert song.song_id == "1t2qKa8K72IBC8yQlhD9bU"
    assert (
        song.cover_url
        == "https://i.scdn.co/image/ab67616d0000b273fe2cb38e4d2412dbb0e54332"
    )
    assert song.explicit == False
    assert song.download_url == None
    # Popularity changes over time, so only check its type
    assert isinstance(song.popularity, int)


@pytest.mark.xfail(
    strict=True,
    reason="SpotipyFree reports every release as an album and doesn't fetch ISRCs",
)
@pytest.mark.vcr()
@pytest.mark.default_cassette("test_song_from_url")
def test_song_from_url_full_metadata():
    """
    Tests that Song.from_url() gets the album type and ISRC right.
    """

    song = Song.from_url("https://open.spotify.com/track/1t2qKa8K72IBC8yQlhD9bU")

    assert song.album_type == "single"
    assert song.isrc == "GB2LD2110301"


@pytest.mark.vcr()
@pytest.mark.default_cassette("test_song_from_url")
def test_localized_song_url():
    """
    Tests if localized spotify urls work
    """

    song = Song.from_url(
        "https://open.spotify.com/intl-pt/track/1t2qKa8K72IBC8yQlhD9bU"
    )

    assert song.name == "Ropes"
    assert song.song_id == "1t2qKa8K72IBC8yQlhD9bU"


# @pytest.mark.vcr()
# def test_song_from_search_term():
#     """
#     Tests if Song.from_search_term() works correctly.
#     """

#     song = Song.from_search_term("Dirty Palm - Ropes")

#     assert song.name == "Ropes"
#     assert song.artists == ["Dirty Palm", "Chandler Jewels"]
#     assert song.album_name == "Ropes"
#     assert song.album_artist == "Dirty Palm"
#     assert song.genres == ["gaming edm", "melbourne bounce international"]
#     assert song.disc_number == 1
#     assert song.duration == 188
#     assert song.year == 2021
#     assert song.date == "2021-10-28"
#     assert song.track_number == 1
#     assert song.tracks_count == 1
#     assert song.isrc == "GB2LD2110301"
#     assert song.song_id == "4SN9kQlguIcjPtMNQJwD30"
#     assert song.explicit is False
#     assert song.download_url is None
#     assert song.popularity is not None and song.popularity >= 0


def test_song_from_data_dump():
    """
    Tests if Song.from_data_dump() works correctly.
    """

    # Loads from str
    song = Song.from_data_dump("""
        {
            "name": "Ropes",
            "artists": ["Dirty Palm", "Chandler Jewels"],
            "album_id": "4SN9kQlguIcjPtMNQJwD30",
            "album_name": "Ropes",
            "album_artist": "Dirty Palm",
            "album_type": "single",
            "genres": ["gaming edm", "melbourne bounce international"],
            "disc_number": 1,
            "duration": 188,
            "year": 2021,
            "date": "2021-10-28",
            "track_number": 1,
            "tracks_count": 1,
            "isrc": "GB2LD2110301",
            "song_id": "1t2qKa8K72IBC8yQlhD9bU",
            "cover_url": "https://i.scdn.co/image/ab67616d0000b273fe2cb38e4d2412dbb0e54332",
            "explicit": false,
            "download_url": null,
            "artist" : "Dirty Palm",
            "disc_count": 1,
            "copyright_text": "",
            "publisher": "",
            "url": "https://open.spotify.com/track/1t2qKa8K72IBC8yQlhD9bU",
            "popularity": 0
        }
        """)

    assert song.name == "Ropes"
    assert song.artists == ["Dirty Palm", "Chandler Jewels"]
    assert song.album_name == "Ropes"
    assert song.album_artist == "Dirty Palm"
    assert song.album_type == "single"
    assert song.genres == ["gaming edm", "melbourne bounce international"]
    assert song.disc_number == 1
    assert song.duration == 188
    assert song.year == 2021
    assert song.date == "2021-10-28"
    assert song.track_number == 1
    assert song.tracks_count == 1
    assert song.isrc == "GB2LD2110301"
    assert song.song_id == "1t2qKa8K72IBC8yQlhD9bU"
    assert (
        song.cover_url
        == "https://i.scdn.co/image/ab67616d0000b273fe2cb38e4d2412dbb0e54332"
    )
    assert song.explicit is False
    assert song.download_url is None
    assert song.popularity == 0


def test_song_from_data_dump_wrong_type():
    """
    Tests if Song.from_data_dump() raises exception when wrong type is passed.
    """

    with pytest.raises(TypeError):
        Song.from_data_dump(1)  # type: ignore


def test_song_from_dict():
    """
    Tests if Song.from_dict() works correctly.
    """

    song = Song.from_dict(
        {
            "name": "Ropes",
            "artists": ["Dirty Palm", "Chandler Jewels"],
            "album_id": "4SN9kQlguIasvwv",
            "album_name": "Ropes",
            "album_artist": "Dirty Palm",
            "album_type": "single",
            "genres": ["gaming edm", "melbourne bounce international"],
            "disc_number": 1,
            "duration": 188,
            "year": 2021,
            "date": "2021-10-28",
            "track_number": 1,
            "tracks_count": 1,
            "isrc": "GB2LD2110301",
            "song_id": "1t2qKa8K72IBC8yQlhD9bU",
            "cover_url": "https://i.scdn.co/image/ab67616d0000b273fe2cb38e4d2412dbb0e54332",
            "explicit": False,
            "download_url": None,
            "artist": "Dirty Palm",
            "disc_count": 1,
            "copyright_text": "",
            "publisher": "",
            "url": "https://open.spotify.com/track/1t2qKa8K72IBC8yQlhD9bU",
            "popularity": 0,
        }
    )

    assert song.name == "Ropes"
    assert song.artists == ["Dirty Palm", "Chandler Jewels"]
    assert song.album_name == "Ropes"
    assert song.album_artist == "Dirty Palm"
    assert song.album_type == "single"
    assert song.genres == ["gaming edm", "melbourne bounce international"]
    assert song.disc_number == 1
    assert song.duration == 188
    assert song.year == 2021
    assert song.date == "2021-10-28"
    assert song.track_number == 1
    assert song.tracks_count == 1
    assert song.isrc == "GB2LD2110301"
    assert song.song_id == "1t2qKa8K72IBC8yQlhD9bU"
    assert (
        song.cover_url
        == "https://i.scdn.co/image/ab67616d0000b273fe2cb38e4d2412dbb0e54332"
    )
    assert song.explicit == False
    assert song.popularity == 0
