"""Build a local macOS application bundle with PyInstaller."""

from pathlib import Path
import os
import subprocess
import sys

root = Path(__file__).resolve().parent
(root / 'build/cache').mkdir(parents=True, exist_ok=True)
tools_dir = Path(os.environ.get('SPOTDL_MANAGER_TOOLS_DIR',
                                Path.home() / 'Applications/SpotDL-Manager/config/.spotdl')).expanduser()
for name in ('ffmpeg', 'deno'):
    if not (tools_dir / name).is_file():
        raise FileNotFoundError(f'Falta {tools_dir / name}')
subprocess.run([
    sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--windowed', '--onedir',
    '--name', 'SpotDL Manager', '--icon', str(root / 'assets/SpotDL.icns'),
    '--add-data', f'{root / "assets/SpotDL.icns"}:.', '--collect-all', 'spotdl',
    '--collect-data', 'pykakasi', '--collect-data', 'ytmusicapi',
    *(item for name in ('ffmpeg', 'deno') for item in ('--add-binary', f'{tools_dir / name}:bin')),
    '--exclude-module', 'tkinter', '--distpath', str(root / 'dist'),
    '--workpath', str(root / 'build'), '--specpath', str(root / 'build'),
    str(root / 'launch.py'),
], check=True, cwd=root, env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(root / 'build/cache')))
