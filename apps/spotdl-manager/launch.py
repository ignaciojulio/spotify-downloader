"""Finder entry point and subprocess modes for a frozen application."""
import subprocess
import sys

if sys.argv[1:2] == ['--spotdl-cli']:
    from spotdl import console_entry_point
    sys.argv = [sys.argv[0], *sys.argv[2:]]
    sys.exit(console_entry_point())
if sys.argv[1:2] == ['--metadata']:
    from manager import write_playlist_metadata
    write_playlist_metadata(*sys.argv[2:])
    sys.exit(0)
if sys.argv[1:2] == ['--self-test']:
    import tempfile
    from pathlib import Path
    import subprocess
    from PySide6.QtWidgets import QApplication
    import spotdl
    import qt_ui
    from ytmusicapi import YTMusic

    with tempfile.TemporaryDirectory() as directory:
        qt_ui.BASE = Path(directory)
        qt_ui.CONFIG = qt_ui.BASE / 'config'
        qt_ui.MUSIC = qt_ui.BASE / 'music'
        qt_ui.CONFIG.mkdir()
        app = QApplication([])
        window = qt_ui.Window()
        assert window.pages.count() == 4
        window.close()
        YTMusic(language='en')
    if getattr(sys, 'frozen', False):
        for binary, flag in (('ffmpeg', '-version'), ('deno', '--version')):
            subprocess.run([str(Path(sys._MEIPASS) / 'bin' / binary), flag],
                           stdout=subprocess.DEVNULL, check=True)
    print('UI_OK', spotdl.__file__)
    sys.exit(0)

try:
    import manager
    manager.main()
except Exception as exc:
    # Do not log provider responses or authentication data.
    message = f'No se pudo abrir SpotDL Manager ({type(exc).__name__}). Revisa las dependencias del gestor.'
    subprocess.run(['osascript', '-e', 'on run argv', '-e', 'display alert "SpotDL Manager" message (item 1 of argv)', '-e', 'end run', message])
    sys.exit(1)
