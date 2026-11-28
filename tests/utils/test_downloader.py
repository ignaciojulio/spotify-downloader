import asyncio

from spotdl.download.downloader import Downloader
from spotdl.types.song import Song
from spotdl.utils.downloader import check_ytmusic_connection


def test_check_ytmusic_connection_suppresses_empty_search_log(mocker):
    ytm = mocker.Mock()
    ytm.get_results.return_value = []
    mocker.patch("spotdl.utils.downloader.YouTubeMusic", return_value=ytm)

    assert check_ytmusic_connection() is False
    ytm.get_results.assert_called_once_with("a", log_search_failures=False)


def test_download_multiple_songs_clears_errors_from_previous_run(mocker):
    downloader = Downloader.__new__(Downloader)
    downloader.settings = {
        "fetch_albums": False,
        "archive": None,
        "print_errors": False,
        "save_errors": None,
        "m3u": None,
        "save_file": None,
    }
    downloader.errors = ["failure from an earlier run"]
    downloader.progress_handler = mocker.Mock()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    downloader.loop = loop
    downloader.pool_download = lambda song: asyncio.sleep(0, result=(song, None))

    try:
        results = downloader.download_multiple_songs([mocker.Mock(spec=Song)])
    finally:
        loop.close()
        asyncio.set_event_loop(None)

    assert len(results) == 1
    assert downloader.errors == []
