import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import manager as m


class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.config = self.base / 'config'
        (self.config / 'playlists').mkdir(parents=True)
        (self.base / 'logs').mkdir()
        self.music = self.base / 'music'
        self.music.mkdir()
        self.patches = [patch.object(m, 'BASE', self.base), patch.object(m, 'CONFIG', self.config)]
        for p in self.patches:
            p.start()
        self.song = dict(song_id='A' * 22, artist='Artista', name='Título')
        self.url = 'https://open.spotify.com/playlist/' + 'B' * 22

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def make_audio(self, path):
        ffmpeg = (os.environ.get('SPOTDL_MANAGER_FFMPEG') or shutil.which('ffmpeg') or
                  str(Path.home() / 'Applications/SpotDL-Manager/config/.spotdl/ffmpeg'))
        if not Path(ffmpeg).is_file():
            self.skipTest('FFmpeg no está instalado.')
        subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=mono', '-t', '0.15', str(path)], check=True)

    def test_source_worker_uses_active_python(self):
        self.assertEqual(m.command(['--version']), [sys.executable, '-m', 'spotdl', '--version'])

    def test_missing_localization_is_not_reported_as_network_failure(self):
        output = "FileNotFoundError: No translation file found for domain: 'base'\n  in check_ytmusic_connection"
        self.assertIn('archivos de idioma', m.failure_reason(output))

    def test_links_and_injection(self):
        self.assertEqual(m.playlists(self.url + '?si=abc\n' + self.url), [self.url])
        for bad in ['', 'https://open.spotify.com.evil/playlist/' + 'A'*22, self.url + ';echo', 'file:///etc/passwd']:
            with self.assertRaises(ValueError):
                m.playlists(bad)

    def test_download_events_reflect_real_states(self):
        events = []
        manager = m.Manager(lambda kind, value: events.append((kind, value)))
        with patch.object(manager, 'metadata', return_value=[self.song]), \
             patch.object(manager, 'existing', return_value=None), \
             patch.object(manager, 'download', return_value=self.music / 'audio.mp3'), \
             patch.object(manager, 'references'):
            manager.work([self.url], self.music)
        states = [value[3] for kind, value in events if kind == 'track']
        self.assertEqual(states, ['Pendiente', 'Procesando', 'Descargando', 'Completada'])
        self.assertIn(('playlist', ('B' * 22, 1)), events)
        self.assertEqual(manager.counts['descargados'], 1)

    def test_ids_resume_and_references(self):
        audio = self.music / m.filename(self.song)
        self.make_audio(audio)
        manager = m.Manager()
        with patch.object(manager, 'metadata', return_value=[self.song, self.song]), patch.object(manager, 'download') as download:
            manager.work([self.url, self.url], self.music)
            download.assert_not_called()
        self.assertEqual(manager.counts, dict(descargados=0, omitidos=1, fallidos=0))
        restored = m.Manager()
        elsewhere = self.base / 'other'; elsewhere.mkdir()
        self.assertEqual(restored.existing(self.song['song_id'], elsewhere), audio.resolve())
        self.assertIsNone(restored.existing('C'*22, self.music))
        self.assertIn(str(audio), (self.config / 'playlists' / ('B'*22 + '.m3u8')).read_text())
        self.assertTrue((self.config / 'playlists' / ('B'*22 + '.csv')).exists())

    def test_corrupt_audio_is_not_skipped(self):
        (self.music / m.filename(self.song)).write_bytes(b'not an mp3')
        self.assertIsNone(m.Manager().existing(self.song['song_id'], self.music))

    def test_all_web_formats_validate(self):
        for output_format in m.FFMPEG_FORMATS:
            with self.subTest(output_format=output_format):
                audio = self.music / f'audio.{output_format}'
                self.make_audio(audio)
                self.assertTrue(m.valid_audio(audio))

    def test_format_change_preserves_old_audio_and_uses_selected_providers(self):
        mp3 = self.music / m.filename(self.song)
        self.make_audio(mp3)
        manager = m.Manager(output_format='flac', audio_providers=['youtube', 'soundcloud'],
                            lyrics_providers=['azlyrics'])
        self.assertIsNone(manager.existing(self.song['song_id'], self.music))

        def fake_run(args, cancel, cwd=None):
            self.assertEqual(args[args.index('--format') + 1], 'flac')
            self.assertEqual(args[args.index('--audio') + 1:args.index('--lyrics')],
                             ['youtube', 'soundcloud'])
            self.assertEqual(args[args.index('--lyrics') + 1:], ['azlyrics'])
            self.make_audio(cwd / 'audio.flac')
            return ''

        with patch.object(m, 'run', side_effect=fake_run):
            flac = manager.download(self.song, self.music)
        self.assertTrue(mp3.exists())
        self.assertTrue(m.valid_audio(flac))
        self.assertEqual(manager.existing(self.song['song_id'], self.music), flac)
        self.assertEqual(m.Manager().existing(self.song['song_id'], self.music), mp3.resolve())

    def test_invalid_download_options(self):
        for options in (
            {'output_format': 'exe'},
            {'audio_providers': []},
            {'audio_providers': ['unknown']},
            {'lyrics_providers': ['unknown']},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                m.Manager(**options)

    def test_failure_persisted_and_continue(self):
        manager = m.Manager()
        with patch.object(manager, 'metadata', return_value=[self.song]), patch.object(manager, 'download', side_effect=RuntimeError('Fuente no disponible')):
            manager.work([self.url], self.music)
        self.assertEqual(manager.counts['fallidos'], 1)
        self.assertEqual(m.Manager().library[self.song['song_id']]['error'], 'Fuente no disponible')

    def test_metadata_only_never_downloads(self):
        events = []
        manager = m.Manager(lambda kind, value: events.append((kind, value)))
        with patch.object(manager, 'metadata', return_value=[self.song]), patch.object(manager, 'download') as download:
            manager.work([self.url], self.music, metadata_only=True)
            download.assert_not_called()
        self.assertEqual([value[3] for kind, value in events if kind == 'track'], ['Metadatos leídos'])

    def test_cancel_running_process(self):
        cancel = threading.Event()
        timer = threading.Timer(.3, cancel.set)
        timer.start()
        start = time.monotonic()
        with patch.object(m, 'command', return_value=[sys.executable, '-c', 'import time;time.sleep(60)']):
            with self.assertRaises(m.Cancelled):
                m.run([], cancel)
        timer.join()
        self.assertLess(time.monotonic()-start, 5)

    def test_timeout_and_nonzero(self):
        with patch.object(m, 'command', return_value=[sys.executable, '-c', 'import time;time.sleep(60)']):
            with self.assertRaisesRegex(RuntimeError, 'espera'):
                m.run([], threading.Event(), timeout=.1)
        with patch.object(m, 'command', return_value=[sys.executable, '-c', 'print("403 token=secret");raise SystemExit(1)']):
            with self.assertRaisesRegex(RuntimeError, 'acceso rechazado') as caught:
                m.run([], threading.Event())
            self.assertNotIn('secret', str(caught.exception))

    def test_staged_publish_and_collision_preserved(self):
        manager = m.Manager()
        def fake_run(args, cancel, cwd=None):
            self.assertEqual(args[args.index('--output')+1], 'audio.{output-ext}')
            output = cwd / args[args.index('--output')+1].replace('{output-ext}', 'mp3')
            self.make_audio(output)
            return ''
        with patch.object(m, 'run', side_effect=fake_run):
            target = manager.download(self.song, self.music)
            before = target.read_bytes()
            with self.assertRaisesRegex(RuntimeError, 'destino ya existe'):
                manager.download(self.song, self.music)
            self.assertEqual(target.read_bytes(), before)

    def test_success_removes_only_completed_attempt_metadata(self):
        def fake_run(args, cancel, cwd=None):
            (cwd / 'audio.mp3').write_bytes(b'audio')
            return ''

        with patch.object(m, 'run', side_effect=fake_run), \
             patch.object(m, 'valid_audio', return_value=True):
            target = m.Manager().download(self.song, self.music)
        self.assertEqual(target.read_bytes(), b'audio')
        self.assertEqual(list((self.music / '.spotdl-staging' / self.song['song_id']).iterdir()), [])

    def test_failed_attempt_preserves_partial_audio(self):
        def fake_run(args, cancel, cwd=None):
            (cwd / 'audio.mp3').write_bytes(b'partial')
            raise RuntimeError('download failed')

        with patch.object(m, 'run', side_effect=fake_run), self.assertRaisesRegex(RuntimeError, 'download failed'):
            m.Manager().download(self.song, self.music)
        attempts = list((self.music / '.spotdl-staging' / self.song['song_id']).iterdir())
        self.assertEqual(len(attempts), 1)
        self.assertEqual((attempts[0] / 'audio.mp3').read_bytes(), b'partial')

    def test_success_preserves_unexpected_staging_files(self):
        def fake_run(args, cancel, cwd=None):
            (cwd / 'audio.mp3').write_bytes(b'audio')
            (cwd / 'extra').write_bytes(b'keep')
            return ''

        with patch.object(m, 'run', side_effect=fake_run), \
             patch.object(m, 'valid_audio', return_value=True):
            target = m.Manager().download(self.song, self.music)
        self.assertEqual(target.read_bytes(), b'audio')
        attempts = list((self.music / '.spotdl-staging' / self.song['song_id']).iterdir())
        self.assertEqual((attempts[0] / 'extra').read_bytes(), b'keep')

    def test_metadata_uses_playlist_response_without_track_refetch(self):
        manager = m.Manager()

        def fake_run(args, cancel, timeout, python_code):
            self.assertEqual(args[0], self.url)
            self.assertEqual(timeout, 180)
            self.assertIn('write_playlist_metadata', python_code)
            Path(args[1]).write_text(json.dumps([self.song]))

        with patch.object(m, 'run', side_effect=fake_run):
            songs = manager.metadata(self.url)
        self.assertEqual(songs, [self.song])
        self.assertEqual(json.loads((self.config / 'playlists' / ('B' * 22 + '.spotdl')).read_text()), [self.song])

    def test_metadata_worker_uses_playlist_response(self):
        target = self.base / 'songs.json'
        with patch('spotdl.types.playlist.Playlist.from_url') as fetch, \
             patch('spotdl.utils.spotify.SpotifyClient.init'):
            fetch.return_value.songs = [SimpleNamespace(json=self.song)]
            m.write_playlist_metadata(self.url, target)
            fetch.assert_called_once_with(self.url, fetch_songs=False)
        self.assertEqual(json.loads(target.read_text()), [self.song])

    def test_frozen_worker_command_and_path(self):
        with patch.object(m.sys, 'frozen', True, create=True), \
             patch.object(m.sys, 'executable', '/tmp/SpotDL Manager'), \
             patch.object(m.sys, '_MEIPASS', '/tmp/bundle', create=True):
            self.assertEqual(m.command(['download']), ['/tmp/SpotDL Manager', '--spotdl-cli', 'download'])
            self.assertTrue(m.environment()['PATH'].startswith('/tmp/bundle/bin:'))
            with self.assertRaisesRegex(ValueError, 'no reconocido'):
                m.run([], threading.Event(), python_code='print(1)')

    def test_invalid_metadata(self):
        with self.assertRaises(ValueError):
            m.Manager.validate_songs([dict(self.song, song_id='../escape')])


if __name__ == '__main__':
    unittest.main()
