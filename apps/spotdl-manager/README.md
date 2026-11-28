# SpotDL Manager para macOS

Interfaz de escritorio en PySide6 para el motor de este repositorio. Conserva el catálogo local, la deduplicación por ID, la descarga a una carpeta elegida y el historial. El código de la app vive aquí; música, configuración, registros y ejecutables de FFmpeg/Deno permanecen fuera de Git.

## Desarrollo

En macOS, desde esta carpeta y con un entorno virtual activo:

```sh
python -m pip install -e ../.. -c constraints.txt
python -m pip install -r requirements-manager.txt
python launch.py
```

La ejecución desde el repositorio guarda datos en `~/Library/Application Support/SpotDL Manager/`. El paquete compilado copia `config/` y `logs/` de la instalación antigua en `~/Applications/SpotDL-Manager/` cuando el destino todavía no existe. Nunca mueve ni borra música.

## Pruebas y paquete

```sh
QT_QPA_PLATFORM=offscreen python -m unittest -q test_manager test_qt_ui
SPOTDL_MANAGER_TOOLS_DIR=/ruta/a/binarios python build_app.py
QT_QPA_PLATFORM=offscreen 'dist/SpotDL Manager.app/Contents/MacOS/SpotDL Manager' --self-test
```

`SPOTDL_MANAGER_TOOLS_DIR` debe contener ejecutables `ffmpeg` y `deno`. Sin esa variable, el empaquetador busca los binarios de la instalación local en `~/Applications/SpotDL-Manager/config/.spotdl/`. La app resultante queda en `dist/SpotDL Manager.app`. Puedes establecer `SPOTDL_MANAGER_FFMPEG` para indicar a las pruebas dónde está FFmpeg.

Este paquete es para uso local en Apple Silicon. Antes de distribuirlo, revisa las obligaciones LGPL de PySide6, sustituye cualquier FFmpeg compilado con `--enable-nonfree` por uno redistribuible y firma y notariza la app con Apple Developer ID.
