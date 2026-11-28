"""Qt desktop interface for the existing SpotDL Manager engine."""

from collections import deque
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import queue
import shutil
import sys
import threading

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QHBoxLayout, QLabel, QLayout, QLineEdit, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QStackedWidget,
                               QScrollArea, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from manager import BASE, CONFIG, LEGACY_BASE, MUSIC, Manager, atomic_json, playlists
from spotdl.download.downloader import AUDIO_PROVIDERS, LYRICS_PROVIDERS
from spotdl.utils.ffmpeg import FFMPEG_FORMATS


THEMES = {
    'dark': dict(background='#101315', sidebar='#1B2021', surface='#202526',
                 text='#EAF2ED', muted='#A8B8AF', border='#343C39', accent='#38F985',
                 accent_text='#101315', input='#1B2021', error='#FF9B96'),
    'light': dict(background='#F5F7F5', sidebar='#E7EEE9', surface='#FFFFFF',
                  text='#17221B', muted='#4F6257', border='#C6D3CA', accent='#126633',
                  accent_text='#FFFFFF', input='#FFFFFF', error='#A52323'),
}


def stylesheet(colors):
    c = colors
    return f"""
        QWidget {{ background: {c['background']}; color: {c['text']}; font-size: 13px; }}
        QFrame#sidebar {{ background: {c['sidebar']}; border-right: 1px solid {c['border']}; }}
        QFrame#sidebar QLabel {{ background: transparent; }}
        QFrame#card {{ background: {c['surface']}; border: 1px solid {c['border']}; border-radius: 14px; }}
        QFrame#card QLabel, QFrame#card QCheckBox {{ background: transparent; }}
        QLabel#title {{ font-size: 24px; font-weight: 700; }}
        QLabel#brand {{ font-size: 17px; font-weight: 700; }}
        QLabel#section {{ font-size: 15px; font-weight: 650; }}
        QLabel#muted {{ color: {c['muted']}; }}
        QLabel#error {{ color: {c['error']}; }}
        QPushButton {{ background: {c['surface']}; color: {c['text']}; border: 1px solid {c['border']};
                       border-radius: 9px; padding: 9px 14px; min-height: 20px; }}
        QPushButton:hover {{ border-color: {c['muted']}; }}
        QPushButton:focus {{ border-color: {c['accent']}; }}
        QPushButton:disabled {{ color: {c['muted']}; opacity: 0.5; }}
        QPushButton#primary {{ background: {c['accent']}; color: {c['accent_text']};
                               border-color: {c['accent']}; font-weight: 700; }}
        QPushButton#nav {{ background: transparent; border: 0; text-align: left; padding: 11px 14px; }}
        QPushButton#nav:checked {{ background: {c['surface']}; color: {c['text']}; }}
        QLineEdit, QPlainTextEdit, QComboBox, QTreeWidget {{ background: {c['input']}; color: {c['text']};
            border: 1px solid {c['border']}; border-radius: 8px; padding: 6px; selection-background-color: {c['accent']};
            selection-color: {c['accent_text']}; }}
        QPlainTextEdit:focus, QLineEdit:focus, QComboBox:focus, QTreeWidget:focus {{ border-color: {c['accent']}; }}
        QTreeWidget {{ alternate-background-color: {c['surface']}; }}
        QHeaderView::section {{ background: {c['surface']}; color: {c['muted']}; border: 0;
                                border-bottom: 1px solid {c['border']}; padding: 7px; }}
        QTabWidget::pane {{ border: 1px solid {c['border']}; border-radius: 9px; }}
        QTabBar::tab {{ background: {c['sidebar']}; color: {c['muted']}; padding: 10px 16px; }}
        QTabBar::tab:selected {{ background: {c['surface']}; color: {c['text']}; }}
        QProgressBar {{ background: {c['border']}; border: 0; border-radius: 4px; max-height: 8px; text-align: center; }}
        QProgressBar::chunk {{ background: {c['accent']}; border-radius: 4px; }}
        QCheckBox {{ spacing: 9px; }}
        QScrollBar:vertical {{ background: {c['background']}; width: 10px; margin: 0; }}
        QScrollBar::handle:vertical {{ background: {c['border']}; border-radius: 4px; min-height: 32px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    """


def label(text, name=None):
    item = QLabel(text)
    if name:
        item.setObjectName(name)
    return item


def card():
    frame = QFrame()
    frame.setObjectName('card')
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)
    return frame, layout


