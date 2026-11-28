"""Offline UI checks; no real downloads or user files are touched."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QRect
from PySide6.QtWidgets import QApplication, QPushButton
import qt_ui


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.config = self.base / 'config'
        self.config.mkdir()
        self.patches = [patch.object(qt_ui, 'BASE', self.base),
                        patch.object(qt_ui, 'CONFIG', self.config),
                        patch.object(qt_ui, 'MUSIC', self.base / 'music')]
        for item in self.patches:
            item.start()
        self.window = qt_ui.Window()

    def tearDown(self):
        self.window.timer.stop()
        self.window.close()
        for item in self.patches:
            item.stop()
        self.tmp.cleanup()

    def test_invalid_links_preserve_input_and_prepared_list(self):
        before = self.window.playlist_tree.topLevelItemCount()
        self.window.urls.setPlainText('file:///not-a-playlist')
        self.assertIsNone(self.window.add_links())
        self.assertEqual(self.window.urls.toPlainText(), 'file:///not-a-playlist')
        self.assertEqual(self.window.playlist_tree.topLevelItemCount(), before)
        self.assertIn('Enlace 1', self.window.url_error.text())

    def test_navigation_and_real_track_events(self):
        self.window.show_page('preferences')
        self.assertEqual(self.window.pages.currentWidget(), self.window.preferences)
        self.window.show_page('downloads')
        sid = 'A' * 22
        self.window.events.put(('track', (sid, 'Artista', 'Canción', 'Pendiente')))
        self.window.events.put(('track', (sid, 'Artista', 'Canción', 'Completada')))
        self.window.poll()
        self.assertEqual(self.window.track_tree.topLevelItemCount(), 1)
        self.assertEqual(self.window.track_rows[sid].text(2), 'Completada')

    def test_activity_log_keeps_only_recent_entries(self):
        self.window.log.setPlainText('\n'.join(f'evento {n}' for n in range(1100)))
        self.assertLessEqual(self.window.log.document().blockCount(), 1000)
        self.assertEqual(self.window.log.toPlainText().splitlines()[-1], 'evento 1099')

    def test_refresh_uses_data_kind_and_ignores_stale_results(self):
        workers = []

        class DeferredThread:
            def __init__(self, target, daemon):
                self.target = target
                workers.append(self)

            def start(self):
                pass

        refresh = next(button for button in self.window.library.findChildren(QPushButton)
                       if button.text() == 'Actualizar')
        rows = [[('fresh.csv', 'completo', 'fresh')],
                [('stale.csv', 'completo', 'stale')]]
        with patch.object(qt_ui.threading, 'Thread', DeferredThread), \
             patch.object(qt_ui, 'read_rows', side_effect=rows) as read_rows:
            refresh.click()
            refresh.click()
            workers[1].target()
            workers[0].target()
            self.window.poll()

        read_rows.assert_has_calls([unittest.mock.call('library'),
                                    unittest.mock.call('library')])
        self.assertEqual(self.window.library_tree.topLevelItemCount(), 1)
        self.assertEqual(self.window.library_tree.topLevelItem(0).text(0), 'fresh.csv')

    def test_local_library_and_history(self):
        self.assertEqual(qt_ui.read_rows('history'), [])
        (self.config / 'library.json').write_text(json.dumps({'A' * 22: {'path': '/tmp/song.mp3', 'status': 'completo'}}))
        self.assertEqual(qt_ui.read_rows('library'), [('song.mp3', 'completo', 'A' * 22)])
        (self.config / 'library.json').write_text('[]')
        with self.assertRaisesRegex(ValueError, 'formato inválido'):
            qt_ui.read_rows('library')

    def test_frozen_migration_preserves_existing_settings(self):
        old = self.base / 'old'
        new = self.base / 'new'
        (old / 'config').mkdir(parents=True)
        (old / 'config/settings.json').write_text('{"format":"wav"}')
        with patch.object(qt_ui, 'LEGACY_BASE', old), patch.object(qt_ui, 'BASE', new), \
             patch.object(qt_ui.sys, 'frozen', True, create=True):
            qt_ui.migrate_legacy_data()
            self.assertEqual((new / 'config/settings.json').read_text(), '{"format":"wav"}')
            (new / 'config/settings.json').write_text('{"format":"mp3"}')
            qt_ui.migrate_legacy_data()
            self.assertEqual((new / 'config/settings.json').read_text(), '{"format":"mp3"}')

    def test_download_layout_does_not_overlap_at_supported_sizes(self):
        add = next(button for button in self.window.findChildren(QPushButton)
                   if button.text() == 'Añadir enlaces')
        choose = next(button for button in self.window.findChildren(QPushButton)
                      if button.text() == 'Cambiar carpeta…')
        finder = next(button for button in self.window.findChildren(QPushButton)
                      if button.text() == 'Abrir en Finder')

        def bounds(widget):
            return QRect(widget.mapToGlobal(widget.rect().topLeft()), widget.size())

        for width, height in ((940, 720), (1100, 780), (1440, 900)):
            with self.subTest(size=(width, height)):
                self.window.resize(width, height)
                self.window.show()
                self.app.processEvents()
                self.assertFalse(bounds(self.window.urls).intersects(bounds(add)))
                self.assertFalse(bounds(self.window.folder).intersects(bounds(choose)))
                self.assertFalse(bounds(choose).intersects(bounds(finder)))
                self.assertGreaterEqual(self.window.format.width(), 112)
                if height == 720:
                    self.assertGreater(self.window.downloads.verticalScrollBar().maximum(), 0)
        self.window.urls.setPlainText('file:///invalid')
        add.click()
        self.app.processEvents()
        self.assertFalse(bounds(self.window.urls).intersects(bounds(add)))


if __name__ == '__main__':
    unittest.main()
