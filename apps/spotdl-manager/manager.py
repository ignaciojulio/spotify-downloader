"""Local macOS manager. Audio is staged and validated before publication; never deleted."""
from pathlib import Path
import csv
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from spotdl.download.downloader import AUDIO_PROVIDERS, LYRICS_PROVIDERS
from spotdl.utils.ffmpeg import FFMPEG_FORMATS

LEGACY_BASE = Path.home() / 'Applications' / 'SpotDL-Manager'
SOURCE_DIR = Path(__file__).resolve().parent
BASE = (Path.home() / 'Library/Application Support/SpotDL Manager'
        if getattr(sys, 'frozen', False) or SOURCE_DIR != LEGACY_BASE else LEGACY_BASE)
CONFIG = BASE / 'config'
MUSIC = Path.home() / 'Music' / 'Spotify_MP3'
ID = re.compile(r'^[A-Za-z0-9]{22}$')

def atomic_json(path, value):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(path)


def playlists(text):
    urls = []
    for index, raw in enumerate(text.split(), 1):
        u = urlsplit(raw)
        match = re.fullmatch(r'/(?:intl-[a-z]+/)?playlist/([A-Za-z0-9]{22})/?', u.path)
        if u.scheme != 'https' or u.netloc != 'open.spotify.com' or not match:
            raise ValueError(f'Enlace {index} inválido. Usa https://open.spotify.com/playlist/ID, uno por línea.')
        url = 'https://open.spotify.com/playlist/' + match[1]
        if url not in urls:
            urls.append(url)
    if not urls:
        raise ValueError('Introduce al menos una playlist.')
    return urls


def valid_audio(path):
    from mutagen import File, MutagenError
    try:
        audio = File(path) if path.is_file() and path.suffix[1:] in FFMPEG_FORMATS else None
        return audio is not None and audio.info.length > 0
    except (OSError, ValueError, MutagenError):
        return False


def filename(song, output_format='mp3'):
    stem = f"{song['artist']} - {song['name']}"
    stem = re.sub(r'[\x00-\x1f/:{}]', '_', stem).strip(' .')
    # Leave room for the ID and extension within macOS's byte-length limit.
    stem = stem.encode('utf-8')[:180].decode('utf-8', errors='ignore')
    return f"{stem} [{song['song_id']}].{output_format}"


def validate_options(output_format, audio_providers, lyrics_providers):
    if output_format not in FFMPEG_FORMATS:
        raise ValueError('Formato de audio no válido.')
    if not audio_providers or any(provider not in AUDIO_PROVIDERS for provider in audio_providers):
        raise ValueError('Selecciona al menos una fuente de audio válida.')
    if any(provider not in LYRICS_PROVIDERS for provider in lyrics_providers):
        raise ValueError('Fuente de letras no válida.')


def command(args):
    if getattr(sys, 'frozen', False):
        return [sys.executable, '--spotdl-cli', *args]
    return [sys.executable, '-m', 'spotdl', *args]


def environment():
    paths = [str(CONFIG / '.spotdl')]
    if getattr(sys, 'frozen', False):
        paths.insert(0, str(Path(sys._MEIPASS) / 'bin'))
    return dict(os.environ, HOME=str(CONFIG), PATH=os.pathsep.join(paths + [os.environ.get('PATH', '')]), PYTHONUNBUFFERED='1')


class Cancelled(Exception):
    pass