def read_rows(name):
    if name == 'library':
        path = CONFIG / 'library.json'
        records = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(records, dict) or any(not isinstance(data, dict) for data in records.values()):
            raise ValueError('El catálogo local tiene un formato inválido.')
        return [(Path(data.get('path', '')).name or sid, data.get('status', 'pendiente'), sid)
                for sid, data in records.items()]
    path = BASE / 'logs/history.jsonl'
    if not path.exists():
        return []
    with path.open(encoding='utf-8') as source:
        return [(item.get('time', ''), item.get('message', ''))
                for line in deque(source, maxlen=300) if (item := json.loads(line))]


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.worker = None
        self.manager = None
        self.metadata_only = False
        self.events = queue.Queue()
        self.load_generations = {'library': 0, 'history': 0}
        self.playlist_rows = {}
        self.track_rows = {}
        self.setWindowTitle('SpotDL Manager')
        self.resize(1100, 780)
        self.setMinimumSize(940, 720)
        icon = (Path(sys._MEIPASS) / 'SpotDL.icns' if getattr(sys, 'frozen', False) else
                Path(__file__).resolve().parent / 'assets/SpotDL.icns')
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        settings_path = CONFIG / 'settings.json'
        settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}

        root = QWidget()
        self.setCentralWidget(root)
        shell = QHBoxLayout(root)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(210)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 24, 16, 20)
        side.setSpacing(6)
        side.addWidget(label('SpotDL Manager', 'brand'))
        side.addSpacing(28)
        self.nav_buttons = {}
        for name, title in [('downloads', 'Descargas'), ('library', 'Biblioteca'),
                            ('history', 'Historial'), ('preferences', 'Preferencias')]:
            button = QPushButton(title)
            button.setObjectName('nav')
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, page=name: self.show_page(page))
            side.addWidget(button)
            self.nav_buttons[name] = button
        side.addStretch()
        try:
            engine_version = version('spotdl')
        except PackageNotFoundError:
            engine_version = 'desconocida'
        side.addWidget(label(f'Motor spotDL instalado\nVersión {engine_version}', 'muted'))
        shell.addWidget(sidebar)

        self.pages = QStackedWidget()
        shell.addWidget(self.pages, 1)
        self.downloads = self.build_downloads(settings)
        self.library = self.build_data_page('library', 'Biblioteca', 'Archivos registrados por ID de Spotify.',
                                            ['Archivo', 'Estado', 'ID'])
        self.history = self.build_data_page('history', 'Historial', 'Últimas operaciones registradas localmente.',
                                            ['Fecha', 'Evento'])
        self.preferences = self.build_preferences(settings)
        for page in (self.downloads, self.library, self.history, self.preferences):
            self.pages.addWidget(page)
        self.page_index = dict(downloads=0, library=1, history=2, preferences=3)
        self.show_page('downloads')
        self.add_links()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(100)
        QApplication.instance().styleHints().colorSchemeChanged.connect(self.apply_theme)
        self.apply_theme()

    def apply_theme(self, scheme=None):
        if scheme is None:
            scheme = QApplication.instance().styleHints().colorScheme()
        colors = THEMES['light' if scheme == Qt.ColorScheme.Light else 'dark']
        self.setStyleSheet(stylesheet(colors))

    def build_downloads(self, settings):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        layout.setContentsMargins(28, 20, 28, 16)
        layout.setSpacing(10)
        layout.addWidget(label('Tu música, a tu manera.', 'title'))
        layout.addWidget(label('Gestiona tus playlists y descargas en un solo lugar.', 'muted'))

        entry, box = card()
        box.addWidget(label('Añade enlaces de música', 'section'))
        box.addWidget(label('Pega una o varias URLs de playlists, una por línea.', 'muted'))
        self.urls = QPlainTextEdit()
        self.urls.setPlaceholderText('https://open.spotify.com/playlist/…')
        self.urls.setFixedHeight(60)
        self.urls.setPlainText(settings.get('playlists', ''))
        box.addWidget(self.urls)
        self.url_error = label('', 'error')
        self.url_error.hide()
        box.addWidget(self.url_error)
        row = QHBoxLayout()
        add = QPushButton('Añadir enlaces')
        add.clicked.connect(self.add_links)
        row.addWidget(add)
        self.playlist_count = label('', 'muted')
        row.addWidget(self.playlist_count)
        row.addStretch()
        box.addLayout(row)
        layout.addWidget(entry)

        destination, box = card()
        box.addWidget(label('Destino y formato', 'section'))
        self.folder = QLineEdit(settings.get('folder', str(MUSIC)))
        self.folder.setCursorPosition(0)
        self.folder.setToolTip(self.folder.text())
        self.folder.textChanged.connect(self.folder.setToolTip)
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        choose = QPushButton('Cambiar carpeta…')
        choose.clicked.connect(self.choose)
        row.addWidget(choose)
        open_button = QPushButton('Abrir en Finder')
        open_button.clicked.connect(self.open_folder)
        row.addWidget(open_button)
        box.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(label('Formato'))
        self.format = QComboBox()
        self.format.addItems(list(FFMPEG_FORMATS))
        self.format.setCurrentText(settings.get('format', 'mp3'))
        self.format.setMinimumWidth(112)
        row.addWidget(self.format)
        row.addStretch()
        advanced = QPushButton('Opciones avanzadas…')
        advanced.clicked.connect(lambda: self.show_page('preferences'))
        row.addWidget(advanced)
        box.addLayout(row)
        layout.addWidget(destination)

        row = QHBoxLayout()
        self.start = QPushButton('Iniciar descarga')
        self.start.setObjectName('primary')
        self.start.clicked.connect(lambda: self.begin(False))
        row.addWidget(self.start)
        self.read = QPushButton('Leer metadatos sin audio')
        self.read.clicked.connect(lambda: self.begin(True))
        row.addWidget(self.read)
        row.addStretch()
        self.cancel_button = QPushButton('Cancelar')
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.cancel_button)
        layout.addLayout(row)

        progress, box = card()
        self.current = label('Sin descarga activa')
        box.addWidget(self.current)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        box.addWidget(self.progress)
        self.status = label('Listo · 0 canciones', 'muted')
        box.addWidget(self.status)
        layout.addWidget(progress)

        self.tabs = QTabWidget()
        self.playlist_tree = self.tree(['Playlist', 'Canciones', 'Estado'])
        self.track_tree = self.tree(['Artista', 'Canción', 'Estado', 'Formato'])
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(1000)
        self.tabs.addTab(self.playlist_tree, 'Playlists')
        self.tabs.addTab(self.track_tree, 'Canciones')
        self.tabs.addTab(self.log, 'Actividad')
        self.tabs.setMinimumHeight(120)
        layout.addWidget(self.tabs, 1)
        footer = QHBoxLayout()
        for title, path in [('Abrir música', MUSIC), ('Playlists M3U / CSV', CONFIG / 'playlists'),
                            ('Historial y errores', BASE / 'logs')]:
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, p=path: self.open_path(p))
            footer.addWidget(button)
        footer.addStretch()
        layout.addLayout(footer)
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page)
        return scroll

    def build_data_page(self, name, title, subtitle, columns):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(12)
        layout.addWidget(label(title, 'title'))
        layout.addWidget(label(subtitle, 'muted'))
        table = self.tree(columns)
        layout.addWidget(table, 1)
        refresh = QPushButton('Actualizar')
        refresh.clicked.connect(lambda: self.load_data(name))
        layout.addWidget(refresh, 0, Qt.AlignmentFlag.AlignLeft)
        if title == 'Biblioteca':
            self.library_tree = table
        else:
            self.history_tree = table
        return page

    def build_preferences(self, settings):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(28, 24, 28, 20)
        layout.setSpacing(12)
        layout.addWidget(label('Preferencias', 'title'))
        layout.addWidget(label('Fuentes y metadatos para las próximas operaciones.', 'muted'))
        self.audio_choices = {}
        self.lyrics_choices = {}
        for title, available, selected, choices in (
            ('Fuentes de audio', AUDIO_PROVIDERS, settings.get('audio_providers', ['youtube-music']), self.audio_choices),
            ('Fuentes de letras', LYRICS_PROVIDERS, settings.get('lyrics_providers', []), self.lyrics_choices),
        ):
            panel, box = card()
            box.addWidget(label(title, 'section'))
            row = QHBoxLayout()
            for index, name in enumerate(available):
                if index and index % 3 == 0:
                    box.addLayout(row)
                    row = QHBoxLayout()
                choice = QCheckBox(name)
                choice.setChecked(name in selected)
                choices[name] = choice
                row.addWidget(choice)
            box.addLayout(row)
            layout.addWidget(panel)
        panel, box = card()
        box.addWidget(label('Metadatos y archivos', 'section'))
        self.refresh = QCheckBox('Actualizar metadatos de playlists')
        box.addWidget(self.refresh)
        box.addWidget(label('Sin marcar: reutiliza la copia local. Las canciones existentes se omiten por ID.\nNunca se sobrescribe ni elimina música.', 'muted'))
        layout.addWidget(panel)
        layout.addStretch()
        return page

    @staticmethod
    def tree(columns):
        widget = QTreeWidget()
        widget.setHeaderLabels(columns)
        widget.setRootIsDecorated(False)
        widget.setAlternatingRowColors(True)
        widget.setUniformRowHeights(True)
        return widget

    def show_page(self, name):
        self.pages.setCurrentIndex(dict(downloads=0, library=1, history=2, preferences=3)[name])
        for key, button in self.nav_buttons.items():
            button.setChecked(key == name)
        if name in ('library', 'history'):
            self.load_data(name)

    def load_data(self, name):
        self.load_generations[name] += 1
        generation = self.load_generations[name]

        def read():
            try:
                rows = read_rows(name)
                self.events.put((name + '_reset', (generation, None)))
                for start in range(0, len(rows), 100):
                    self.events.put((name + '_batch', (generation, rows[start:start + 100])))
            except (OSError, ValueError, TypeError) as exc:
                self.events.put((name + '_error', (generation, str(exc))))
        threading.Thread(target=read, daemon=True).start()

    def add_links(self):
        try:
            urls = playlists(self.urls.toPlainText())
        except ValueError as exc:
            self.url_error.setText(str(exc))
            self.url_error.show()
            return None
        self.url_error.hide()
        self.playlist_tree.clear()
        self.playlist_rows.clear()
        for url in urls:
            pid = url.rsplit('/', 1)[1]
            item = QTreeWidgetItem([pid, '—', 'Pendiente'])
            item.setToolTip(0, url)
            self.playlist_tree.addTopLevelItem(item)
            self.playlist_rows[pid] = item
        self.playlist_count.setText(f'Playlists: {len(urls)}')
        return urls

    def choose(self):
        path = QFileDialog.getExistingDirectory(self, 'Elegir carpeta', self.folder.text())
        if path:
            self.folder.setText(path)

    def open_path(self, path):
        if not path.is_dir():
            QMessageBox.warning(self, 'Carpeta no disponible', 'La carpeta aún no existe. Elige una carpeta disponible.')
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_folder(self):
        self.open_path(Path(self.folder.text()).expanduser())

    def begin(self, metadata_only):
        if self.worker and self.worker.is_alive():
            return
        urls = self.add_links()
        if urls is None:
            return
        try:
            folder = Path(self.folder.text()).expanduser()
            if not folder.is_absolute():
                raise ValueError('Selecciona una carpeta con ruta absoluta.')
            audio = [name for name, selected in self.audio_choices.items() if selected.isChecked()]
            lyrics = [name for name, selected in self.lyrics_choices.items() if selected.isChecked()]
            self.manager = Manager(lambda kind, value: self.events.put((kind, value)),
                                   output_format=self.format.currentText(), audio_providers=audio, lyrics_providers=lyrics)
            atomic_json(CONFIG / 'settings.json', {'playlists': '\n'.join(urls), 'folder': str(folder),
                                                   'format': self.format.currentText(), 'audio_providers': audio,
                                                   'lyrics_providers': lyrics})
        except Exception as exc:
            QMessageBox.warning(self, 'No se puede iniciar', str(exc))
            return
        self.track_tree.clear()
        self.track_rows.clear()
        self.metadata_only = metadata_only
        self.start.setEnabled(False)
        self.read.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress.setRange(0, 0)
        self.current.setText('Leyendo playlists…')
        self.status.setText('Preparando metadatos…')
        self.worker = threading.Thread(target=self.manager.work,
                                       args=(urls, folder, metadata_only, self.refresh.isChecked()), daemon=True)
        self.worker.start()

    def cancel(self):
        if self.worker and self.worker.is_alive():
            self.manager.cancel.set()
            self.current.setText('Cancelando…')

    def poll(self):
        for _ in range(100):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind.startswith(('library_', 'history_')):
                name = kind.split('_', 1)[0]
                generation, value = value
                if generation != self.load_generations[name]:
                    continue
            if kind == 'log':
                self.log.appendPlainText(value)
            elif kind == 'playlist':
                pid, count = value
                if pid in self.playlist_rows:
                    self.playlist_rows[pid].setText(1, str(count))
                    self.playlist_rows[pid].setText(2, 'Preparada')
            elif kind == 'playlist_error':
                if value in self.playlist_rows:
                    self.playlist_rows[value].setText(2, 'Fallida')
                self.current.setText(f'No se pudo leer la playlist {value}. Consulta Actividad.')
            elif kind == 'track':
                sid, artist, title, state = value
                if sid in self.track_rows:
                    self.track_rows[sid].setText(2, state)
                else:
                    item = QTreeWidgetItem([artist, title, state, self.format.currentText()])
                    self.track_tree.addTopLevelItem(item)
                    self.track_rows[sid] = item
                if state in ('Procesando', 'Descargando'):
                    self.current.setText(f'{artist} — {title} · {state.lower()}')
                elif state == 'Fallida':
                    self.current.setText(f'Falló {artist} — {title}. Consulta Actividad.')
            elif kind == 'progress':
                done, total, counts = value
                self.progress.setRange(0, max(total, 1))
                self.progress.setValue(done)
                if self.metadata_only:
                    self.status.setText(f'{total} canciones identificadas · Fallos {counts["fallidos"]}')
                else:
                    self.status.setText(f"{done}/{total} · Descargadas {counts['descargados']} · Omitidas {counts['omitidos']} · Fallos {counts['fallidos']} · Pendientes {max(total-done, 0)}")
            elif kind == 'finished':
                self.finish()
            elif kind in ('library_reset', 'history_reset'):
                tree = self.library_tree if kind == 'library_reset' else self.history_tree
                tree.clear()
            elif kind in ('library_batch', 'history_batch'):
                tree = self.library_tree if kind == 'library_batch' else self.history_tree
                for row in value:
                    tree.addTopLevelItem(QTreeWidgetItem([str(field) for field in row]))
            elif kind in ('library_error', 'history_error'):
                QMessageBox.warning(self, 'No se pudieron leer los datos', value)

    def finish(self):
        self.progress.setRange(0, max(self.manager.total, 1))
        cancelled = self.manager.cancel.is_set()
        self.progress.setValue(self.manager.total if self.metadata_only and not cancelled else self.manager.done)
        counts = self.manager.counts
        self.current.setText('Cancelada' if cancelled else
                             'Finalizada con fallos' if counts['fallidos'] else 'Operación finalizada')
        if self.metadata_only and not cancelled:
            self.status.setText(f'{self.manager.total} canciones identificadas · Fallos {counts["fallidos"]}')
        else:
            self.status.setText(f"Descargadas {counts['descargados']} · Omitidas {counts['omitidos']} · Fallos {counts['fallidos']} · Pendientes {max(self.manager.total-self.manager.done, 0)}")
        for item in self.playlist_rows.values():
            if item.text(2) != 'Fallida':
                item.setText(2, 'Cancelada' if cancelled else 'Metadatos listos' if self.metadata_only else 'Finalizada')
        if cancelled:
            for item in self.track_rows.values():
                if item.text(2) in ('Pendiente', 'Procesando', 'Descargando'):
                    item.setText(2, 'Cancelada')
        self.start.setEnabled(True)
        self.read.setEnabled(True)
        self.cancel_button.setEnabled(False)

    def closeEvent(self, event):
        if self.worker and self.worker.is_alive():
            self.cancel()
            event.ignore()
            QTimer.singleShot(100, self.close)
        else:
            event.accept()