def stop_process(proc):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.communicate(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()


def run(args, cancel, timeout=900, cwd=None, python_code=None):
    if cancel.is_set():
        raise Cancelled()
    if python_code is None:
        cmd = command(args)
    elif getattr(sys, 'frozen', False):
        if python_code != PLAYLIST_METADATA_CODE:
            raise ValueError('Código de proceso hijo no reconocido.')
        cmd = [sys.executable, '--metadata', *args]
    else:
        cmd = [sys.executable, '-c', python_code, *args]
    proc = subprocess.Popen(cmd, cwd=cwd or BASE, env=environment(), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, errors='replace', start_new_session=True)
    deadline = time.monotonic() + timeout
    try:
        while True:
            if cancel.is_set():
                raise Cancelled()
            if time.monotonic() > deadline:
                raise RuntimeError('Tiempo de espera agotado; puedes reintentar.')
            try:
                output, _ = proc.communicate(timeout=.2)
                break
            except subprocess.TimeoutExpired:
                pass
    finally:
        if proc.poll() is None:
            stop_process(proc)
    # Raw provider responses may include credentials. Store only classified errors.
    if proc.returncode:
        reason = failure_reason(output)
        raise RuntimeError(f'spotDL terminó con código {proc.returncode}: {reason}')
    return output


def failure_reason(output):
    lower = output.lower()
    for needles, reason in [
        (('no translation file found',), 'faltan archivos de idioma de YouTube Music en la app; reinstala el paquete'),
        (('playlist not available', 'not accessible'), 'playlist no disponible o no accesible; comprueba que el enlace sea público'),
        (('429', 'rate limit'), 'el proveedor limita las solicitudes; espera antes de reintentar'),
        (('403', '401', 'unauthorized', 'forbidden'), 'acceso rechazado por el proveedor'),
        (('404', 'not found'), 'recurso no encontrado o no accesible'),
        (('ssl', 'certificate'), 'fallo al verificar el certificado de conexión'),
        (('connection', 'network', 'timed out'), 'fallo de conexión con el proveedor'),
        (('no results', 'no match', 'could not find'), 'no se encontró una fuente de audio'),
    ]:
        if any(n in lower for n in needles):
            return reason
    return 'no se pudo completar la operación; comprueba el acceso a la playlist y los proveedores'


def write_playlist_metadata(url, target):
    from spotdl.types.playlist import Playlist
    from spotdl.utils.spotify import SpotifyClient

    SpotifyClient.init('', '', headless=True)
    songs = Playlist.from_url(url, fetch_songs=False).songs
    Path(target).write_text(json.dumps([song.json for song in songs], ensure_ascii=False), encoding='utf-8')


PLAYLIST_METADATA_CODE = "from manager import write_playlist_metadata; import sys; write_playlist_metadata(*sys.argv[1:])"


class Manager:
    def __init__(self, emit=lambda *args: None, output_format='mp3', audio_providers=None, lyrics_providers=None):
        audio_providers = ['youtube-music'] if audio_providers is None else list(audio_providers)
        lyrics_providers = [] if lyrics_providers is None else list(lyrics_providers)
        validate_options(output_format, audio_providers, lyrics_providers)
        self.emit = emit
        self.output_format = output_format
        self.audio_providers = audio_providers
        self.lyrics_providers = lyrics_providers
        self.cancel = threading.Event()
        self.state_path = CONFIG / 'library.json'
        self.library = json.loads(self.state_path.read_text()) if self.state_path.exists() else {}
        self.counts = dict(descargados=0, omitidos=0, fallidos=0)
        self.files_by_id = None
        self.total = 0
        self.done = 0

    def report(self, message):
        self.emit('log', message)
        with (BASE / 'logs/history.jsonl').open('a', encoding='utf-8') as f:
            f.write(json.dumps({'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'message': message}, ensure_ascii=False) + '\n')

    def persist(self):
        atomic_json(self.state_path, self.library)

    def existing(self, sid, folder):
        record = self.library.get(sid, {})
        candidates = [Path(record['path'])] if record.get('path') else []
        if self.files_by_id is None:
            self.files_by_id = {}
            for path in folder.rglob(f'*.{self.output_format}'):
                match = re.search(rf'\[([A-Za-z0-9]{{22}})\]\.{self.output_format}$', path.name)
                if match:
                    self.files_by_id.setdefault(match[1], []).append(path)
        candidates += self.files_by_id.get(sid, [])
        for path in candidates:
            if path.suffix == f'.{self.output_format}' and valid_audio(path):
                return path.resolve()
        return None

    def metadata(self, url):
        sid = url.rsplit('/', 1)[1]
        target = CONFIG / 'playlists' / (sid + '.spotdl')
        pending = target.with_name(sid + '.pending.spotdl')
        # Reuse a complete snapshot on resume; refresh is an explicit GUI option.
        if not target.exists() or self.refresh:
            run([url, str(pending)], self.cancel, 180, python_code=PLAYLIST_METADATA_CODE)
            songs = json.loads(pending.read_text())
            self.validate_songs(songs)
            pending.replace(target)
        else:
            songs = json.loads(target.read_text())
            self.validate_songs(songs)
        self.report(f'Playlist {sid}: {len(songs)} canciones leídas.')
        return songs

    @staticmethod
    def validate_songs(songs):
        if not isinstance(songs, list) or any(not isinstance(s, dict) or not ID.fullmatch(s.get('song_id', '')) or not all(isinstance(s.get(k), str) for k in ('artist', 'name')) for s in songs):
            raise ValueError('La playlist contiene metadatos incompletos o identificadores inválidos.')

    def references(self, sid, songs):
        folder = CONFIG / 'playlists'
        rows = []
        lines = ['#EXTM3U']
        for song in songs:
            record = self.library.get(song['song_id'], {})
            path = record.get('path', '')
            rows.append([song['song_id'], song['artist'], song['name'], path, record.get('status', 'pendiente'), record.get('error', '')])
            if path and valid_audio(Path(path)):
                lines += [f"#EXTINF:-1,{song['artist']} - {song['name']}".replace('\n', ' ').replace('\r', ' '), path]
        with (folder / (sid + '.csv')).open('w', newline='', encoding='utf-8-sig') as f:
            writer = csv.writer(f)
            writer.writerow(['spotify_id', 'artista', 'titulo', 'archivo', 'estado', 'error'])
            writer.writerows(rows)
        (folder / (sid + '.m3u8')).write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def download(self, song, folder):
        sid = song['song_id']
        stage = folder / '.spotdl-staging' / sid
        stage.mkdir(parents=True, exist_ok=True)
        # Unique attempt directories preserve even interrupted audio without overwrites.
        import tempfile
        attempt = Path(tempfile.mkdtemp(prefix='attempt-', dir=stage))
        source = attempt / 'song.spotdl'
        atomic_json(source, [song])
        # spotDL sanitizes absolute paths; use a relative template inside the staging cwd.
        output = run(['download', str(source), '--format', self.output_format, '--bitrate', 'auto',
                      '--overwrite', 'skip', '--output', 'audio.{output-ext}',
                      '--threads', '1', '--headless', '--audio', *self.audio_providers,
                      '--lyrics', *self.lyrics_providers], self.cancel, cwd=attempt)
        audio = attempt / f'audio.{self.output_format}'
        if not valid_audio(audio):
            raise RuntimeError('No se generó un audio válido: ' + failure_reason(output))
        target = folder / filename(song, self.output_format)
        # Never replace an existing file, including an invalid or unrelated file.
        if target.exists():
            raise RuntimeError('El destino ya existe pero no es un audio válido; revísalo manualmente.')
        os.link(audio, target)
        audio.unlink()  # Only remove the staging link; the complete audio remains at target.
        try:
            source.unlink()
            attempt.rmdir()
        except OSError:
            pass  # Leave unexpected files or inaccessible staging data untouched.
        if self.files_by_id is not None:
            self.files_by_id.setdefault(sid, []).append(target)
        return target.resolve()

    def work(self, urls, folder, metadata_only=False, refresh=False):
        snapshots = {}
        self.refresh = refresh
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for url in urls:
                if self.cancel.is_set():
                    raise Cancelled()
                try:
                    pid = url.rsplit('/', 1)[1]
                    snapshots[pid] = self.metadata(url)
                    self.emit('playlist', (pid, len(snapshots[pid])))
                except Cancelled:
                    raise
                except Exception as exc:
                    pid = url.rsplit('/', 1)[1]
                    self.emit('playlist_error', pid)
                    self.report(f'Error de lectura ({pid}): {exc}')
                    self.counts['fallidos'] += 1
            unique = {s['song_id']: s for songs in snapshots.values() for s in songs}
            self.total = len(unique)
            for sid, song in unique.items():
                self.emit('track', (sid, song['artist'], song['name'],
                                    'Metadatos leídos' if metadata_only else 'Pendiente'))
            self.emit('progress', (self.done, self.total, self.counts.copy()))
            if metadata_only:
                self.report('Lectura finalizada. No se descargó audio.')
                return
            for sid, song in unique.items():
                if self.cancel.is_set():
                    raise Cancelled()
                self.emit('track', (sid, song['artist'], song['name'], 'Procesando'))
                self.report(f"Procesando: {song['artist']} — {song['name']} [{sid}]")
                try:
                    existing = self.existing(sid, folder)
                    if not existing:
                        self.emit('track', (sid, song['artist'], song['name'], 'Descargando'))
                    path = existing or self.download(song, folder)
                    status = 'omitidos' if existing else 'descargados'
                    self.library[sid] = dict(path=str(path), status='completo', error='')
                    self.counts[status] += 1
                    self.emit('track', (sid, song['artist'], song['name'],
                                        'Omitida' if existing else 'Completada'))
                    self.report(f'{status.capitalize()}: {path.name}')
                except Cancelled:
                    self.emit('track', (sid, song['artist'], song['name'], 'Cancelada'))
                    raise
                except Exception as exc:
                    self.library[sid] = dict(status='fallido', error=str(exc))
                    self.counts['fallidos'] += 1
                    self.emit('track', (sid, song['artist'], song['name'], 'Fallida'))
                    self.report(f'Fallido [{sid}]: {exc}')
                self.persist()
                self.done += 1
                self.emit('progress', (self.done, self.total, self.counts.copy()))
            self.report('Operación finalizada.')
        except Cancelled:
            self.report('Cancelado. Los audios completos se conservan; pulsa Iniciar para reanudar.')
        except Exception as exc:
            self.report(f'Error: {exc}')
        finally:
            try:
                for pid, songs in snapshots.items():
                    self.references(pid, songs)
            finally:
                self.emit('finished', None)


def main():
    from qt_ui import main as run_ui
    run_ui()


if __name__ == '__main__':
    main()