def migrate_legacy_data():
    if not getattr(sys, 'frozen', False) or BASE == LEGACY_BASE:
        return
    BASE.mkdir(parents=True, exist_ok=True)
    for name in ('config', 'logs'):
        old = LEGACY_BASE / name
        new = BASE / name
        if old.is_dir() and not new.exists():
            shutil.copytree(old, new)


def main():
    os.umask(0o077)
    import fcntl
    legacy_lock = None
    if getattr(sys, 'frozen', False) and (LEGACY_BASE / 'config' / 'manager.lock').exists():
        legacy_lock = (LEGACY_BASE / 'config' / 'manager.lock').open('a')
        try:
            fcntl.flock(legacy_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            app = QApplication(sys.argv)
            QMessageBox.information(None, 'SpotDL Manager', 'Ya hay una instancia abierta. Búscala entre tus ventanas.')
            return
    migrate_legacy_data()
    for path in (BASE / 'logs', CONFIG / 'playlists', MUSIC):
        path.mkdir(parents=True, exist_ok=True)
    lock = (CONFIG / 'manager.lock').open('a')
    app = QApplication(sys.argv)
    app.setApplicationName('SpotDL Manager')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        QMessageBox.information(None, 'SpotDL Manager', 'Ya hay una instancia abierta. Búscala entre tus ventanas.')
        return
    window = Window()
    window.show()
    app.exec()
